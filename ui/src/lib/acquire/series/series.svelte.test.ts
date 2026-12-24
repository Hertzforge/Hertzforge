// @vitest-environment node
/**
 * The Series board against the service's own goldens: what the store sends for each thing a person
 * does, and what each panel shows for each state. The service decides everything; these check that
 * the board says it, whole and in words.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import { SERIES_CHOICES, SERIES_RULES, type SeriesCurves as Curves, type SeriesDecision, type SeriesProposal, type SeriesStatus, type SeriesStop } from '$lib/protocol/series';
import { AGENT_HOLDS, PERSON_HOLDS, fakeControl } from '$lib/agent/fixtures/seatData';
import type { SessionState } from '$lib/protocol/types';
import { AcquireState } from '../store.svelte';
import SeriesCurves from './SeriesCurves.svelte';
import SeriesMark from './SeriesMark.svelte';
import SeriesRecord from './SeriesRecord.svelte';
import SeriesReport from './SeriesReport.svelte';
import SeriesScreen from './SeriesScreen.svelte';
import SeriesStopPanel from './SeriesStopPanel.svelte';
import { curvesView, largestChange } from './seriesCurves';
import { SeriesStore } from './seriesStore.svelte';
import { afterRestart, NO_AGENT_SIGNS, policyRows, releaseWords, RULE_WORDS, SIMULATOR_ONLY, STATE_WORDS, STEP_STATE_WORDS, STEP_WORDS } from './seriesWords';

const at = (path: string) => readFileSync(fileURLToPath(new URL(`../../../../../${path}`, import.meta.url)), 'utf-8');
const golden = <T>(name: string): T => JSON.parse(at(`schema/golden/series/${name}.json`)).result as T;
const first = () => golden<SeriesStatus>('response_load');
const second = () => golden<SeriesStatus>('response_status');
const record = () => golden<{ entries: SeriesDecision[] }>('response_record').entries;

/** A check that read Changed, as the service stops on it. */
function stopped(over: Partial<SeriesStop> = {}): SeriesStatus {
	const s = second();
	const saw = record().find((e) => e.rule === 'before_changed')!.saw;
	const steps = s.steps.map((x) => ({ ...x, state: x.index < 3 ? ('done' as const) : x.index === 3 ? ('stopped' as const) : ('pending' as const) }));
	return { ...s, state: 'stopped', step: 3, steps, stops: 1, to_sign: null, stop: { step: 3, test: 'A', rule: 'before_changed', why: ['The check read Changed (0.300).'], choices: ['end', 'leave_out', 'again', 'go_on'], proposals: [], saw, ...over } as SeriesStop };
}

const PROPOSED: SeriesProposal = { seq: 9, by: 'Bench agent', at_unix: 27, choice: 'go_on', reason: 'The response is the same on a second look' };
/** What `localStorage` is to the store, for the name it keeps. */
function kept(): Storage {
	const m = new Map<string, string>();
	return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) } as Storage;
}

const settled = () => new Promise((r) => setTimeout(r, 0));

