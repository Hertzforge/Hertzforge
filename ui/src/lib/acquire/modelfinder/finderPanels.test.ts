// @vitest-environment node
/** The Model Finder's panels rendered over the goldens' states: each answer in words, and only what the service allows offered. */
import { readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { FinderCheck, FinderClosingVerdict, FinderPart, FinderRelease, FinderRun, FinderState } from '$lib/protocol/modelFinder';
import { getApp } from '$lib/app/state.svelte';
import FinderAhead from './FinderAhead.svelte';
import FinderArticle from './FinderArticle.svelte';
import FinderLevels from './FinderLevels.svelte';
import { defaultFinderSetup } from './finderSetup';
import FinderBefore from './FinderBefore.svelte';
import { CLOSING_WORDS, closingTitle, endWords, lostWords, overLimitWords, repeatWords, setAsideWords, verdictMark } from './finderWords';
import FinderEndCard from './FinderEndCard.svelte';
import FinderHere from './FinderHere.svelte';
import FinderHoldCard from './FinderHoldCard.svelte';
import FinderMatrixPanel from './FinderMatrix.svelte';
import FinderPlaying from './FinderPlaying.svelte';
import FinderProtections from './FinderProtections.svelte';
import FinderRunPanel from './FinderRun.svelte';
import FinderSummary from './FinderSummary.svelte';
import FinderLowerCeiling from './FinderLowerCeiling.svelte';
import FinderTypedCeiling from './FinderTypedCeiling.svelte';
import StateChip from '../StateChip.svelte';
import { finderActions, lowerCeilingAction, releaseAction, settingAction, surveyAgainAction, type FinderVerbContext } from './finderVerbs';

const DIR = `${dirname(fileURLToPath(import.meta.url))}/../../../../../schema/golden/`;
const golden = (name: string) => JSON.parse(readFileSync(`${DIR}${name}.json`, 'utf-8'));
const HELD = golden('event_model_finder_status').data as FinderRun;
const DONE = golden('event_model_finder_finished').data as FinderRun;
const PLAYING = golden('event_model_finder_playing').data as FinderRun;
const NEXT = golden('event_model_finder_next').data as FinderRun;
const FAILED = golden('event_model_finder_failed').data as FinderRun;
const SIM_ONLY = golden('response_error_model_finder_simulator_only').error.message as string;
const ctx = (over: Partial<FinderVerbContext> = {}): FinderVerbContext => ({ connected: true, controller: true, run: null, setup: 'none', setupErrors: 0, pending: null, busy: null, runsHere: { allowed: true, reason: null, message: null }, ...over });
const OPENER = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
/** Text of the markup, without tags or runs of space. */
const words = (html: string) => html.replace(/<!--.*?-->/gs, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

/** A store reduced to what the panels read. */
function finder(now: FinderRun | null, over: Record<string, unknown> = {}) {
	const c = ctx({ run: now, setup: 'applied' });
	return { now, isLive: !!now && now.state !== 'finished', isController: true, setupStatus: 'applied', runsHere: { allowed: true, reason: null, message: null } as FinderCheck['runs_here'], setting: settingAction(c), again: surveyAgainAction({ ...c, run: now }), gauges: now?.plan.gauges ?? [], gauge: now?.plan.gauges[0] ?? null, shown: { gauge: null, drive: null, burst: null }, live: null, lowering: lowerCeilingAction(c), holdAction: (a: never, r: string, n: string) => releaseAction(c, a, r, n), record: null, status: now as FinderState | null, driven: { driven_s: now?.clock.driven_s ?? 0, left_s: now?.clock.left_s ?? 0, frame: null, frames: null }, ...over } as never;
}

describe('the ceiling a person types for the article', () => {
	const TYPED = golden('event_model_finder_typed_ceiling').data as FinderRun;
	const before = { ...TYPED, state: 'configured', hold: null, ceiling: { ...TYPED.ceiling, typed: undefined } } as FinderRun;
	const panel = (now: FinderRun, controller = true) => render(FinderTypedCeiling, { props: { finder: finder(now, { setting: settingAction(ctx({ run: now, setup: 'applied', controller })) }) } }).body;
	const disabled = (html: string, id: string) => new RegExp(`<input[^>]*id="${id}"[^>]*disabled`).test(html) || new RegExp(`<input[^>]*disabled[^>]*id="${id}"`).test(html);
	it('starts empty and says what is missing', () => {
		expect(words(panel(before))).toMatch(/Ceiling for This Article .*Not typed yet\. .*with your name/);
		expect(disabled(panel(before), 'mf-typed-name')).toBe(false);
	});
	it('is read-only on a seat that does not hold control', () => {
		expect(disabled(panel(before, false), 'mf-typed-name')).toBe(true);
		expect(words(panel(before, false))).toContain('Take control to change this.');
	});
	it('can be lowered on the run screen while the run is live, and shows who lowered it last', () => {
		const lower = (now: FinderRun, controller = true) => render(FinderLowerCeiling, { props: { finder: finder(now, { lowering: lowerCeilingAction(ctx({ run: now, setup: 'applied', controller })) }) } }).body;
		const live = { ...TYPED, state: 'running', hold: null } as FinderRun;
		expect(words(lower(live))).toMatch(/Lowered to 60% by A\. Person: Lowered while it was held\. .*Lower the Ceiling/);
		expect(lower(live)).toContain('aria-disabled="false"');
		expect(lower(live, false)).toContain('aria-disabled="true"');
		expect(words(lower(live, false))).toContain('Take control to lower the ceiling.');
		// one nobody typed is not lowered in a run, and one of a run that ended or is not armed neither
		for (const now of [PLAYING, before, { ...live, state: 'finished' } as FinderRun]) expect(lower(now)).not.toContain('mf-lower"');
	});
	it('is named with the highest level played, and certifies nothing, on the end card', () => {
		const ended = { ...DONE, ceiling: TYPED.ceiling } as FinderRun;
		const said = words(render(FinderEndCard, { props: { finder: finder(ended), opener: OPENER, modelOpener: OPENER } }).body);
		expect(said).toContain('Ceiling typed by A. Person: 75% of the highest test, lowered to 60% by A. Person. Highest level played: 53.1%.');
		expect(said).toContain('does not certify any level as safe for another signal');
		// and beside it how far the resonances changed, with the smallest change told
		expect(said).toContain('Resonance 1 fell 6.25% with level');
		expect(said).toContain('The smallest change this measurement can tell there is 0.5%.');
	});
});

describe('what the end of a run broke off', () => {
	const ABORTED = golden('event_model_finder_aborted').data as FinderRun;
	const card = (now: FinderRun) => words(render(FinderEndCard, { props: { finder: finder(now), opener: OPENER, modelOpener: OPENER } }).body);
	const opener = OPENER;
	const steps = (now: FinderRun) => words(render(FinderRunPanel, { props: { finder: finder(now, { actions: finderActions(ctx({ run: now, setup: 'applied' })), primary: null, run: { state: now.state }, chip: { state: now.state, label: now.state, detail: '' }, burst: null, log: [{ seq: 1, at_unix: 1, frame: 0, kind: 'note', text: 'The resonance at 92.0 Hz is 1.4 lines wide at half power.' }], logs: [] }), abortKeys: 'Esc', opener, modelOpener: opener } }).body);
	it('is on the end card with its length, its highest reading and who ended it', () => {
		expect(card(ABORTED)).toMatch(/Not Finished, Left Out .*Burst 2, .*Aborted by Shell .*3\.[23] s .*4\.0 dB under its limit at 143 Hz/);
		expect(card(DONE)).not.toContain('Left Out');
	});
	it('is said of the burst and of the survey in the steps, and never as not measured', () => {
		expect(steps(ABORTED)).toMatch(/Left Out .*It was aborted by Shell after 3\.2 s/);
		const out = { ...ABORTED.end!.left_out!, part: 'closing_survey' as const, burst: null, asked_db: null, highest: null };
		const said = steps({ ...ABORTED, bursts: ABORTED.bursts.slice(0, 1), end: { ...ABORTED.end!, outcome: 'operator_stop', part: 'closing_survey', left_out: out } });
		expect(said).toMatch(/Closing Survey Not finished, left out\./);
		expect(card({ ...ABORTED, end: { ...ABORTED.end!, left_out: { ...out, ended_by: 'fault', by: null } } })).toMatch(/Closing Survey .*Ended by a fault/);
	});
});

describe('the end of a run whose article read different', () => {
	const done = { outcome: 'completed', reason: null } as const;
	it('is no plain Completed, and sends the person to a later survey, until one finds it back', () => {
		expect(endWords(done, [], undefined, { verdict: 'different' })).toMatchObject({ title: 'Completed, Different at the End', next: expect.stringContaining('survey it again') });
		expect(endWords(done, [{ hold: 'not_judged', action: 'continue' }], undefined, { verdict: 'different' }).next).toContain('survey it again');
	});
	const VERDICTS = Object.keys(CLOSING_WORDS) as FinderClosingVerdict[];
	it('is a plain Completed, on the card and in the header, only when the article read unchanged', async () => {
		// the verdicts are the contract's own, so a new one is not left without words
		const schema = JSON.parse(readFileSync(`${DIR}../protocol.schema.json`, 'utf-8')).$defs.modelFinderRun.properties.closing;
		const listed = JSON.stringify(schema).match(/"verdict":\{"enum":(\[[^\]]+\])/)![1];
		expect([...VERDICTS].sort()).toEqual((JSON.parse(listed) as string[]).sort());
		const { ModelFinderStore } = await import('./finderStore.svelte');
		const header = Object.getOwnPropertyDescriptor(ModelFinderStore.prototype, 'outcomeWords')!.get!;
		for (const verdict of [...VERDICTS, null]) {
			const closing = verdict && { verdict };
			const said = endWords(done, [], undefined, closing);
			const chip = header.call({ now: { end: done, closing, released: [] } }).completed;
			if (verdict === 'current') {
				expect([said.title, chip]).toEqual(['Completed', 'Completed']);
				continue;
			}
			expect(said.title).toBe(`Completed, ${closingTitle(closing)}`);
			expect(chip).toBe(said.title);
			if (verdict === 'came_back') continue;
			// a card that says so never sends a person straight on to the model
			for (const released of [[], [{ hold: 'not_judged', action: 'continue' }]] as Pick<FinderRelease, 'hold' | 'action'>[][]) {
				const next = endWords(done, released, undefined, closing).next;
				expect(next).not.toMatch(/^Open the model/);
				expect(next).toMatch(/survey it again|Look at the article/);
			}
			if (verdict) expect(endWords({ outcome: 'budget', reason: null }, [], undefined, closing).next).toMatch(/survey it again below.*raise the budget/);
		}
		expect(endWords(done, [], undefined, { verdict: 'not_judged_setup' }).next).toContain('Check the gauges');
		expect(endWords(done, [], undefined, { verdict: 'coming_back' }).title).toBe('Completed, Not Back Within the Time Allowed');
	});
	it('has a tick in the header only where nothing is left to look into, and a triangle elsewhere', async () => {
		const { ModelFinderStore } = await import('./finderStore.svelte');
		const caution = Object.getOwnPropertyDescriptor(ModelFinderStore.prototype, 'outcomeCaution')!.get!;
		const mark = (verdict: FinderClosingVerdict | null, released: { action: string }[] = [], outcome = 'completed') => {
			const run = { ...DONE, end: { ...DONE.end!, outcome } } as FinderRun;
			const html = render(StateChip, { props: { run: run as never, caution: caution.call({ now: { end: run.end, closing: verdict && { verdict }, released } }) } }).body;
			return html.match(/data-mark="(\w+)"/)![1];
		};
		for (const verdict of [...VERDICTS, null]) expect(mark(verdict), String(verdict)).toBe(verdict === 'current' || verdict === 'came_back' ? 'check' : 'triangle');
		expect(mark('current', [{ action: 'continue' }])).toBe('triangle');
		expect(mark('different', [], 'operator_stop')).toBe('square');
	});
	it('says of a stop, in every part, what was played of the closing survey', () => {
		const stop = (part: FinderPart | null, finished = 0, left_out: { part: 'closing_survey' } | null = null) => endWords({ outcome: 'operator_stop', reason: null, part, left_out }, [], undefined, null, Array(finished).fill({ part: 'closing_survey' })).next;
		for (const part of [null, 'noise', 'opening_survey_1', 'opening_survey_2', 'climb'] as const) expect(stop(part)).toContain('The closing survey was not played');
		expect(stop('closing_survey', 0, { part: 'closing_survey' })).toContain('The closing survey was started and stopped before it was finished');
		// stopped between the climb and the first frame of the survey: nothing of it was driven
		expect(stop('closing_survey')).toContain('nothing was playing when it was stopped');
		expect(stop('closing_survey')).not.toContain('started and stopped');
		expect(stop('closing_survey', 1)).toContain('stopped after one closing survey, which did not match the opening one');
		expect(stop('closing_survey', 3)).toContain('stopped after 3 closing surveys, none of which matched the opening one');
		for (const n of [0, 1, 3]) expect(stop('closing_survey', n)).not.toContain('was not played');
		// the card gives both to the words
		const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
		const now = { ...DONE, closing: null, end: { ...DONE.end!, outcome: 'operator_stop' as const, part: 'closing_survey' as const, left_out: { ...(golden('event_model_finder_aborted').data as FinderRun).end!.left_out!, part: 'closing_survey' as const, burst: null, asked_db: null, highest: null } }, surveys: DONE.surveys.filter((s) => s.part !== 'closing_survey') };
		const card = (over: Partial<FinderRun>) => words(render(FinderEndCard, { props: { finder: finder({ ...now, ...over }), opener, modelOpener: opener } }).body);
		expect(card({})).toContain('stopped before it was finished');
		expect(card({ surveys: DONE.surveys })).toContain('did not match the opening one');
	});
	it('says that the time over a limit is no life estimate', () => {
		const said = overLimitWords({ time_s: 0.5, equivalents: [{ exponent: 4, seconds: 2 }, { exponent: 8, seconds: 8 }] });
		expect(said).toBe('Over a limit for 0.5 s. By a fatigue curve that is as much as 2 s at the limit (exponent 4) or 8 s at the limit (exponent 8). Neither figure is a life estimate.');
	});
});

describe('a gauge set aside', () => {
	it('is told against the others: as predicted when they are, else by how far', () => {
		const said = (others_db: number) => setAsideWords({ channel: 2, under_db: 19.8, others_db, silent: false }, (c) => `${c}, Cover`);
		expect(said(-0.2)).toBe('2, Cover reads 19.8 dB under what the opening survey predicts; the others read as it predicts.');
		expect(said(3)).toContain('the others read about 3.0 dB under it.');
		expect(said(-3)).toContain('the others read about 3.0 dB over it.');
	});
});

describe('the panels', () => {
	it("say simulator only in the service's own words, and nothing where it may run", () => {
		const html = render(FinderHere, { props: { finder: finder(null, { runsHere: { allowed: false, reason: 'simulator_only', message: SIM_ONLY } }) } }).body;
		expect(words(html)).toContain('Simulator Only');
		expect(words(html)).toContain(SIM_ONLY);
		expect(render(FinderHere, { props: { finder: finder(null) } }).body).not.toContain('mf-simulator-only');
	});

	it('say it above every section of the setup, not in the summary, which folds itself in a narrow window', () => {
		const screen = readFileSync(new URL('./ModelFinderScreen.svelte', import.meta.url), 'utf-8');
		const part = (name: string) => screen.match(new RegExp(`\\{#snippet ${name}\\([^]*?\\{/snippet\\}`))?.[0] ?? '';
		expect(part('files')).toContain('<FinderHere');
		expect(part('summary')).toContain('<FinderSummary');
		expect(readFileSync(new URL('./FinderSummary.svelte', import.meta.url), 'utf-8')).not.toContain('FinderHere');
	});

	it('say how many warnings a complete setup leaves to read and on which step, and that it checks clean only with none', () => {
		const at = (counts: Record<string, { errors: number; warnings: number }>) => {
			const none = Object.fromEntries(['channels', 'article', 'tests', 'levels', 'record'].map((id) => [id, { errors: 0, warnings: 0 }]));
			const current = { ok: true, errors: [], warnings: [], runs_here: { allowed: true, reason: null, message: null }, plan: null };
			const store = finder(null, { setup: defaultFinderSetup(), channels: { controls: [], drives: [], limits: [], monitors: [] }, plan: null, current, counts: { ...none, ...counts }, fieldErrors: {}, local: {}, checking: false, setupStatus: 'none' });
			return render(FinderSummary, { props: { finder: store, onopen: () => {} } }).body;
		};
		expect(words(at({}))).toContain('Nothing is missing: the setup checks clean.');
		const html = at({ channels: { errors: 0, warnings: 1 }, levels: { errors: 0, warnings: 2 } });
		expect(words(html)).not.toContain('checks clean');
		expect(words(html)).toMatch(/Left to Read Nothing is missing\. 3 warnings to read before the run: Channels: 1 warning Levels: 2 warnings/);
		expect(html).toMatch(/<button[^>]*data-testid="mf-warned-levels"/);
		expect(html).not.toContain('mf-warned-tests');
		const wrong = at({ tests: { errors: 1, warnings: 0 }, levels: { errors: 0, warnings: 1 } });
		expect(words(wrong)).toContain('Left to Fix Tests: 1 error');
		expect(wrong).not.toContain('Left to Read');
	});

	it('say before Start how high the run goes, how long, what ends it, what is off, and what Stop leaves out', () => {
		const at = (over: Partial<FinderRun>) => words(render(FinderBefore, { props: { finder: finder({ ...HELD, state: 'configured', ...over }) } }).body);
		const said = at({});
		const top = Math.max(...HELD.plan.rows.filter((r) => r.part === 'level').map((r) => r.response_percent));
		expect(said).toContain(`up to ${Number(top.toPrecision(2))}% of the highest test`);
		expect(said).toContain('if the article is slow to come back');
		expect(said).toContain('leave out the closing survey');
		expect(said).not.toContain('Protection Is Off');
		expect(at({ protections: { ...HELD.protections, measured_limit: { ...HELD.protections.measured_limit, on: false } } })).toMatch(/A Protection Is Off .*measured/i);
		expect(render(FinderBefore, { props: { finder: finder(PLAYING) } }).body).not.toContain('mf-before');
	});

	it('show a hold with what changed and only the words it lists', () => {
		const html = render(FinderHoldCard, { props: { finder: finder(HELD) } }).body;
		expect(words(html)).toContain(HELD.hold!.message);
		expect(words(html)).toContain('goes on with the climb');
		for (const r of HELD.hold!.reasons) expect(words(html)).toContain(r);
		expect(html).toContain('mf-release-continue');
		expect(html).toContain('mf-release-end_climb');
		const one = render(FinderHoldCard, { props: { finder: finder({ ...HELD, hold: { ...HELD.hold!, actions: ['end_climb'] } }) } }).body;
		expect(one).not.toContain('mf-release-continue');
		expect(render(FinderHoldCard, { props: { finder: finder(DONE) } }).body).not.toContain('mf-hold');
	});

	it('hold a closing survey over a limit with only Continue, and say what Stop leaves unknown', () => {
		const hold = { ...HELD.hold!, what: 'survey_over_limit' as const, part: 'closing_survey' as const, actions: ['continue' as const] };
		const html = render(FinderHoldCard, { props: { finder: finder({ ...HELD, part: 'closing_survey', hold }) } }).body;
		expect(words(html)).toContain('Held: The Closing Survey Went Over a Limit');
		expect(words(html)).toContain('nothing says whether the article changed');
		expect(html).not.toContain('mf-release-end_climb');
	});

	it('hold for a control gauge that fell, name it and suspect it and not the article', () => {
		const held = golden('event_model_finder_gauge_held').data as FinderRun;
		const html = render(FinderHoldCard, { props: { finder: finder(held) } }).body;
		expect(words(html)).toContain('Held: A Control Gauge Reads Far Too Low');
		expect(words(html)).toContain('Control gauge 1 read 20 dB under');
		expect(words(html)).toMatch(/Suspect the gauge, its cable or its mounting, not the article.*firmly attached/);
		expect(words(render(FinderHoldCard, { props: { finder: finder(HELD) } }).body)).not.toContain('Suspect the gauge');
		const ended = golden('event_model_finder_gauge_ended').data as FinderRun;
		const end = words(render(FinderEndCard, { props: { finder: finder(ended), opener: OPENER, modelOpener: OPENER } }).body);
		expect(end).toMatch(/Climb Ended: A Control Gauge Read Far Too Low.*Control gauge 1 read 20 dB under/);
		expect(end).toContain('held because a control gauge read far under its prediction');
		expect(end).not.toContain('A Hold Stays Open');
	});

	it('name the hold an end leaves open, and say when the register could not take it', () => {
		const open = golden('event_model_finder_hold_open').data as FinderRun;
		const card = (now: FinderRun) => render(FinderEndCard, { props: { finder: finder(now), opener: OPENER, modelOpener: OPENER } }).body;
		expect(card(open)).toMatch(/data-testid="mf-end-hold" data-what="burst_over_limit" data-recorded="false"/);
		expect(words(card(open))).toMatch(/A Hold Stays Open and Could Not Be Recorded.*a burst was cut on a response limit.*Leave the control service running/);
		const kept = words(card({ ...open, end: { ...open.end!, hold: { what: 'burst_over_limit', part: 'climb', recorded: true } } }));
		expect(kept).toMatch(/A Hold Stays Open The run held.*holds until a person acknowledges it/);
		expect(kept).not.toContain('Could Not Be Recorded');
	});

	it('hold before anything is driven for a hold an earlier run left', () => {
		const early = golden('event_model_finder_earlier_hold').data as FinderRun;
		const html = render(FinderHoldCard, { props: { finder: finder(early) } }).body;
		expect(words(html)).toContain('Held: An Earlier Hold Was Not Acknowledged');
		expect(words(html)).toContain(early.hold!.reasons[0].replace(/'/g, "'"));
		expect(words(html)).toContain('leaves that hold open');
		expect(html).not.toContain('mf-release-end_climb');
	});

	it('say a protection is off, in words, with who turned it off and why', () => {
		const changed = { by: 'A. Operator', reason: 'Known safe up to here.', at_unix: 1_700_000_000 };
		const now = { ...HELD, state: 'configured' as const, protections: { ...HELD.protections, widened_dips: { ...HELD.protections.widened_dips, on: false, changed } } };
		const html = render(FinderProtections, { props: { finder: finder(now), edit: true } }).body;
		expect(html).toMatch(/data-testid="mf-protection-widened_dips" data-on="false"/);
		expect(words(html)).toMatch(/Off Widened Dips Turn On/);
		expect(words(html)).toContain('Turned off by A. Operator');
		expect(words(html)).toContain('Known safe up to here.');
		// on the run screen it is shown and not offered
		expect(words(render(FinderProtections, { props: { finder: finder(now) } }).body)).not.toContain('Turn On');
	});

	it('end with the stored model, its whole hash and the way to its page, or why there is none', () => {
		const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
		const html = render(FinderEndCard, { props: { finder: finder(DONE), opener, modelOpener: opener } }).body;
		expect(words(html)).toContain(DONE.model!.content_hash);
		expect(html).toContain('mf-open-model');
		expect(words(html)).toContain(DONE.closing!.label);
		const none = render(FinderEndCard, { props: { finder: finder({ ...DONE, model: null, model_problem: 'An aborted run stores no model.' }), opener, modelOpener: opener } }).body;
		expect(none).not.toContain('mf-open-model');
		expect(words(none)).toContain('An aborted run stores no model.');
	});

	it('show the burst playing with its stage, its running response, how near its limit it is and its prediction', () => {
		const live = golden('response_model_finder_live').result;
		const name = (c: number) => `Channel ${c}`;
		const html = render(FinderPlaying, { props: { finder: finder(PLAYING, { live }), name } }).body;
		expect(html).toMatch(/data-testid="mf-now"[^>]* data-what="burst" data-frames="5"/);
		expect(html).toContain('mf-live-plot');
		expect(words(html)).toContain('Burst 2. Playing -4.5 dB, half step: stage 3 of 4, frame 5 of 8.');
		expect(words(html)).toContain('Nearest to a limit now: Channel 1, 7.5 dB under at 143 Hz.');
		expect(words(html)).toContain('Nearest to a cut while it played: Channel 1,');
		expect(words(html)).toContain('21.9%');
		const next = render(FinderPlaying, { props: { finder: finder(NEXT), name } }).body;
		const rating = PLAYING.playing!.predicted.ratings[0];
		expect(rating.unit).toBe('in/s');
		expect(words(html)).toContain(`${rating.label}: ${rating.predicted} of ${rating.rating} in/s (`);
		expect(words(next)).toContain('About to play -4.5 dB, half step.');
		expect(next).toContain('mf-predicted');
		// a run that plays nothing has no such panel, and a spectrum of another run is not drawn
		expect(render(FinderPlaying, { props: { finder: finder(HELD, { live }), name } }).body).not.toContain('mf-now');
		expect(render(FinderPlaying, { props: { finder: finder(PLAYING, { live: { ...live, run_id: 'other' } }), name } }).body).not.toContain('mf-live-plot');
	});

	it('hold a step that could not be judged and a burst far over with only what the service allows', () => {
		const hold = (what: 'not_judged' | 'far_over', reasons: string[]) => render(FinderHoldCard, { props: { finder: finder({ ...HELD, hold: { ...HELD.hold!, what, reasons } }) } }).body;
		const unsure = words(hold('not_judged', ['the averages at gauge 1 scatter by 2.1 dB']));
		expect(unsure).toContain('Held: The Last Step Could Not Be Judged');
		expect(unsure).toContain('the averages at gauge 1 scatter by 2.1 dB');
		expect(unsure).toContain('goes on to the next level without a verdict');
		expect(words(hold('far_over', []))).toContain('No higher level is played');
	});

	it('show what each level is expected to take, each notch by a hatch, a word and a place', () => {
		const name = (c: number) => `Channel ${c}`;
		const html = render(FinderAhead, { props: { finder: finder(NEXT), name } }).body;
		expect(html).toMatch(/data-testid="mf-ahead" data-levels="3"/);
		expect(words(html)).toContain('37.5%');
		expect(words(html)).toContain('No shaker record');
		// two causes: two patterns, each with its word in the key and in the list
		const fills = new Set([...html.matchAll(/data-by="(\w+)"[^]*?fill="(url\([^)]+\))"/g)].map((m) => `${m[1]} ${m[2]}`));
		expect(fills.size).toBe(2);
		expect(words(html)).toContain('Response Limit, Channel 3');
		expect(words(html)).toMatch(/Widened Dip/);
		const row = NEXT.plan.rows[4];
		const rated = { ...NEXT, state: 'finished' as const, plan: { ...NEXT.plan, rows: NEXT.plan.rows.map((r) => (r === row ? { ...r, predicted: { ...r.predicted!, ratings: [{ channel: 4, label: 'Force', unit: 'lbf', predicted: 120, rating: 100, percent: 120 }], refused: ['The force is over its rating.'] } } : r)) } };
		const over = render(FinderAhead, { props: { finder: finder(rated), name } }).body;
		expect(words(over)).toContain('Channel 4, Force');
		expect(over).toMatch(/<i class="[^"]*\bover" style="width: 100%/);
		expect(words(over)).toContain('Would not be played. The force is over its rating.');
		expect(words(over)).not.toContain('To come');
		expect(render(FinderAhead, { props: { finder: finder(DONE), name } }).body).not.toContain('mf-ahead');
	});

	it('draw every pair, each named and opened by choosing it', () => {
		const matrix = golden('response_model_finder_frf_matrix').result;
		const name = (c: number) => `Channel ${c}`;
		const html = render(FinderMatrixPanel, { props: { finder: finder(HELD, { matrix: { ...matrix, run_id: HELD.run_id }, frf: null }), name, onpick: () => {} } }).body;
		expect(html.match(/data-testid="mf-pair"/g)).toHaveLength(4);
		expect(html).toContain('Channel 2 from Channel 5, open full size');
		expect(words(html)).toContain('Each point is the largest of 4 lines.');
		expect(render(FinderMatrixPanel, { props: { finder: finder(HELD, { matrix: { ...matrix, run_id: 'other' }, frf: null }), name, onpick: () => {} } }).body).not.toContain('mf-pair"');
	});

	it('say an article still on its way back by a shape and words of its own, with how long it had', () => {
		const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
		const card = (verdict: 'coming_back' | 'different', label: string, size: 'drifted' | 'changed' = 'drifted') => render(FinderEndCard, { props: { finder: finder({ ...DONE, closing: { ...DONE.closing!, verdict, size, label, surveys: 12, after_s: 250 } }), opener, modelOpener: opener } }).body;
		const back = card('coming_back', 'Not Back Within the Time Allowed');
		expect(back).toContain('data-mark="returning"');
		expect(words(back)).toContain('Not Back Within the Time Allowed');
		expect(back).toContain('data-surveys="12"');
		expect(card('different', 'Different at the End of the Run', 'changed')).toContain('data-mark="fail"');
	});

	it('keep the reading a run ended with beside every survey taken again, and offer another in what it costs', () => {
		const BACK = golden('event_model_finder_came_back').data as FinderRun;
		const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
		const at = (now: FinderRun, over = {}) => render(FinderEndCard, { props: { finder: finder(now, over), opener, modelOpener: opener } }).body;
		const back = at(BACK);
		const order = [BACK.closing!.original!.label, 'Still Different After 2 min', 'Came Back After 25 min'].map((w) => words(back).indexOf(w));
		expect(order.every((v, i) => v > 0 && (i === 0 || v > order[i - 1]))).toBe(true);
		expect(words(back)).toContain('did not see it coming back');
		expect(back).not.toContain('mf-survey-again');
		// before one is taken: what it plays, what it adds and that the drives come on
		const closing = { ...BACK.closing!.original!, set_aside: [], current_below: 5, changed_above: 10, surveys: 2, after_s: 22, original: null, again: [], may_survey_again: true } as FinderRun['closing'];
		const open = { ...BACK, closing };
		expect(at(open)).toContain('mf-survey-again');
		expect(words(at(open))).toMatch(/Plays one more survey at [\d.]+% of the highest test .* The drives come on as soon as you press it\./);
		// the card stays while the survey plays, and offers no second one
		const live = at({ ...open, state: 'running', part: 'survey_again' });
		expect(words(live)).toContain('Surveying again. The drives are on.');
		expect(words(live)).toContain('Different at the End of the Run');
		expect(live).not.toContain('mf-survey-again');
		// a gauge set aside is named with how far it fell
		const aside = words(at({ ...open, closing: { ...closing!, set_aside: [{ channel: 3, under_db: 22.2, others_db: 0.4, silent: false }] } }));
		expect(aside).toMatch(/A Gauge Was Set Aside .*22\.2 dB under what the opening survey predicts/);
	});

	it('promise nothing more of a run that is over, and give the time driven as one number', () => {
		const opener = { opening: false, error: null, open: () => {} } as never;
		const page = (now: FinderRun) => render(FinderRunPanel, { props: { finder: finder(now, { actions: finderActions(ctx({ run: now, setup: 'applied' })), primary: null, run: { state: now.state }, chip: { state: now.state, label: now.state, detail: '' }, burst: null, log: [{ seq: 1, at_unix: 1, frame: 0, kind: 'note', text: 'The resonance at 92.0 Hz is 1.4 lines wide at half power.' }], logs: [] }), abortKeys: 'Esc', opener, modelOpener: opener } }).body;
		const failed = words(page({ ...FAILED, surveys: [], bursts: [], closing: null }));
		expect(failed).toContain('Not measured');
		// what the run noted, such as a resonance too narrow for its lines, is on the screen and not only in the log
		expect(failed).toContain('Notes from the Run The resonance at 92.0 Hz is 1.4 lines wide');
		expect(failed).toContain('The run ended before a burst was measured.');
		expect(failed).not.toMatch(/Not yet|once the first survey ends|has ended yet|once a burst ends/);
		const live = page({ ...PLAYING, clock: { ...PLAYING.clock, driven_s: 27.8 }, exposure: { ...PLAYING.exposure, driven_s: 22.8 } });
		expect(words(live)).toContain('To come');
		expect(words(live)).not.toContain('22.8 s');
		expect(words(live)).toContain('A difference of fewer percentage points than the Smallest Change Told is not told at this frame');
	});

	const card = (now: FinderRun) => { const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never; return words(render(FinderEndCard, { props: { finder: finder(now), opener, modelOpener: opener } }).body); };
	const clean: FinderRun = { ...DONE, released: [], progress: { ...DONE.progress, levels_done: DONE.progress.levels_planned }, end: { ...DONE.end!, outcome: 'completed', reason: null, message: 'Every level was measured.' }, closing: { ...DONE.closing!, verdict: 'current', label: 'Unchanged by This Run', message: 'The closing survey matches the opening one.' } };

	it('never end a run let past an abrupt step as a plain Completed: each release, by whom, why and what it means', () => {
		const release = { hold: 'abrupt' as const, asked_db: -6, action: 'continue' as const, reason: 'Go on', by: 'A. Operator', seat: 'Shell', at_unix: 1 };
		const one = card({ ...clean, released: [release] });
		expect(one).toContain('Completed, After 1 Hold Was Released');
		expect(one).toContain('At -6 dB the run held because the step was abrupt. A. Operator let it go on: Go on.');
		expect(one).toContain('Do not rely on the model near or above the level where it jumped');
		expect(one).toContain('find out what changed, before you use the model');
		expect(card({ ...clean, released: [release, release, release] })).toContain('After 3 Holds Were Released');
		expect(card(clean)).not.toContain('Released');
	});

	it('give the highest level reached, and what was asked beside it only when they differ', () => {
		expect(card({ ...clean, model: { ...DONE.model!, highest_db: -2.5, reached_db: -11.1 } })).toContain('The highest reached -11.1 dB against the highest test (asked -2.5 dB)');
		expect(card({ ...clean, model: { ...DONE.model!, highest_db: -2.5, reached_db: -2.52 } })).not.toContain('(asked');
	});

	it('name a limit that was passed, by the whole burst or its running average, on the end card', () => {
		const b = DONE.bursts[1];
		const over = card({ ...clean, bursts: [{ ...b, headroom: [{ channel: 3, headroom_db: 0.4, hz: 150 }], highest: { ...b.highest!, channel: 3, over_db: 1, hz: 114 } }] });
		expect(over).toMatch(/A Limit Was Passed .*1\.0 dB over its limit at 114 Hz, in burst 2\./);
		expect(over).toContain('A smaller passing is named here');
		expect(card(clean)).not.toContain('Limit Was Passed');
		const cut = card({ ...clean, bursts: [{ ...b, outcome: { ...b.outcome, what: 'cut' }, headroom: [{ channel: 3, headroom_db: -0.9, hz: 150 }], highest: null }] });
		expect(cut).toContain('in burst 2, which was cut.');
		expect(cut).not.toContain('A smaller passing');
	});

	it('offer no model that went with its folder', () => {
		const at = (status: string) => { const opener = { at: () => status, open: () => {}, refusal: null, busy: false } as never; return render(FinderEndCard, { props: { finder: finder(clean), opener, modelOpener: opener, gone: true } }).body; };
		expect(at('idle')).toContain('no project here has it');
		expect(at('idle')).not.toContain('mf-open-model');
		expect(at('done')).toContain('mf-open-model');
	});

	it('never end a run that stopped short of its plan as a plain Completed', () => {
		const short = card({ ...clean, progress: { ...clean.progress, levels_done: 1, levels_planned: 3 } });
		expect(short).toContain('Completed, 1 of 3 Levels Reached');
		expect(short).toContain('Read under Steps what kept the climb down');
		expect(card({ ...clean, progress: { ...clean.progress, levels_done: 3, levels_planned: 3 } })).not.toContain('Levels Reached');
	});

	it('say why the run held when the opening pair agree over all gauges, and that a refused level was not played', () => {
		const r = { reading: 3.24, noise: 5.57, current_below: 5, changed_above: 10 };
		expect(repeatWords(r, true)).toContain('One gauge alone differs');
		expect(repeatWords(r, false)).not.toContain('One gauge');
		expect(repeatWords({ ...r, reading: 14.4, noise: 4 }, true)).not.toContain('One gauge');
		const b = [{ asked_db: -6, headroom: [{}] }, { asked_db: 0, headroom: [{}] }, { asked_db: 3, headroom: [] }] as never;
		expect(lostWords([{ mode: 1, level_db: 0 }, { mode: 2, level_db: -6 }], b)).toMatch(/^Resonance 2 was not found at 0 dB/);
		expect(lostWords([{ mode: 1, level_db: 0 }], b)).toBeNull();
		// under a fallen gauge the article is not said to have moved
		expect(lostWords([{ mode: 1, level_db: -6 }], b, 'limit_gauge')).toMatch(/^Resonance 1 was not found at 0 dB.*\. A limit gauge read far too low there, which can hide them\.$/);
		expect(verdictMark({ verdict: null, outcome: { what: 'refused' } as never }).word).toBe('Not Played');
	});

	it('say how far the resonances moved with level, and whether they came back', () => {
		expect(card(clean)).toContain('Resonance 1 fell 6.25% with level, from 143 Hz in the survey to 134 Hz at -3 dB. The smallest change this measurement can tell there is 0.5%. The closing survey found it back where it was.');
		expect(card(DONE)).not.toContain('back where it was');
		// a change inside what the measurement can tell is not stated
		const still = clean.resonances.map((r) => ({ ...r, told_percent: 8 }));
		expect(card({ ...clean, resonances: still })).toContain('No change with level that this measurement can tell. It can tell one of 8% or more.');
		expect(card({ ...clean, resonances: still })).not.toContain('fell');
	});

	it('end a run whose survey could not be used by name, with what to do and whose article it was', () => {
		const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
		const html = render(FinderEndCard, { props: { finder: finder(FAILED), opener, modelOpener: opener } }).body;
		expect(html).toContain('data-reason="poor_coherence"');
		expect(words(html)).toContain('Failed: The Gauges Did Not Follow the Drives');
		expect(words(html)).toMatch(/What to do next\. Check that every drive/);
		expect(words(html)).toContain('Bracket, part B-1, revision B');
		expect(words(html)).toContain('Serial 0007');
	});
});

describe('what a person reads by a name', () => {
	const input = (html: string, id: string) => html.match(new RegExp(`<input[^>]*id="${id}"[^>]*>`))?.[0] ?? '';

	it('is the article field the message is about, outlined, and no other', () => {
		const setup = defaultFinderSetup();
		const form = (fieldErrors: Record<string, string[]>) => render(FinderArticle, { props: { finder: { setup, fieldErrors, fieldWarnings: {}, channels: { drives: [] }, locked: false } as never } }).body;
		const blank = form({ 'identity.design.name': ['Name the design.'] });
		expect(input(blank, 'mf-id-design')).toMatch(/aria-invalid="true"/);
		expect(input(blank, 'mf-id-design')).toContain('aria-describedby="mf-identity-said"');
		// the serial number, blank too, is not what the message asks for
		expect(input(blank, 'mf-id-serial')).not.toMatch(/aria-invalid|class="[^"]*\bask\b/);
		// with nothing wrong, it is what a person is asked to look at
		expect(input(form({}), 'mf-id-serial')).toMatch(/class="[^"]*\bask\b/);
		// a field in the part that starts closed opens it
		const inside = form({ 'identity.fixture.name': ['Name the fixture.'] });
		expect(input(inside, 'mf-id-fixture')).toMatch(/aria-invalid="true"/);
		expect(inside).toMatch(/<details[^>]* open/);
		expect(blank).not.toMatch(/<details[^>]* open/);
	});

	it('is one level, with what was asked and what was measured beside its number', () => {
		const [b] = DONE.bursts;
		const said = (over: object) => words(render(FinderRunPanel, { props: { finder: finder({ ...DONE, bursts: [{ ...b, ...over }] } as FinderRun, { actions: finderActions(ctx({ run: DONE, setup: 'applied' })), primary: null, run: { state: 'finished' }, chip: { state: 'finished', label: 'Finished', detail: '' }, burst: null, log: [], logs: [] }), abortKeys: '', opener: OPENER, modelOpener: OPENER } as never }).body);
		expect(said({ level: 2, asked_db: -6, response_db: -8.5, measured_db: -10.63 })).toContain('Level 2 of the model. Asked -6 dB from the ceiling, -8.5 dB from the highest test. Measured -10.6 dB from the highest test.');
		// one that left no level has no number to be called by, and nothing measured
		const none = said({ level: null, measured_db: null });
		expect(none).toContain('from the highest test.');
		expect(none).not.toMatch(/Level null|Measured -/);
	});

	it('is each gauge of the plan, one row to a gauge, with twelve of them', () => {
		const channels = Array.from({ length: 12 }, (_, i) => i + 1);
		const plan = { ...HELD.plan, gauges: channels.map((c) => ({ ...HELD.plan.gauges[0], channel: c, label: `Panel ${c}` })), rows: HELD.plan.rows.map((r) => ({ ...r, control_rms: channels.map((channel) => ({ channel, rms: channel / 10 })) })) };
		const html = render(FinderLevels, { props: { finder: finder(null, { plan, setup: defaultFinderSetup(), fieldErrors: {}, fieldWarnings: {}, locked: false }) } }).body;
		const table = html.slice(html.indexOf('data-testid="mf-plan-gauges"')).split('</table>')[0];
		expect(words(table).trim()).toMatch(/Gauge Surveys -6 dB -3 dB 0 dB \(ceiling\) 1, Panel 1 \(g\) 0\.1 0\.1 0\.1 0\.1 2, Panel 2 .* 12, Panel 12 \(g\) 1\.2 1\.2 1\.2 1\.2$/);
	});

	it('is the person at the station, in every place that asks for one, and stays theirs to change', () => {
		const typed = golden('event_model_finder_typed_ceiling').data as FinderRun;
		const names = () => [
			input(render(FinderHoldCard, { props: { finder: finder(HELD) } }).body, 'mf-hold-name'),
			input(render(FinderTypedCeiling, { props: { finder: finder(typed) } }).body, 'mf-typed-name'),
			input(render(FinderEndCard, { props: { finder: finder(DONE), opener: OPENER, modelOpener: OPENER } }).body, 'mf-again-name')
		];
		const person = getApp().person;
		const was = person.name;
		try {
			for (const nobody of [null, '']) {
				person.name = nobody;
				for (const field of names()) expect(field).toMatch(/value=""|^(?!.*value=)/);
			}
			person.name = 'A. Person';
			for (const field of names()) {
				expect(field).toContain('value="A. Person"');
				expect(field).not.toContain('readonly');
			}
		} finally {
			person.name = was;
		}
	});
});
