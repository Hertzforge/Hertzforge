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
import { SERIES_CHOICES, SERIES_RULES, type SeriesCurves as Curves, type SeriesDecision, type SeriesList, type SeriesProposal, type SeriesSheet, type SeriesStatus, type SeriesStop, type SeriesTerm, type SeriesVerb } from '$lib/protocol/series';
import { AGENT_HOLDS, PERSON_HOLDS, fakeControl } from '$lib/agent/fixtures/seatData';
import type { SessionState } from '$lib/protocol/types';
import type { MimoStatus } from '$lib/protocol/mimo';
import { AcquireState } from '../store.svelte';
import { HeldMimoState } from './heldMimo.svelte';
import { left, nowWords, span } from './seriesProgress';
import SeriesCurves from './SeriesCurves.svelte';
import SeriesMark from './SeriesMark.svelte';
import SeriesRecord from './SeriesRecord.svelte';
import SeriesReport from './SeriesReport.svelte';
import SeriesFound from './SeriesFound.svelte';
import SeriesRunNote from './SeriesRunNote.svelte';
import SeriesScreen from './SeriesScreen.svelte';
import SeriesSteps from './SeriesSteps.svelte';
import SeriesStopPanel from './SeriesStopPanel.svelte';
import { curvesView, largestChange } from './seriesCurves';
import { SeriesStore } from './seriesStore.svelte';
import { BELONGS, DECLINED, afterRestart, barWords, declineMeans, obj, decisionTitle, nameWanting, NO_AGENT_SIGNS, plainWords, releaseWords, RULE_WORDS, SIMULATOR_ONLY, STATE_WORDS, STEP_STATE_WORDS, STEP_WORDS, stepWord } from './seriesWords';

const at = (path: string) => readFileSync(fileURLToPath(new URL(`../../../../../${path}`, import.meta.url)), 'utf-8');
const golden = <T>(name: string): T => JSON.parse(at(`schema/golden/series/${name}.json`)).result as T;
const sheet = (): SeriesSheet => JSON.parse(at('schema/golden/series_sheet.json'));
/** The status with what a person reads filled in by the service, as it is while a signature waits. */
const read = (name: string): SeriesStatus => {
	const s = golden<SeriesStatus>(name);
	return { ...s, to_sign: { ...s.to_sign!, would_stop: [], sheet: sheet(), not_shown: null } };
};
const first = () => read('response_load');
/** The sheet's tests under the names the golden's revisions have. */
const second = () => {
	const s = read('response_status');
	(s.to_sign!.sheet!.tests[0] as { test: string }).test = 'A';
	return s;
};
const TWO_PEOPLE = (value: 'required' | 'not_required'): SeriesTerm => ({ term: 'two_people', value, test: null, words: 'The words of the term.' });
const withTerm = (s: SeriesStatus, term: SeriesTerm): SeriesStatus => ({ ...s, to_sign: { ...s.to_sign!, terms: [...s.to_sign!.terms.filter((t) => t.term !== term.term), term] } });
const record = () => golden<{ entries: SeriesDecision[] }>('response_record').entries;

/** What the service takes in each state; its own test holds these to its answers (`series_takes.json`). */
const TAKES = Object.fromEntries(JSON.parse(at('schema/golden/series_takes.json')).map((r: { state: string; takes: SeriesVerb[] }) => [r.state, r.takes])) as Record<SeriesStatus['state'] | 'stopped_held' | 'stopped_proposal', SeriesVerb[]>;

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