async function board(status: SeriesStatus | null, session: SessionState = PERSON_HOLDS, more: { hardware?: boolean; mimoLive?: boolean; entries?: SeriesDecision[] } = {}) {
	const control = fakeControl();
	control.answers['series.record'] = { entries: more.entries ?? [], last: 0 };
	const client = Object.assign(control, { status: 'open', isOpen: true, url: 'ws://t/', detail: null });
	const acq = new AcquireState(client as never, { name: 'Bench', session: null, local: null, drafts: false });
	acq.session = session;
	if (more.hardware) Object.defineProperty(acq, 'selected', { get: () => ({ source: 'HARDWARE' }) });
	const series = new SeriesStore(acq, { local: null });
	if (status) control.emit('series.changed', status as never);
	await settled();
	const app = { series, acquire: acq, analysis: { isOpen: false }, project: null, mimo: { isLive: more.mimoLive ?? false, refusal: null }, tests: { canLeave: true, takeFocus: () => false } };
	const html = () => render(SeriesScreen, { props: { app: app as never } }).body.replace(/<!--[^]*?-->/g, '');
	return { control, series, html };
}
/** The words a person reads. */
const words = (html: string) =>
	html
		.replace(/<style[^]*?<\/style>/g, '')
		.replace(/<[^>]*>/g, ' ')
		.replace(/&quot;/g, '"')
		.replace(/&#39;|&#x27;/g, "'")
		.replace(/&amp;/g, '&')
		.replace(/\s+/g, ' ');
/** The element with a test id: from its opening tag to `</tag>` at its own depth. */
function part(html: string, id: string): string {
	const i = html.search(new RegExp(`<[a-z]+[^>]*data-testid="${id}"`));
	if (i < 0) return '';
	const tag = /^<([a-z]+)/.exec(html.slice(i))![1];
	const re = new RegExp(`<(/?)${tag}\\b`, 'g');
	re.lastIndex = i;
	let depth = 0;
	for (let m = re.exec(html); m; m = re.exec(html)) {
		depth += m[1] ? -1 : 1;
		if (depth === 0) return html.slice(i, m.index);
	}
	return html.slice(i);
}

describe('who is in control', () => {
	it('asks a reloaded page to take control back, and says what that does', async () => {
		const watching = { ...PERSON_HOLDS, role: 'observer' as const, controller: null };
		const { series, html } = await board(stopped(), watching);
		expect(part(html(), 'series-take-back')).toBe('');
		series.acq.asksBack = true;
		const asked = words(part(html(), 'series-take-back'));
		expect(asked).toContain('This page was reloaded and does not control the station.');
		expect(asked).toContain('Take Control Back');
		series.acq.session = { ...watching, controller: { name: 'Bench', present: true } };
		expect(words(part(html(), 'series-take-back'))).toContain('Another page is in control');
	});
});

describe('the store', () => {
	it('signs the digest that was shown, though another has come to be signed since', async () => {
		const { control, series } = await board(first());
		const shown = first().to_sign!;
		control.emit('series.changed', second() as never);
		control.refuse['series.sign'] = new RequestError('refused', 'Not that one.', { reason: 'not_what_is_signed' } as never);
		series.setOperator(' Robin Person ');
		expect(await series.sign(shown, null)).toBe(false);
		expect(control.sent.at(-1)).toEqual({ method: 'series.sign', params: { digest: shown.digest, operator: 'Robin Person' } });
		expect(second().to_sign!.digest).not.toBe(shown.digest);
	});

	it('sends a release with its choice, the name, and the reason, the untouched word and the proposal only where they are given', async () => {
		const { control, series } = await board(stopped());
		control.answers['series.release'] = second();
		const sent = () => control.sent.filter((s) => s.method === 'series.release').at(-1)!.params;
		await series.release('resume', ' ', null, null);
		expect(sent()).toEqual({ choice: 'resume' });
		series.setOperator('Robin Person');
		await series.release('again', '  Tightened  ', ' Locked room ', null);
		expect(sent()).toEqual({ choice: 'again', reason: 'Tightened', operator: 'Robin Person', untouched: { reason: 'Locked room' } });
		await series.release('go_on', 'Agreed', null, 9);
		expect(sent()).toEqual({ choice: 'go_on', reason: 'Agreed', operator: 'Robin Person', proposal: 9 });
		control.answers['series.put_aside'] = second();
		await series.putAside(9, ' ');
		expect(control.sent.filter((s) => s.method === 'series.put_aside').at(-1)!.params).toEqual({ proposal: 9, operator: 'Robin Person' });
	});

	it('fills the name from the last one signed with on this computer', async () => {
		const local = kept();
		const { series } = await board(null);
		const one = new SeriesStore(series.acq, { local });
		expect(one.operator).toBe('');
		one.setOperator('Robin Person');
		expect(new SeriesStore(series.acq, { local }).operator).toBe('Robin Person');
	});

	it('sends a stop while another act waits for its answer', async () => {
		const { control, series } = await board({ ...second(), state: 'running', to_sign: null }, AGENT_HOLDS);
		series.busy = 'Start the Series';
		control.answers['series.stop'] = second();
		expect(await series.stop()).toBe(true);
		expect(control.sent.some((s) => s.method === 'series.stop')).toBe(true);
	});

	it('reads the record on from the last entry it holds, and starts again on another series', async () => {
		const { control, series } = await board(second(), PERSON_HOLDS, { entries: record() });
		expect(series.entries.map((e) => e.seq)).toEqual(record().map((e) => e.seq));
		control.answers['series.record'] = { entries: [], last: 0 };
		control.emit('series.changed', second() as never);
		await settled();
		expect(control.sent.at(-1)).toEqual({ method: 'series.record', params: { after: record().at(-1)!.seq } });
		control.emit('series.changed', { ...first(), folder: 'another' } as never);
		await settled();
		expect(control.sent.at(-1)).toEqual({ method: 'series.record', params: { after: 0 } });
	});
});

describe('words', () => {
	it('has a title for every rule, state and step, and an effect for every release at every step', () => {
		for (const r of SERIES_RULES) expect(RULE_WORDS[r], r).toMatch(/^[A-Z]/);
		for (const step of Object.keys(STEP_WORDS) as (keyof typeof STEP_WORDS)[]) for (const c of SERIES_CHOICES) expect(releaseWords(c, 'before_changed', step).does, `${c} ${step}`).toMatch(/\.$/);
		// A held test is not gone on from by itself.
		expect(releaseWords('go_on', 'run_held', 'run').does).toContain('First take the held run on, or stop it');
	});

	it('draws a shape of its own for every state, so none is told by its color', () => {
		const marks = [...new Set([...Object.values(STATE_WORDS).map((s) => s.mark), 'stopping' as const, ...(Object.keys(STEP_STATE_WORDS) as (keyof typeof STEP_STATE_WORDS)[])])];
		const drawn = marks.map((mark) => render(SeriesMark, { props: { mark } }).body.replace(/<!--[^]*?-->/g, '').replace(/^<svg[^>]*>/, ''));
		expect(new Set(drawn).size).toBe(marks.length);
	});

	it("gives the service's own reason on a hardware station", () => {
		expect(at('crates/sds-control/src/server_series.rs')).toContain(`"${SIMULATOR_ONLY}"`);
	});

	it('knows a stop a restart made by the words the service writes for it', () => {
		const said = /"(The service restarted[^"]*)/.exec(at('crates/sds-control/src/series/runner.rs') + at('crates/sds-control/src/server_series.rs'))?.[1];
		expect(said).toBeTruthy();
		expect(afterRestart([said!])).toBe(true);
		expect(afterRestart(['The check read Changed.'])).toBe(false);
	});

	it('says of a class the policy does not allow only that', () => {
		const rows = policyRows({ classes: { notches: { state: 'not_allowed', bands: [{ low: 1, high: 2 }] } } });
		expect(rows.every((r) => r.state === 'not_allowed' && r.within.length === 0)).toBe(true);
	});
});

describe('the first signature', () => {
	it('shows the series, its policy, its terms in the words that are signed, and the digest', async () => {
		const html = (await board(first())).html();
		const sign = words(part(html, 'series-sign'));
		const s = first().to_sign!;
		expect(html).toContain('data-phase="series"');
		expect(sign).toContain(s.digest);
		for (const t of s.terms) expect(sign).toContain(t.words.replaceAll('`', '').slice(0, 60));
		expect(sign).toContain('Bracket, serial SN 7');
		expect(sign).toContain('revision B');
		expect(sign).toContain('0 dB for 60 s');
		expect(sign).toContain('within 3 dB');
		expect(sign).toContain('Start at Level');
		expect(sign).toContain('Notches');
		expect(sign).toContain('Never in 700 to 900 Hz');
		expect(sign).toContain('at most 75% of the highest response');
		expect(sign).toContain('1 of 2, before the article is measured');
	});

	it('shows that a test records its inputs, where its limit gauge is judged from them', async () => {
		const s = first();
		const words_ = 'The test records its inputs, because whether a limit gauge stayed inside its limit is read from them.';
		s.to_sign!.terms.push({ term: 'record_inputs', value: 'on', test: 'A', words: words_ });
		const sign = words(part((await board(s)).html(), 'series-sign'));
		expect(sign).toContain('A: recording of its inputs On');
		expect(sign).toContain(words_);
	});

	it("is a person's act: the board says why an agent cannot, and offers nothing before it is read", async () => {
		const html = (await board(first())).html();
		expect(words(part(html, 'sign-no-agent'))).toContain(NO_AGENT_SIGNS);
		expect(html).toMatch(/aria-disabled="true"[^>]*data-testid="sign-act"/);
		expect(words(part(html, 'sign-why'))).toContain('Say that you have read');
		expect(html).toMatch(/<input[^>]*data-testid="sign-operator"/);
	});

	it('waits for control from whoever does not hold the station', async () => {
		const html = (await board(first(), AGENT_HOLDS)).html();
		expect(words(part(html, 'sign-why'))).toContain('Take control first');
	});
});