async function board(status: SeriesStatus | null, session: SessionState = PERSON_HOLDS, more: { hardware?: boolean; mimoLive?: boolean; run?: Partial<MimoStatus>; entries?: SeriesDecision[]; list?: SeriesList; takes?: SeriesVerb[] } = {}) {
	const control = fakeControl();
	control.answers['series.record'] = { entries: more.entries ?? [], last: 0 };
	control.answers['series.list'] = more.list ?? { prepared: [], saved: [], models: [], data_folder: '/data' };
	const client = Object.assign(control, { status: 'open', isOpen: true, url: 'ws://t/', detail: null });
	const acq = new AcquireState(client as never, { name: 'Bench', session: null, local: null, drafts: false });
	acq.session = session;
	if (more.hardware) Object.defineProperty(acq, 'selected', { get: () => ({ source: 'HARDWARE' }) });
	const series = new SeriesStore(acq, { local: null });
	if (status) control.emit('series.changed', { ...status, takes: more.takes ?? TAKES[status.state] } as never);
	await settled();
	const app = { series, acquire: acq, analysis: { isOpen: false }, project: null, mimo: { isLive: more.mimoLive ?? !!more.run, status: more.run ?? null, refusal: null, wire: null }, tests: { canLeave: true, takeFocus: () => false } };
	const html = () => render(SeriesScreen, { props: { app: app as never } }).body.replace(/<!--[^]*?-->/g, '');
	return { control, client, series, app, html };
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

describe('the steps', () => {
	it('names a model by the start of its hash, and says how each test was signed to start', async () => {
		const s = stopped();
		const hash = 'ab12cd34ef56'.padEnd(64, '7');
		s.steps[0] = { ...s.steps[0], detail: `uses model sha256:${hash}` };
		const steps = part((await board(s)).html(), 'series-steps');
		expect(words(steps)).toContain('Uses model ab12cd34ef56');
		expect(words(steps)).not.toContain(hash);
		expect(steps).toContain(hash);
		expect(words(steps)).toContain('Signed: Start');
	});
});

describe('the store', () => {
	it('reads what can be loaded and built on again each time the board is opened, and not in a run', async () => {
		const asked = (c: { sent: { method: string }[] }) => c.sent.filter((s) => s.method === 'series.list').length;
		const idle = await board({ ...first(), state: 'none', to_sign: null } as SeriesStatus);
		const before = asked(idle.control);
		idle.series.opened();
		expect(asked(idle.control)).toBe(before + 1);
		const going = await board({ ...second(), state: 'running', to_sign: null } as SeriesStatus);
		const then = asked(going.control);
		going.series.opened();
		expect(asked(going.control)).toBe(then);
	});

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
		series.setOperator('Robin Person');
		await series.release('go_on', 'Agreed', null, 9);
		expect(sent()).toEqual({ choice: 'go_on', reason: 'Agreed', operator: 'Robin Person', proposal: 9 });
		control.answers['series.put_aside'] = second();
		series.setOperator('Robin Person');
		await series.putAside(9, ' ');
		expect(control.sent.filter((s) => s.method === 'series.put_aside').at(-1)!.params).toEqual({ proposal: 9, operator: 'Robin Person' });
	});

	it('has a name typed for each act, so nobody releases in the name of whoever signed before', async () => {
		const local = kept();
		local.setItem('hertzforge.acquire.series.operator.v1', 'Robin Person');
		const { control, series } = await board(first());
		expect(new SeriesStore(series.acq, { local }).operator).toBe('');
		control.answers['series.sign'] = second();
		series.setOperator('Robin Person');
		expect(await series.sign(first().to_sign!, null)).toBe(true);
		expect(series.operator).toBe('');
		// A refused act keeps it: the person corrects something else and sends it again.
		series.setOperator('Robin Person');
		control.refuse['series.sign'] = new RequestError('refused', 'Not that one.', { reason: 'not_what_is_signed' } as never);
		await series.sign(second().to_sign!, null);
		expect(series.operator).toBe('Robin Person');
	});

	it('keeps what was typed at a stop through a look at another workspace, and drops it at another stop', async () => {
		const { series } = await board(stopped());
		const draft = series.draftFor('stop 1');
		draft.reason = 'The bolt was loose';
		draft.untouched = 'Locked room';
		expect(series.draftFor('stop 1')).toMatchObject({ reason: 'The bolt was loose', untouched: 'Locked room' });
		expect(series.draftFor('stop 2')).toMatchObject({ reason: '', untouched: null, choice: null });
	});

	it('declines the whole or one test, and puts a series down, each with the name', async () => {
		const { control, series, html } = await board(second());
		control.answers['series.decline'] = second();
		series.setOperator('Robin Person');
		await series.decline(null, ' ');
		expect(control.sent.filter((s) => s.method === 'series.decline').at(-1)!.params).toEqual({ operator: 'Robin Person' });
		series.setOperator('Robin Person');
		await series.decline('A', ' Too deep a notch ');
		expect(control.sent.filter((s) => s.method === 'series.decline').at(-1)!.params).toEqual({ operator: 'Robin Person', test: 'A', reason: 'Too deep a notch' });
		control.answers['series.unload'] = { ...second(), state: 'none', name: null, to_sign: null, steps: [], given: null, folder: null };
		series.setOperator('Robin Person');
		expect(await series.unload('Wrong article')).toBe(true);
		expect(control.sent.filter((s) => s.method === 'series.unload').at(-1)!.params).toEqual({ operator: 'Robin Person', reason: 'Wrong article' });
		expect(words(html())).toContain('Bracket, vertical was put down by Robin Person. It drives nothing');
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
		const last = () => control.sent.filter((s) => s.method === 'series.record').at(-1)!.params;
		expect(last()).toEqual({ after: record().at(-1)!.seq });
		control.emit('series.changed', { ...first(), folder: 'another' } as never);
		await settled();
		expect(last()).toEqual({ after: 0 });
	});
});