describe('the second signature', () => {
	it('shows each exact revision by its hashes, what it changes, and that nothing is outside', async () => {
		const html = (await board(second())).html();
		const sign = part(html, 'series-sign');
		const t = (second().to_sign!.shown.tests as Record<string, string>[])[0];
		expect(html).toContain('data-phase="setups"');
		for (const h of [t.specification_sha256, t.derivation_sha256, t.setup, second().to_sign!.digest]) expect(words(sign)).toContain(h);
		expect(words(part(sign, 'sign-changes'))).toContain('Notch, 350 to 450 Hz, 3.1 dB deep');
		expect(words(part(sign, 'sign-outside'))).toContain('Nothing');
		expect(words(sign)).toContain('Sign These Revisions');
		// The step itself waits for a signature: nothing runs.
		expect(part(html, 'series-step-2')).toContain('Waiting for a Signature');
	});

	it('shows what is outside the policy and who accepted it', async () => {
		const s = second();
		Object.assign((s.to_sign!.shown.tests as object[])[0], { outside: ['The notch is 9 dB deep, over the 3 dB allowed.'], accepted_by: 'A. Engineer' });
		const sign = words(part((await board(s)).html(), 'series-sign'));
		expect(sign).toContain('Outside The notch is 9 dB deep, over the 3 dB allowed.');
		expect(sign).toContain('Accepted by A. Engineer.');
	});
});

describe('a stop', () => {
	it('shows the rule, what was measured against its gates, and only the releases that rule allows', async () => {
		const html = (await board(stopped())).html();
		const stop = part(html, 'series-stop');
		expect(words(stop)).toContain('Stopped: The Article Had Changed Before the Test');
		expect(words(part(stop, 'stop-rule'))).toContain('before_changed');
		expect(words(part(stop, 'stop-why'))).toContain('The check read Changed (0.300).');
		expect(words(part(stop, 'found-check'))).toMatch(/Changed.*30.*400 Hz/);
		expect(stop.match(/data-testid="release-(again|go_on|tailor_again|leave_out|resume|end)"/g)).toHaveLength(4);
		expect(stop).not.toContain('release-tailor_again');
		const order = ['end', 'leave_out', 'again', 'go_on'].map((c) => stop.indexOf(`data-testid="release-${c}"`));
		expect(order).toEqual([...order].sort((a, b) => a - b));
		expect(words(part(stop, 'release-go_on'))).toContain('never starts at level');
		expect(part(html, 'series-step-3')).toContain('Stopped for a Person');
	});

	it('chooses no release for the person, and holds the button until one is chosen', async () => {
		for (const s of [stopped(), stopped({ choices: ['end', 'resume'] }), stopped({ proposals: [PROPOSED] })]) {
			const { series } = await board(s);
			series.setOperator('Robin Person');
			const html = render(SeriesStopPanel, { props: { series, status: s, stop: s.stop! } }).body;
			expect(html).toContain('type="radio"');
			expect(html).not.toMatch(/type="radio"[^>]*checked/);
			expect(html).toMatch(/aria-disabled="true"[^>]*data-testid="release-act"/);
			expect(words(part(html, 'release-why'))).toContain('Choose what to do.');
		}
	});

	it("shows an agent's proposal beside the reasons, as an agent's by word and by shape, and lets a person put it aside", async () => {
		expect((await board(stopped())).html()).not.toContain('data-testid="proposal-');
		const { series, html } = await board(stopped({ proposals: [PROPOSED] }));
		const shown = part(html(), 'proposal-9');
		expect(words(shown)).toContain('An Agent Proposes: Go On');
		expect(words(shown)).toContain('Bench agent (agent)');
		expect(words(shown)).toContain(PROPOSED.reason);
		expect(shown).toContain('data-mark="agent"');
		expect(words(shown)).toContain('A proposal releases nothing');
		expect(shown).toMatch(/aria-disabled="true"[^>]*title="Give your name below first/);
		series.setOperator('Robin Person');
		expect(part(html(), 'proposal-9')).toMatch(/aria-disabled="false"[^>]*data-testid="proposal-aside-9"/);
		const watching = await board(stopped({ proposals: [PROPOSED] }), AGENT_HOLDS);
		watching.series.setOperator('Robin Person');
		expect(part(watching.html(), 'proposal-9')).toMatch(/aria-disabled="true"[^>]*data-testid="proposal-aside-9"/);
	});

	it('says that a restart made it, and that nothing was carried on by itself', async () => {
		const stop = part((await board(stopped({ rule: 'person_stopped', why: ['The service restarted while the series was running.'], choices: ['resume', 'end'] }))).html(), 'series-stop');
		expect(stop).toContain('data-restart="true"');
		expect(words(stop)).toContain('Stopped: the Control Service Restarted');
		expect(words(stop)).toContain('Nothing was carried on by itself');
	});

	it('heads what was found only where the step found something', async () => {
		const found = async (saw: Record<string, unknown>) => words(part((await board(stopped({ saw } as Partial<NonNullable<SeriesStatus['stop']>>))).html(), 'series-stop'));
		expect(await found({ outcome: 'failed', why: 'refused' })).not.toContain('What Was Found');
		expect(await found({ outcome: 'completed', run: 'runs/m-1' })).toContain('What Was Found');
	});
});

describe('the bar', () => {
	it('keeps Stop in reach of everybody while a step runs, and says what it does', async () => {
		const html = (await board({ ...second(), state: 'running', to_sign: null }, AGENT_HOLDS)).html();
		expect(html).toMatch(/aria-disabled="false"[^>]*data-testid="series-stop-act"/);
		expect(words(part(html, 'series-stop-words'))).toMatch(/ramps a test under way down.*cannot be continued: it can be run again from its start/);
		expect((await board(stopped())).html()).toMatch(/aria-disabled="true"[^>]*data-testid="series-stop-act"/);
	});

	it('offers Abort only while a test plays', async () => {
		const running = { ...second(), state: 'running' as const, to_sign: null };
		expect((await board(running)).html()).not.toContain('series-abort');
		expect((await board(running, PERSON_HOLDS, { mimoLive: true })).html()).toContain('series-abort');
	});

	it("says Simulator Only with the service's reason, and holds Start, on a hardware station", async () => {
		const ready = { ...first(), state: 'ready' as const, to_sign: null };
		const html = (await board(ready, PERSON_HOLDS, { hardware: true })).html();
		expect(words(part(html, 'series-simulator-only'))).toContain(`Simulator Only ${SIMULATOR_ONLY}`);
		expect(html).toMatch(/aria-disabled="true"[^>]*data-testid="series-start"/);
		const sim = (await board(ready)).html();
		expect(sim).not.toContain('series-simulator-only');
		expect(sim).toMatch(/aria-disabled="false"[^>]*data-testid="series-start"/);
	});

	it('opens with the saved series to go on with when none is loaded', async () => {
		const none = { ...first(), state: 'none' as const, name: null, steps: [], to_sign: null, given: null, folder: null, saved: ['20261223T120000Z_Bracket'] };
		const html = (await board(none)).html();
		expect(html).toContain('series-resume-20261223T120000Z_Bracket');
		expect(html).not.toContain('series-stop-act');
	});
});

describe('the end of a series', () => {
	it('is told by what each test came to, and is no completion when one did not complete', async () => {
		const outcome = 'Ended: 0 of 2 tests completed. 1 stopped by a person, 1 did not leave its check.';
		const tests = [
			{ test: 'A', end: 'stopped_by_person' as const, words: 'Stopped by a person' },
			{ test: 'B', end: 'did_not_leave_check' as const, words: 'Did not leave its check' }
		];
		const html = (await board({ ...second(), state: 'ended', to_sign: null, outcome, tests, runs: { done: 0, of: 2 } })).html();
		expect(words(part(html, 'series-outcome'))).toContain(outcome);
		expect(words(part(html, 'series-tests'))).toContain('A Stopped by a person B Did not leave its check');
		expect(words(part(html, 'series-state'))).not.toContain('Completed');
		expect(words(html)).toContain('Tests Completed 0 of 2');
	});
});

describe('the record', () => {
	it('names the rule that made each decision, who acted, and the reason a person gave', async () => {
		const { series } = await board(null);
		const html = render(SeriesRecord, { props: { series, entries: record(), folder: 'x' } }).body.replace(/<!--[^]*?-->/g, '');
		for (const e of record()) expect(words(part(html, `record-${e.seq}`)), e.rule).toContain(e.rule);
		const released = record().find((e) => e.rule === 'released')!;
		expect(words(part(html, `record-${released.seq}`))).toMatch(/A\. Engineer.*At Station 1.*Reason given: A bolt was tightened/);
		expect(words(part(html, `record-${record()[0].seq}`))).toContain('The rules');
		expect(html.indexOf(`record-${record().at(-1)!.seq}`)).toBeLessThan(html.indexOf(`record-${record()[0].seq}`));
	});
});

describe('the curves', () => {
	const curves = () => golden<Curves>('response_read_test');

	it('draws the issued reference dashed and the tailored one solid, so they are told apart without color', () => {
		const v = curvesView(curves(), 0, 'g');
		expect(v.series.map((s) => [s.name, s.role])).toEqual([['Issued', 'reference'], ['Tailored, revision B-t1', 'measured']]);
		expect(Array.from(v.series[0].y)).toEqual(curves().gauges[0].issued);
		expect(Array.from(v.series[1].y)).toEqual(curves().gauges[0].tailored);
		expect(v.y.unit).toBe('g\u00b2/Hz');
		expect(curvesView(curves(), 0, null).y.unit).toBeNull();
	});

	it('says the largest change and where, and that there is none before a prediction', async () => {
		const c = curves();
		const g = c.gauges[0];
		c.gauges[0] = { ...g, tailored: g.issued.map((v, i) => (i === 2 ? v / 2 : v)) };
		expect(largestChange(c, 0)!.db).toBeCloseTo(-3.0103, 3);
		expect(largestChange(c, 0)!.hz).toBe(400);
		const { series } = await board(null);
		const html = (given: Curves) => words(part(render(SeriesCurves, { props: { series, test: 'A', revision: 'B-t1', given } }).body, 'curves-words'));
		expect(html(c)).toContain('-3.01 dB, at 400 Hz');
		expect(html({ ...c, gauges: [{ ...g, tailored: g.issued }] })).toContain('the same at every line');
		expect(html({ ...c, gauges: [{ ...g, tailored: null }] })).toContain('not predicted yet');
	});
});

describe('the report', () => {
	it('is offered at the end of a series, and says why it cannot be made without the analysis service', async () => {
		const { series } = await board({ ...second(), state: 'completed', to_sign: null });
		const html = (open: boolean) => render(SeriesReport, { props: { app: { analysis: { isOpen: open } } as never, series } }).body.replace(/<!--[^]*?-->/g, '');
		expect(html(true)).toMatch(/aria-disabled="false"[^>]*data-testid="series-report-act"/);
		expect(html(false)).toMatch(/aria-disabled="true"[^>]*data-testid="series-report-act"/);
		expect(words(html(false))).toContain('The analysis service makes the report, and it is not connected.');
	});
});