describe('words', () => {
	it('has a title for every rule, state and step, and an effect for every release at every step', () => {
		for (const r of SERIES_RULES) expect(RULE_WORDS[r], r).toMatch(/^[A-Z]/);
		for (const step of Object.keys(STEP_WORDS) as (keyof typeof STEP_WORDS)[]) for (const c of SERIES_CHOICES) expect(releaseWords(c, 'before_changed', step).does, `${c} ${step}`).toMatch(/\.$/);
		// A held test is not gone on from by itself.
		expect(releaseWords('go_on', 'run_held', 'run').does).toContain('First take the held run on, or stop it');
	});

	it('gives every state a step may be sent in words, in every state of the series, and never by its raw name', async () => {
		const sent = [...new Set([...at('crates/sds-control/src/series/runner.rs').split('let shown = match p.done {')[1].split('};')[0].matchAll(/"([a-z_]+)"/g)].map((m) => m[1]))];
		expect(sent.sort()).toEqual(['done', 'left_out', 'pending', 'running', 'stopped']);
		const base = second();
		for (const state of Object.keys(STATE_WORDS) as (keyof typeof STATE_WORDS)[]) for (const step of sent) {
			const steps = base.steps.map((s) => ({ ...s, detail: '', state: step as typeof s.state }));
			const said = words(render(SeriesSteps, { props: { status: { ...base, state, step: null, steps } } }).body);
			expect(said, `${state} ${step}`).not.toMatch(/left_out|undefined|\b(pending|running|done|stopped)\b/);
		}
		expect(stepWord('stopped', 'ended')).toBe('Stopped');
		expect(stepWord('left_out', 'ended')).toBe('Not Run');
		expect(stepWord('left_out', 'running')).toBe('Left Out');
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

	it('gives a value in the signed words the name the board has for it', () => {
		expect(plainWords('The runner lowers `at_level` to `step` by rule.')).toBe('The runner lowers Start at Level to Start From the Model by rule.');
	});

	it('takes a whole name and not a letter', () => {
		expect(nameWanting(' ')).toContain('full name');
		expect(nameWanting('K')).toContain('one letter');
		for (const n of ['--', '12', '. .']) expect(nameWanting(n), n).toContain('letters in it');
		expect(nameWanting('Ångström Ö')).toBeNull();
		expect(nameWanting('Robin Person')).toBeNull();
	});
});

describe('the first signature', () => {
	it('shows every sentence the service made of it, with the terms in the words that are signed, and the digest', async () => {
		const html = (await board(first())).html();
		const sign = words(part(html, 'series-sign'));
		const s = first().to_sign!;
		expect(html).toContain('data-phase="series"');
		expect(sign).toContain(s.digest);
		for (const t of s.terms) expect(sign).toContain(words(plainWords(t.words)).slice(0, 60));
		const m = s.sheet!;
		const all = [m.article, m.model, m.gates, m.stops, m.agent, m.unsaid, m.policy.always, ...m.policy.changes.flatMap((c) => [[c.name, c.who], c.within]), ...m.tests.flatMap((t) => t.rows.map((r) => [r.name, ...r.words]))].flat();
		expect(all.length).toBeGreaterThan(60);
		for (const w of all) expect(sign).toContain(w);
		expect(sign).toContain('1 of 2, before the article is measured');
		expect(sign).not.toContain('{');
	});

	it('shows two tests of different severity as different, in g rms', async () => {
		const html = (await board(first())).html();
		expect(words(part(html, 'sheet-test-0'))).toContain('1X+: 2.6 g rms');
		expect(words(part(html, 'sheet-test-1'))).toContain('1X+: 3.68 g rms');
	});

	it("sets an author's own text apart, as no part of what is signed", async () => {
		const html = (await board(first())).html();
		const notes = part(part(html, 'sheet-test-0'), 'sheet-notes');
		expect(words(notes)).toContain('Not part of what is signed');
		expect(words(notes)).toContain('within 3 dB');
		expect(words(html.replaceAll(notes, ''))).not.toContain('Handle with care');
	});

	it('cannot be given while a test cannot be shown, and says why', async () => {
		const s = first();
		s.to_sign = { ...s.to_sign!, sheet: null, not_shown: 'Life 1 cannot be shown: channel 9 is not in the table.' };
		const { series, html } = await board(s);
		series.setOperator('Robin Person');
		series.draftFor(`${s.folder}/${s.to_sign.digest}`).read = true;
		expect(words(part(html(), 'sign-why'))).toContain('What cannot be shown cannot be signed. Life 1 cannot be shown');
		expect(html()).toMatch(/aria-disabled="true"[^>]*data-testid="sign-act"/);
		s.to_sign = { ...s.to_sign!, not_shown: null };
		const reading = await board(s);
		reading.series.setOperator('Robin Person');
		expect(words(part(reading.html(), 'sign-why'))).toContain('still being read');
		expect(reading.html()).toMatch(/aria-disabled="true"[^>]*data-testid="sign-act"/);
		expect(reading.html()).not.toContain('Not Shown');
		const good = await board(first());
		good.series.setOperator('Robin Person');
		good.series.draftFor(`${s.folder}/${s.to_sign.digest}`).read = true;
		expect(good.html()).toMatch(/aria-disabled="false"[^>]*data-testid="sign-act"/);
	});

	it('cannot be given to a series the service knows will stop, and names the test and why', async () => {
		const s = first();
		s.to_sign = { ...s.to_sign!, would_stop: [{ test: 'Life 1', reason: 'limit_scatter', message: 'The abort margin is too near.' }, { test: null, reason: 'model_not_the_one', message: 'It is another model.' }] };
		const { series, html } = await board(s);
		series.setOperator('Robin Person');
		series.draftFor(`${s.folder}/${s.to_sign.digest}`).read = true;
		const listed = words(part(html(), 'sign-would-stop'));
		expect(listed).toContain('Life 1: The abort margin is too near.');
		expect(listed).toContain('The whole series: It is another model.');
		expect(words(part(html(), 'sign-why'))).toContain('It would stop');
		expect(html()).toMatch(/aria-disabled="true"[^>]*data-testid="sign-act"/);
		expect((await board(first())).html()).not.toContain('data-testid="sign-would-stop"');
	});

	it('says what only a measurement can tell', async () => {
		expect(words(part((await board(first())).html(), 'sheet-later'))).toContain('the check before each test measures it');
	});

	it('says of a no at the second signature the releases its stop has, and no others', () => {
		const rules = JSON.parse(at('schema/golden/series_rules.json')) as { rule: keyof typeof DECLINED; choices: string[] }[];
		for (const { rule, choices } of rules.filter((r) => r.rule in DECLINED)) expect(DECLINED[rule], rule).toEqual(choices);
		expect(declineMeans('A')).toContain('The stop then offers End the Series, Leave the Test Out, Tailor Again or Go On.');
		expect(declineMeans('')).toContain('The stop then offers End the Series or Do the Step Again.');
		expect(declineMeans('')).not.toContain('Leave the Test Out');
		expect(declineMeans(null)).toMatch(/For one test, the stop.*Leave the Test Out.*For all of it, the stop then offers End the Series or Do the Step Again\./);
	});

	it('can be declined, and the series put down', async () => {
		const html = (await board(first())).html();
		expect(html).toContain('data-testid="sign-not"');
		expect(html).toContain('data-testid="unload-act"');
		expect((await board({ ...second(), state: 'running', to_sign: null })).html()).not.toContain('data-testid="unload-act"');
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
	it('shows each exact revision, its hashes, and that nothing is outside', async () => {
		const html = (await board(second())).html();
		const sign = part(html, 'series-sign');
		const t = (second().to_sign!.shown.tests as Record<string, string>[])[0];
		expect(html).toContain('data-phase="setups"');
		for (const h of [t.specification_sha256, t.derivation_sha256, t.setup, second().to_sign!.digest]) expect(words(sign)).toContain(h);
		expect(words(part(sign, 'sign-outside'))).toContain('Nothing Is Outside the Policy');
		expect(words(sign)).toContain('Sign These Tests');
		// The step itself waits for a signature: nothing runs.
		expect(part(html, 'series-step-2')).toContain('Waiting for a Signature');
	});

	it('says who may give it, holds it from the first signer where two people are needed, and says so where one may give both', async () => {
		const by = second().signatures[0].by;
		const two = await board(withTerm(second(), TWO_PEOPLE('required')));
		two.series.draftFor(`${second().folder}/${second().to_sign!.digest}`).read = true;
		two.series.setOperator(` ${by.toUpperCase()} `);
		expect(words(part(two.html(), 'sign-for'))).toContain(`Somebody other than ${by} gives it.`);
		expect(words(part(two.html(), 'sign-why'))).toContain('This series needs a second person');
		const one = await board(withTerm(second(), TWO_PEOPLE('not_required')));
		one.series.draftFor(`${second().folder}/${second().to_sign!.digest}`).read = true;
		one.series.setOperator(by);
		expect(words(part(one.html(), 'sign-same'))).toContain('Both signatures will be by the same person');
		expect(one.html()).toMatch(/aria-disabled="false"[^>]*data-testid="sign-act"/);
	});

	it('says what leaving the setup unstated leads to, under the terms that hold', async () => {
		const term = (value: 'person' | 'step'): SeriesTerm => ({ term: 'on_compared', value, test: null, words: 'w' });
		const starts: SeriesTerm = { term: 'start_mode', value: 'step', test: 'A', words: 'w' };
		expect(words(part((await board(withTerm(withTerm(second(), starts), term('person')))).html(), 'sign-untouched-means'))).toContain('the series will stop at its first check');
		expect(words(part((await board(withTerm(second(), term('step')))).html(), 'sign-untouched-means'))).toContain('none starts at level');
	});

	it('says on the board, once armed, that one person gave both', async () => {
		const said = 'Both signatures are by the same person, A. Engineer.';
		expect(words((await board({ ...second(), state: 'running', to_sign: null, same_person: said })).html())).toContain(said);
	});

	it('shows what is outside the policy and who accepted it', async () => {
		const s = second();
		Object.assign((s.to_sign!.shown.tests as object[])[0], { outside: ['The notch is 9 dB deep, over the 3 dB allowed.'], accepted_by: 'A. Engineer' });
		const sign = words(part((await board(s)).html(), 'series-sign'));
		expect(sign).toContain('Outside the Policy The notch is 9 dB deep, over the 3 dB allowed.');
		expect(sign).toContain('Accepted by A. Engineer.');
	});
});

describe('the buttons', () => {
	/** Each act's button with everything typed that a person types, by its test id. */
	const BUTTONS: Record<string, SeriesVerb> = { 'sign-act': 'sign', 'series-start': 'start', 'series-stop-act': 'stop', 'release-act': 'release', 'unload-act': 'unload', 'series-load-act': 'load', 'plan-build': 'build' };
	const live = (html: string, id: string) => {
		const button = new RegExp(`<button[^>]*data-testid="${id}"[^>]*>`).exec(html)?.[0];
		return button === undefined ? null : !button.includes('aria-disabled="true"');
	};

	it('are live only for an act the service takes in that state', async () => {
		const states: [string, SeriesStatus][] = [
			['unsigned', first()],
			['ready', { ...second(), state: 'ready', to_sign: null }],
			['running', { ...second(), state: 'running', to_sign: null }],
			['waiting_for_signature', second()],
			['stopped', stopped()],
			['stopped_held', stopped()],
			['completed', { ...second(), state: 'completed', to_sign: null }],
			['ended', { ...second(), state: 'ended', to_sign: null }]
		];
		for (const [name, status] of states) {
			const takes = TAKES[name as keyof typeof TAKES];
			const { series, html } = await board(status, PERSON_HOLDS, { takes });
			series.setPath('prepared/one');
			series.setOperator('A. Engineer');
			for (const [id, verb] of Object.entries(BUTTONS)) if (live(html(), id)) expect(takes, `${name}: ${id}`).toContain(verb);
			for (const verb of Object.values(BUTTONS)) expect(series.whyNo(verb) === null, `${name}: ${verb}`).toBe(takes.includes(verb));
		}
		const held = await board(stopped(), PERSON_HOLDS, { takes: TAKES.stopped_held });
		held.series.setOperator('A. Engineer');
		expect(live(held.html(), 'unload-act')).toBe(false);
		expect(words(part(held.html(), 'unload-why'))).toContain('Release the stop first');
	});

	it('wait on a hardware station, but for ending, declining and putting down', async () => {
		const { series } = await board(first(), PERSON_HOLDS, { hardware: true });
		for (const verb of ['build', 'load', 'sign'] as const) expect(series.whyNo(verb), verb).toBe(SIMULATOR_ONLY);
		for (const verb of ['decline', 'unload'] as const) expect(series.whyNo(verb), verb).toBeNull();
		const at = await board(stopped(), PERSON_HOLDS, { hardware: true });
		expect(at.series.whyNo('release', 'go_on')).toBe(SIMULATOR_ONLY);
		expect(at.series.whyNo('release', 'end')).toBeNull();
	});
});

describe('a stop', () => {
	it('shows the rule, what was measured against its gates, and only the releases that rule allows', async () => {
		const html = (await board(stopped())).html();
		const stop = part(html, 'series-stop');
		expect(words(stop)).toContain('Stopped: The Article Had Changed Before the Test');
		expect(words(stop)).toContain(RULE_WORDS.before_changed);
		expect(words(html)).not.toMatch(/before_changed|person_only|operator_stop/);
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
		const { series, html } = await board(stopped({ proposals: [PROPOSED] }), PERSON_HOLDS, { takes: TAKES.stopped_proposal });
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
	it('calls the policy signed only while a signature stands', async () => {
		const over = { ...second(), state: 'ended', to_sign: null } as SeriesStatus;
		expect(words(part((await board(over)).html(), 'series-signed'))).toContain('Signed Policy and Terms');
		const none = { ...over, signatures: over.signatures.map((s) => ({ ...s, void: true })) };
		expect(words(part((await board(none)).html(), 'series-signed'))).toContain('Policy and Terms, Not Signed');
	});

	it('says that nothing is left to stop once the series is over', async () => {
		const html = (await board({ ...second(), state: 'completed', to_sign: null } as SeriesStatus)).html();
		expect(words(part(html, 'series-stop-words'))).toContain('The series is over');
		expect(words(part(html, 'series-stop-words'))).not.toContain('can go on');
	});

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
		const none = { ...first(), state: 'none' as const, name: null, steps: [], to_sign: null, given: null, folder: null };
		const html = (await board(none, PERSON_HOLDS, { list: golden('response_list') })).html();
		expect(html).toContain('series-resume-20261223T120000Z_Bracket');
		expect(html).not.toContain('series-stop-act');
		// Each prepared one by its name, article, tests and date; one that cannot be read says why and is not offered.
		expect(words(part(html, 'series-prepared'))).toMatch(/Bracket, Vertical Bracket, serial SN 7\. 2 tests: A, B Folder prepared\/bracket, .*2026/);
		expect(html).toContain('series-load-prepared/bracket');
		expect(words(html)).toContain('The series has no tests.');
		expect(html).not.toContain('series-load-prepared/old');
		// One the service was stopped in the middle of is told first, by its name.
		expect(words(part(html, 'series-interrupted'))).toMatch(/Interrupted Bracket, Vertical was interrupted\. .* Open It/);
		const down = golden<SeriesList>('response_list');
		expect((await board(none, PERSON_HOLDS, { list: { ...down, saved: down.saved.map((s) => ({ ...s, state: 'stopped' as const, put_down: true })) } })).html()).not.toContain('series-interrupted');
	});
});

describe('how a step is going', () => {
	const RUN = { state: 'running', phase: 'engaged', level_db: -3, remaining_at_level_s: 4, at_level_s: 6, alarm: false, control_error_db: [0.2, -0.4] } as Partial<MimoStatus>;
	const going = (step: number, test = second()): SeriesStatus => ({ ...test, state: 'running', step, to_sign: null, steps: test.steps.map((s) => ({ ...s, state: s.index < step ? ('done' as const) : s.index === step ? ('running' as const) : ('pending' as const) })) });

	it('says the level, what is left at full level, and what is left of the series', async () => {
		// Levels -3 dB for 10 s and 0 dB for 60 s, and a check of 40 s after it.
		const html = (await board(going(4), PERSON_HOLDS, { run: RUN })).html();
		expect(words(part(html, 'series-now')).trim()).toBe('At -3 dB, full level in 4 s, then 60 s to run; about 2 min left in the series.');
		expect(nowWords(going(4), { ...RUN, level_db: 0, remaining_at_level_s: 20 } as MimoStatus)!.text).toBe('At full level, 20 s to run; about 60 s left in the series');
		expect(left(going(3), null)).toBe(150);
		// It counts down through a lower level, whose rest the service does not say, and through a check.
		const low = (at_level_s: number) => ({ ...RUN, remaining_at_level_s: null, at_level_s }) as MimoStatus;
		expect([left(going(4), low(2)), left(going(4), low(9))]).toEqual([108, 101]);
		expect(nowWords(going(4), low(6))!.text).toContain('At -3 dB, full level in 4 s, then 60 s to run');
		const checking = { ...RUN, phase: 'model_check', level_db: null, model: { playing: { seconds_left: 12 } } } as unknown as MimoStatus;
		expect(left(going(3), checking)).toBe(122);
		expect(nowWords(going(3), checking)!.text).toBe('Low-level check, about 12 s left; about 2 min left in the series');
		// A test left out takes none of it, whatever is still ahead of the others.
		const out = going(3);
		const rest = { ...out, steps: out.steps.map((s) => (s.index >= 3 ? { ...s, state: 'left_out' as const } : s)) };
		expect(left(rest, null)).toBe(0);
	});

	it('says how long a check takes, and that time a person holds is not counted', async () => {
		const html = (await board(going(3))).html();
		expect(words(part(html, 'series-now'))).toContain('Low-level check, about 40 s; about 3 min left in the series');
		const s = going(3);
		expect(nowWords({ ...s, tests: s.tests.map((t) => ({ ...t, levels: [[-3, null], [0, 60]] })) }, null)!.text).toContain('and the time a person holds a level');
		expect(nowWords({ ...s, tests: s.tests.map((t) => ({ ...t, levels: null })) }, null)!.text).toBe('Low-level check, about 40 s');
		expect(span(5400)).toBe('1 h 30 min');
	});

	/** Every state of the series, with every state of the station's run it can meet, against each line of the bar. */
	const RUNS: Record<string, Partial<MimoStatus> | null> = {
		none: null,
		before: { ...RUN, state: 'finished', run_id: 'another' },
		starting: { ...RUN, state: 'armed', phase: 'sysid', level_db: null, remaining_at_level_s: null },
		climbing: RUN,
		held: { ...RUN, state: 'review', phase: 'awaiting_review' },
		stopping: { ...RUN, state: 'stopping' },
		over: { ...RUN, state: 'finished', run_id: 'this' }
	};
	const LINES: [step: number, run: string, stop: boolean, says: RegExp][] = [
		[0, 'none', false, /^The article model is being read; about/],
		[0, 'none', true, /^The article model is being read to its end, and then the series stops$/],
		[1, 'before', false, /^The test is being tailored and its response predicted; about/],
		[1, 'before', true, /^The test is being tailored to its end, and then the series stops$/],
		[3, 'starting', false, /^Low-level check, about 40 s; about/],
		[3, 'stopping', true, /^The check is being stopped: its run ramps down$/],
		[4, 'starting', false, /^The test is starting; about/],
		[4, 'climbing', false, /^At -3 dB, full level in 4 s/],
		[4, 'held', false, /^The test is held before it goes on; about/],
		[4, 'over', false, /^The test has ended, and its record is being read and judged$/],
		[4, 'climbing', true, /^The test is being stopped: it ramps down$/],
		[4, 'stopping', true, /^The test is being stopped: it ramps down$/],
		[4, 'stopping', false, /^The test is being stopped: it ramps down$/],
		[4, 'over', true, /^What was playing has ended, and its record is being read$/],
		[5, 'stopping', true, /^The check is being stopped: its run ramps down$/]
	];

	it('says for every step and run only what is so: no time left once it stops or is over, and no start of a test that ends', () => {
		for (const [step, run, stop, says] of LINES) {
			const text = nowWords({ ...going(step), run_id: 'this' }, RUNS[run] as MimoStatus | null, stop)?.text ?? '';
			expect(text, `${step} ${run} ${stop}`).toMatch(says);
			if (stop || run === 'stopping' || run === 'over') expect(text, `${step} ${run} ${stop}`).not.toMatch(/left in the series|starting/);
		}
		expect(nowWords(going(2), null)).toBeNull();
		for (const state of ['unsigned', 'ready', 'waiting_for_signature', 'stopped', 'completed', 'ended', 'none'] as const) expect(nowWords({ ...going(4), state }, RUNS.climbing as MimoStatus), state).toBeNull();
	});

	it('has a line of the bar for every state, and speaks of a stop only where there is one to ask for or under way', () => {
		const lines = (Object.keys(STATE_WORDS) as SeriesStatus['state'][]).flatMap((s) => [[s, barWords(s, false, false)], [s, barWords(s, false, true)]] as const);
		for (const [state, line] of lines) {
			expect(line.includes('Stop the Series ramps'), state).toBe(state === 'running');
			expect(line.startsWith('Stopping'), state).toBe(false);
			if (!['running', 'none', 'completed', 'ended'].includes(state)) expect(line, state).toMatch(/[Nn]othing play/);
		}
		expect(barWords('running', true, true)).toMatch(/^Stopping\. The test under way ramps down/);
		expect(barWords('stopped', false, true)).toContain('held on the station');
	});

	it('tells an alarm by word and shape, and nothing while the series waits', async () => {
		const now = part((await board(going(4), PERSON_HOLDS, { run: { ...RUN, alarm: true } })).html(), 'series-now');
		expect(words(now)).toContain('Alarm: a control is outside its alarm lines (rms error -0.4 dB)');
		expect(now).toContain('<svg');
		expect((await board(stopped())).html()).not.toContain('series-now');
	});
});

describe('a lost connection', () => {
	it('is said before what was last known, and nothing is claimed that is not known', async () => {
		const { client, html } = await board({ ...second(), state: 'running', to_sign: null, step: 4 }, PERSON_HOLDS, { mimoLive: true });
		client.isOpen = false;
		client.status = 'closed';
		const bar = words(part(html(), 'series-bar'));
		expect(bar).toContain('Connection Lost. Last Known: Running');
		expect(bar).not.toContain('In Control');
		expect(html()).toMatch(/aria-disabled="true"[^>]*data-testid="series-abort"/);
	});
});

describe("the test's own screen", () => {
	it('sends the person to the board in place of an act the service would refuse', async () => {
		const { app } = await board(stopped());
		const mimo = new HeldMimoState(app.acquire, { local: null });
		expect(mimo.model.acknowledgeWhy).not.toBe(BELONGS);
		mimo.inSeries = () => app.series.underWay;
		expect(mimo.model.acknowledgeWhy).toBe(BELONGS);
		expect(mimo.model.checkWhy).toBe(BELONGS);
		const note = words(render(SeriesRunNote, { props: { app: app as never } }).body);
		expect(note.replaceAll(' ,', ',')).toContain(`The Series Is Stopped ${BELONGS} Bracket, vertical, A.`);
		expect(note).toContain('Go to the Series Board');
	});

	it("a series' model does not become the choice in the setup a person is writing", async () => {
		const { app } = await board(stopped());
		const mimo = new HeldMimoState(app.acquire, { local: null });
		const { model } = JSON.parse(at('schema/golden/event_mimo_random_model.json')).data;
		const loaded = { state: 'configured', run_id: 'm-9', model } as unknown as MimoStatus;
		mimo.inSeries = () => app.series.underWay;
		mimo.model.onState(null, loaded);
		expect(mimo.model.draft.source).toBe('identify');
		mimo.inSeries = () => false;
		mimo.model.onState(null, loaded);
		expect([mimo.model.draft.source, mimo.model.draft.path]).toEqual(['model', model.path]);
	});

	it("a refusal of the test's shown here can be closed", async () => {
		const { app, html } = await board(stopped());
		app.mimo.refusal = { title: 'Not Taken', message: 'No.' } as never;
		expect(html()).toContain('series-run-refusal-close');
	});
});

describe('what a step found', () => {
	const found = (saw: Record<string, unknown>) => render(SeriesFound, { props: { saw } }).body.replace(/<!--[^]*?-->/g, '');

	it('gives a check in percent, with every gauge, the worst one, and what the article had of it', () => {
		const saw = record().find((e) => e.rule === 'before_changed')!.saw!;
		const gauge = (channel: number, label: string, value: number) => ({ channel, label, judged: 1, changed: value > 0.1, worst: { center_hz: 400, value } });
		const html = found({ ...saw, shown: { gauges: [gauge(1, '1X+', 0.04), gauge(2, '2X+', 0.163)], exposure: { seconds: 47.3, response_rms: [{ channel: 1, label: '1X+', unit: 'g', rms: 0.12 }] } } });
		expect(words(part(html, 'found-decided'))).toContain('30.0%, all gauges together, in the band at 400 Hz');
		expect(words(part(html, 'found-check'))).toContain('Under 5.0% it is Current, over 10.0% Changed');
		expect(words(part(html, 'found-exposure'))).toContain('47.3 s: 1X+ 0.12 g rms');
		expect(words(part(html, 'found-gauges'))).toMatch(/1X\+ 4\.0% .* 2X\+ 16\.3%/);
	});

	it('shows the number the verdict was made on, whose it is, and the other reading as the other', () => {
		const saw = record().find((e) => e.rule === 'before_changed')!.saw!;
		const entry = obj(saw.entry);
		const reading = { ...obj(entry.reading), worst_third_octave: { center_hz: 500, value: 0.0201 }, worst_gauge: { channel: 2, center_hz: 400, value: 0.12 } };
		const gauges = [{ channel: 1, label: '1X+', judged: 1, changed: false, worst: { center_hz: 500, value: 0.02 } }, { channel: 2, label: '2X+', judged: 1, changed: true, worst: { center_hz: 400, value: 0.12 } }];
		const one = found({ ...saw, entry: { ...entry, reading }, shown: { gauges }, decided: { by: 'value', value: 0.12, center_hz: 400, channel: 2, gauge: '2X+' } });
		expect(words(part(one, 'found-decided'))).toContain('The verdict was made on 12.0%, 2X+ by itself, in the band at 400 Hz');
		expect(words(part(one, 'found-other'))).toContain('The other reading 2.0%, all gauges together, in the band at 500 Hz');
		const less = { ...reading, worst_gauge: { channel: 2, center_hz: 400, value: 0.01 } };
		const all = found({ ...saw, entry: { ...entry, reading: less }, shown: { gauges }, decided: { by: 'resonance', value: 0.0201, center_hz: 500, channel: null, gauge: null } });
		expect(words(part(all, 'found-decided'))).toContain('2.0%, all gauges together, in the band at 500 Hz. A resonance came or went');
		const moved = found({ ...saw, entry: { ...entry, reading: less }, shown: { gauges }, decided: { by: 'resonance_moved', value: 0.0201, center_hz: 500, channel: null, gauge: null, resonance: { mode: 4, f_before_hz: 412.5, f_after_hz: 404.25, shift_percent: -2 } } });
		expect(words(part(moved, 'found-decided'))).toContain('Resonance 4 moved -2.00%, so it does not read Current');
		const aside = found({ ...saw, entry: { ...entry, reading: less }, shown: { gauges }, decided: { by: 'value', value: 0.0201, center_hz: 500, channel: null, gauge: null, bands_not_judged: [{ center_hz: 25, value: 0.4, noise: 0.5, whole: true }] } });
		expect(words(part(aside, 'found-decided'))).toContain('The 25 Hz band could not be judged: noise alone could make it');
		expect(words(part(all, 'found-other'))).toContain('1.0%, 2X+ by itself, the most of any one gauge, in the band at 400 Hz');
	});

	it('gives an early end its level, its seconds at full level, its folder, and what doing it again adds', () => {
		const w = words(part(found({ outcome: 'ended', reason: 'x', message: 'y', folder: '/data/runs/one', reached: { level_db: -3, full_level_s: 0, of_s: 40 } }), 'found-ended'));
		expect(w).toContain('-3 dB from full level');
		expect(w).toContain('0 s of 40 s');
		expect(w).toContain('Run folder one');
		expect(w).toContain('Adds 40 s at full level to the 0 s already given');
	});
});

describe('the end of a series', () => {
	it('is told by what each test came to, and is no completion when one did not complete', async () => {
		const outcome = 'Ended: 0 of 2 tests completed. 1 stopped by a person, 1 did not leave its check.';
		const tests = [
			{ test: 'A', end: 'stopped_by_person' as const, words: 'Stopped by a person', levels: null },
			{ test: 'B', end: 'did_not_leave_check' as const, words: 'Did not leave its check', levels: null }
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
		for (const e of record()) expect(words(part(html, `record-${e.seq}`)), e.rule).toContain(decisionTitle(e.rule));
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
