// @vitest-environment node
/**
 * The stored-model cards as a person sees them, rendered on the server build: the holds nobody has
 * answered beside Start, the banner a changed article puts across the run, the cost of a burst before
 * the mode is chosen, a refusal first and in one sentence, and what answering a hold sets in motion.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import type { MimoModelCheck, MimoModelPreview, MimoStatus } from '$lib/protocol/mimo';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { AcquireState } from '../store.svelte';
import { TwrStore } from '../twr/twrStore.svelte';
import TwrIdentification from '../twr/TwrIdentification.svelte';
import { twrLevelStatus } from '../twr/twrWords';
import { modelRunNow, readyNote } from '../words';
import MimoSetupHold from '../mimo/MimoSetupHold.svelte';
import MimoLevelCard from '../mimo/views/MimoLevelCard.svelte';
import { MimoState } from '../mimo/mimoStore.svelte';
import StateChip from '../StateChip.svelte';
import LevelCard from '../display/LevelCard.svelte';
import ModelBanner from './ModelBanner.svelte';
import ModelCheck from './ModelCheck.svelte';
import ModelRun from './ModelRun.svelte';
import ModelSource from './ModelSource.svelte';
import { ABRUPT_WORDS, CLOSING_SAID, answerOf, bandsWords, bannerWords, gaugeReadingWords, toJudge, noMoreBursts, deciding, differsWords, ledgerWords, openHoldWords, verdictWords, defaultModelDraft, hz, loadWhy, movedTo, nextWords, notCheckedWords, openHolds, oneGaugeWords, onlyInRegister, plainWords, reasonWhy, refusedWords, setupWords, signed, type ModelStatus } from './model';

const golden = (file: string) => JSON.parse(readFileSync(resolve(process.cwd(), `../schema/golden/${file}.json`), 'utf-8'));
const MODEL = golden('event_random_model').data.model as ModelStatus;
const PREVIEW = golden('response_mimo_random_model_preview').result.preview as MimoModelPreview;
const copy = (more: Partial<ModelStatus> = {}): ModelStatus => ({ ...structuredClone(MODEL), ...more });
const HOLD = { ...structuredClone(MODEL.history.last!), verdict: 'changed' } as unknown as NonNullable<ModelStatus['history']['open_hold']>;

/** Random's screen with the run in a state; nothing goes to a service. */
function screen(run: object) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
	const acq = new AcquireState(client, { session: null, local: null });
	acq.run = { run_id: 'r1', state: 'configured', phase: 'idle', title: 'T', levels_db: [-12, -6, 0], model: undefined, open_holds: [], ...run } as never;
	return acq;
}
const text = (html: string) => html.replace(/<!--.*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

describe('a hold nobody has answered', () => {
	it('is said before Start to a run that identifies by itself, every one, and not once the model is in use', () => {
		const two = [{ ...HOLD, seq: 1 }, { ...HOLD, seq: 2 }];
		const acq = screen({ open_holds: two });
		const said = render(ModelRun, { props: { model: acq.model } }).body;
		expect(said).toContain('data-count="2"');
		expect(text(said)).toMatch(/2 Open Holds.*This run is not held.*Look at the article before you start/);
		// With a model chosen and not loaded yet, the run it becomes is the one that is held.
		const chosen = screen({ open_holds: two });
		const beside = (mode: 'step' | 'compare') => {
			chosen.model.draft = { ...chosen.model.draft, source: 'model', mode };
			return text(render(ModelRun, { props: { model: chosen.model } }).body);
		};
		expect(beside('step')).toMatch(/2 Open Holds.*the next run from a stored model on this setup stops for a person/);
		expect(beside('step')).not.toContain('This run is not held');
		expect(beside('compare')).toContain('This run is not held. The next run that starts from a stored model will be');
		const ending = screen({ open_holds: two, state: 'running', phase: 'full_level' });
		expect(text(render(ModelRun, { props: { model: ending.model } }).body)).not.toMatch(/before you start/);
		expect(screen({ open_holds: two, model: copy({ mode: 'step' }) }).model.besideStart).toEqual([]);
	});

	it('is listed on MIMO Random too, every one, before Start and while the run waits for a reason', () => {
		const mimo = new MimoState(screen({}), { local: null, checkDelayMs: 0 });
		const st = golden('event_mimo_random_setup_hold').data as MimoStatus;
		const [first] = st.setup_hold!.open_holds;
		const open_holds = [first, { ...first, seq: null, run_uid: 'u-2', folder: '/m/other' }];
		mimo.status = { ...st, state: 'configured', phase: 'idle', setup_hold: { ...st.setup_hold!, open_holds, waiting: false } };
		expect(mimo.model.besideStart).toHaveLength(2);
		const before = render(MimoSetupHold, { props: { mimo } }).body;
		expect(before).toMatch(/data-testid="setup-hold-list" data-count="2"/);
		expect(text(before)).toMatch(/2 Open Holds.*Model in \/m\/other, not in its ledger/);
		expect(text(before)).not.toMatch(/\d{8}-\d{6}-[0-9a-f]{8}/);
		expect(before).not.toMatch(/data-testid="setup-hold-acknowledge"/);
		mimo.status = { ...st, setup_hold: { ...st.setup_hold!, open_holds } };
		// The run waits on it, on its own page: it is not said a second time beside the run.
		expect(mimo.model.besideStart).toEqual([]);
		expect(render(MimoSetupHold, { props: { mimo } }).body).toMatch(/data-testid="setup-hold-acknowledge"/);
	});

	it('is read oldest first from the ledger, or as the one entry of an older service', () => {
		const h = { ...MODEL.history, open_hold: { ...HOLD, seq: 9 } };
		expect(openHolds({ history: { ...h, open_holds: [{ ...HOLD, seq: 1 }, { ...HOLD, seq: 9 }] } as never }).map((x) => x.seq)).toEqual([1, 9]);
		expect(openHolds({ history: { ...h, open_holds: undefined } as never }).map((x) => x.seq)).toEqual([9]);
	});
});

describe('Compare on a changed article', () => {
	const read = (verdict: string, more: object = {}) => copy({ mode: 'compare', mode_in_force: 'compare', held: false, checks: [{ ...structuredClone(MODEL.checks[0]), kind: 'before_test', verdict, would_read: null, against_refresh: undefined, ...more }] as never });

	it('puts a banner across the run, live and ended, and none when the reading is quiet', () => {
		const acq = screen({ state: 'running', phase: 'full_level', model: read('changed') });
		expect(text(render(ModelBanner, { props: { model: acq.model } }).body)).toMatch(/Changed Since the Model.*goes on with its own identification/);
		expect(bannerWords(read('changed'), 'finished')?.text).toMatch(/The run used its own identification/);
		expect(bannerWords(read('changed', { decided: { by: 'value', value: 0.214, center_hz: 500, channel: 1 } }), 'running')?.text).toMatch(/ by 21\.4% at 500 Hz on channel 1\./);

		expect(bannerWords(read('current'), 'running')).toBeNull();
		expect(bannerWords(copy({ held: true }), 'running')).toBeNull();
	});

	it('goes by the reading that decides: one against a refresh, not the one against the measurement', () => {
		const c = structuredClone(MODEL.checks[0]);
		const quiet = { ...c, against_refresh: { seq: 3, content_hash: 'x', verdict: 'current', would_read: null, alarms: c.alarms, decides: true, reading: c.reading, decided: { by: 'value', value: 0.01, center_hz: 200, channel: null } } };
		expect(bannerWords(read('changed', { against_refresh: quiet.against_refresh }), 'running')).toBeNull();
		expect(deciding(quiet as never)).toMatchObject({ value: 0.01, of: 'the refresh' });
	});

	/** A reading whose worst band and worst gauge are on different sides of a gate. */
	const split = (verdict: 'changed' | 'drifted' | 'current', whole: number, gauge: number, by = 'value') => {
		const decided = { by, value: gauge, center_hz: 400, channel: 2 };
		const c = structuredClone(MODEL.checks[0]);
		const reading = { ...c.reading!, worst_third_octave: { center_hz: 500, value: whole }, worst_gauge: { channel: 2, center_hz: 400, value: gauge } };
		return { ...c, kind: 'before_test', verdict, would_read: null, against_refresh: undefined, reading, decided } as MimoModelCheck;
	};

	it('shows the number a verdict was decided on wherever one number stands beside it', () => {
		for (const [c, shown, not] of [[split('changed', 0.0592, 0.104), '10.4%', '5.9%'], [split('drifted', 0.0321, 0.0598), '6.0%', '3.2%']] as const) {
			const m = copy({ checks: [c], mode: 'step', mode_in_force: 'step', waiting: 'acknowledge' });
			const entry = { ...HOLD, verdict: c.verdict, decided: c.decided, worst_third_octave: c.reading!.worst_third_octave };
			const said = [
				differsWords(c)!,
				ledgerWords(entry as never),
				openHoldWords(entry),
				text(render(ModelRun, { props: { model: screen({ state: 'review', phase: 'model_check', model: m }).model } }).body),
				verdictWords({ ...c, against_refresh: { seq: 3, content_hash: 'x', verdict: c.verdict, would_read: null, alarms: c.alarms, reading: c.reading, decided: c.decided } })!,
				...(c.verdict === 'changed' ? [bannerWords(copy({ mode: 'compare', mode_in_force: 'compare', held: false, checks: [c] }), 'running')!.text] : [])
			];
			for (const s of said) {
				expect(s).toContain(shown);
				expect(s).toMatch(/channel 2/);
				expect(s).not.toContain(not);
			}
			// The words of the reason dialog: the number, then the gates it is on the right side of.
			expect(said[0]).toMatch(/channel 2.* 400 Hz\. Under 5\.0% reads Current, over 10\.0% reads Changed\.$/);
		}
	});

	it('says what decided when the number alone would read otherwise', () => {
		expect(differsWords(split('changed', 0.02, 0.03, 'resonance'))).toMatch(/by 3\.0%.* and a resonance came or went, which reads Changed at any difference\./);
		expect(differsWords(split('drifted', 0.02, 0.03, 'gauge_not_judged'))).toMatch(/by 3\.0%.* and a gauge could not be judged, so it does not read Current\./);
		const run = copy({ checks: [split('changed', 0.02, 0.03, 'resonance')], mode: 'step', mode_in_force: 'step' });
		expect(text(render(ModelRun, { props: { model: screen({ state: 'running', model: run }).model } }).body)).toMatch(/Changed.*A resonance came or went, 3\.0%/);
	});

	it('names the resonance that moved, and by how much, where that kept the verdict from Current', () => {
		const c = split('drifted', 0.02, 0.03, 'resonance_moved');
		c.decided!.resonance = { mode: 4, f_before_hz: 412.5, f_after_hz: 404.25, shift_percent: -2 };
		expect(differsWords(c)).toMatch(/by 3\.0%.* and resonance 4 moved -2\.00%, from 412\.5 to 404\.3 Hz, so it does not read Current\./);
		const run = copy({ checks: [c], mode: 'step', mode_in_force: 'step' });
		expect(text(render(ModelRun, { props: { model: screen({ state: 'running', model: run }).model } }).body)).toMatch(/Drifted.*3\.0%.*resonance 4 moved -2\.00%/);
	});

	it('names the bands that could not be judged beside every verdict, and what gives one', () => {
		const at = (center_hz: number, more: object = {}) => ({ center_hz, value: 0.4, noise: 0.5, whole: true, ...more });
		expect(bandsWords([])).toBe('');
		expect(bandsWords([at(25, { modes: [1] })])).toBe('the 25 Hz band could not be judged: noise alone could make it, and resonance 1 is in it');
		expect(bandsWords([at(25), at(31.5, { whole: false, gauges: [4, 2] })])).toBe('the 25 Hz band, and the 31.5 Hz band of channels 2 and 4 could not be judged: noise alone could make them');
		expect(bandsWords([20, 25, 31.5, 40].map((hz) => at(hz)))).toBe('4 bands from 20 to 40 Hz could not be judged: noise alone could make them');

		const c = split('current', 0.02, 0.03);
		c.decided!.bands_not_judged = c.reading!.bands_not_judged = [at(25)];
		expect(differsWords(c)).toMatch(/by 3\.0%.*; the 25 Hz band could not be judged: noise alone could make it\./);
		const panel = (check: MimoModelCheck) => text(render(ModelRun, { props: { model: screen({ state: 'running', model: copy({ checks: [check], mode: 'step', mode_in_force: 'step' }) }).model } }).body);
		expect(panel(c)).toMatch(/Current.*3\.0% on channel 2, the 25 Hz band not judged/);
		const held = { ...c, verdict: 'not_judged_burst' as const };
		expect(toJudge(held, 'step')).toMatch(/More level gives a verdict there.*Compare/);
		expect(toJudge(held, 'compare')).toMatch(/More averages or more level/);
		expect(toJudge(c, 'step')).toBeNull();

		const g = { channel: 2, label: 'a', worst: null, judged: 0.9, changed: false } as never;
		expect(gaugeReadingWords(g, c.gates, { bands_not_judged: [at(25, { gauges: [2] })] }).word).toBe('Under the lower gate in the bands judged');
		expect(gaugeReadingWords(g, c.gates, { gauges_not_judged: [2] })).toEqual({ mark: 'unknown', word: 'Not judged: noise alone could make most of its bands' });
	});

	it('names no check burst in Compare, which plays none', () => {
		const said = (mode: 'compare' | 'step') => text(render(ModelRun, { props: { model: screen({ state: 'running', model: copy({ checks: [{ ...split('drifted', 0.02, 0.03), verdict: 'not_judged_burst' }], mode, mode_in_force: mode }) }).model } }).body);
		expect(said('compare')).toMatch(/Not Judged(?! \(Burst\))/);
		expect(said('step')).toContain('Not Judged (Burst)');
	});

	it('is not called held while its check still plays', () => {
		const run = copy({ checks: [], mode: 'step', mode_in_force: 'step', held: true, hold: null, waiting: null, playing: golden('event_mixed_model').data.model.playing });
		const out = text(render(ModelRun, { props: { model: screen({ state: 'running', phase: 'check_burst', model: run }).model } }).body);
		expect(out).toMatch(/Checking the Stored Model/);
		expect(out).not.toMatch(/Stored Model Held/);
	});

	it('offers a start without a burst only where the module can use the last check', () => {
		const acq = screen({ model: copy({ mode: 'step', history: { ...MODEL.history, open_hold: null, open_holds: [] } }) });
		const shown = (takesRecent: boolean) => {
			const model = acq.model;
			model.draft.source = 'model';
			model.previewed = { key: '', preview: { ...PREVIEW, time: MODEL.time! } };
			(model as unknown as { host: object }).host = Object.create(model.host, { takesRecent: { value: takesRecent } });
			return text(render(ModelSource, { props: { model } }).body);
		};
		expect(shown(true)).toMatch(/It Plays First Drive Time With a Check Already Made/);
		const out = shown(false);
		expect(out).toMatch(/It Plays First Drive Time/);
		// each row says what it plays: the identification's plays no check burst
		expect(out).toMatch(/Identifies for itself, or Compare The identification About/);
		expect(out).toMatch(/Starts from the model A check burst About/);
		expect(out).not.toMatch(/Already Made|already made/);
	});

	it('says so when one gauge stands apart', () => {
		const m = read('current', { alarms: { ...MODEL.checks[0].alarms, one_gauge: true } });
		expect(bannerWords({ ...m, waiting: 'acknowledge' }, 'review')).toMatchObject({ head: 'One Gauge Reads Apart From the Rest', text: expect.stringMatching(/Nothing is driven until a person gives a reason\.$/) });
	});
});

describe('answering a hold', () => {
	const next = { levels: [-12, -6, 0], manual: false, review: false };
	it('never says that no burst is left beside a count of two left', () => {
		expect(noMoreBursts(copy({ bursts: { played: 3, left: 0 } }))).toBe('No check burst is left, and none could be judged');
		expect(noMoreBursts(copy({ bursts: { played: 1, left: 2 } }))).toBe('Another check burst would read no better');
	});

	it('says that the drive starts, at what, and where it ends', () => {
		const a = answerOf(copy({ mode: 'step', waiting: 'acknowledge', hold: { ...MODEL.hold!, because: ['changed'] } as never }), next);
		expect(a.then).toMatch(/^The drive starts as soon as you confirm: -12, -6, then 0 dB\./);
		expect(a.confirm).toBe('Start the Schedule With This Reason');
		expect(answerOf(copy({ mode: 'step', waiting: 'acknowledge' }), { ...next, review: true }).then).toMatch(/nothing is driven until you proceed/);
	});

	it('says that only the register has a hold the ledger could not take', () => {
		const last = MODEL.checks.at(-1)!;
		const held = (recorded: boolean, ledger_seq: number | null) =>
			onlyInRegister(copy({ checks: [{ ...last, ledger_seq }], hold: { ...MODEL.hold!, recorded } as never }));
		expect(held(true, null)).toMatch(/register of holds keeps it\.$/);
		expect(held(true, 3)).toBe('');
		expect(held(false, null)).toBe('');
	});

	it('blames the ledger only when it did not take the check', () => {
		const last = MODEL.checks.at(-1)!;
		const said = (ledger_seq: number | null) => {
			const acknowledged = { reason: 'The gauge was looked at', by: 'Kim', at_unix: 1798156800, closes: [], recorded_in: ['/d/model_holds/1.json'] };
			const model = copy({ mode: 'step', checks: [{ ...last, ledger_seq }], acknowledged } as never);
			return text(render(ModelCheck, { props: { model: screen({ state: 'review', phase: 'model_check', model }).model } }).body);
		};
		expect(said(3)).toMatch(/Recorded in the service's register of holds, \/d\/model_holds/);
		expect(said(null)).toMatch(/ledger could not take it\. Recorded in the service's register of holds only/);
	});

	it('tells what a held reading said as past once a person has answered it', () => {
		const last = { ...MODEL.checks.at(-1)!, message: 'The run holds until a person acknowledges it.' };
		const said = (after: number) => {
			const acknowledged = { reason: 'The gauge was looked at', by: 'Kim', at_unix: last.at_unix + after, closes: [], recorded_in: [] };
			return text(render(ModelCheck, { props: { model: screen({ state: 'running', phase: 'running', model: copy({ mode: 'step', checks: [last], acknowledged } as never) }).model } }).body);
		};
		expect(said(60)).toContain('Before the reason below was given: The run holds until a person acknowledges it.');
		// A burst played after the reason is a reading of its own.
		expect(said(-60)).not.toContain('Before the reason');
	});

	it('says that nothing is driven when it only allows another check', () => {
		const m = copy({ waiting: 'acknowledge', hold: { ...MODEL.hold!, because: ['over_prediction'] } as never });
		m.bursts = { ...m.bursts, left: 1 };
		expect(answerOf(m, next).then).toMatch(/^Nothing is driven/);
		m.bursts = { ...m.bursts, left: 0 };
		expect(answerOf(m, next).then).toMatch(/drive starts as soon as you confirm: the run plays its own identification/);
	});

	it('treats a burst cut at a limit of the test as one that judged nothing', () => {
		const m = copy({ waiting: 'acknowledge', hold: { ...MODEL.hold!, because: ['limit_reached'] } as never });
		m.bursts = { ...m.bursts, left: 1 };
		expect(answerOf(m, next)).toMatchObject({ confirm: 'Allow Another Check' });
		const acq = screen({ state: 'running', phase: 'model_check', model: m });
		expect(text(render(ModelCheck, { props: { model: acq.model } }).body)).toMatch(/a response reached one of the test's limits.*Look at that gauge, the setup and the limit/);
	});

	it('names the gauges no check reads, where the model is loaded and beside the reading', () => {
		const m = copy({ not_checked: [{ channel: 4, label: '4X+' }] });
		const acq = screen({ state: 'running', phase: 'model_check', model: m });
		expect(text(render(ModelCheck, { props: { model: acq.model } }).body)).toMatch(/Not checked, since the model does not hold it: channel 4 \(4X\+\)/);
		expect(notCheckedWords(MODEL)).toBeNull();
	});

	it('asks who says that nothing was touched before it loads', () => {
		const d = { ...defaultModelDraft(), path: '/m', hash: 'x' };
		expect(loadWhy(d, 'Not moved since', ' ', 'Bracket', 'below')).toMatch(/name of the person/);
		expect(loadWhy(d, 'Not moved since', 'Robin Person', 'Bracket', 'below')).toBeNull();
		expect(loadWhy(d, null, '', 'Bracket', 'below')).toBeNull();
	});

	it('takes neither an empty name nor a reason of a word', () => {
		expect(reasonWhy('', 'The mass was added on purpose')).toBeTruthy();
		expect(reasonWhy('K. Person', 'ok')).toBeTruthy();
		expect(reasonWhy('K. Person', 'The mass was added on purpose')).toBeNull();
	});

	it('offers to stop before it offers to go on', () => {
		const acq = screen({ state: 'review', phase: 'model_check', model: copy({ mode: 'step', waiting: 'acknowledge' }) });
		const out = text(render(ModelCheck, { props: { model: acq.model } }).body);
		expect(out.indexOf('Stop the Run')).toBeGreaterThan(-1);
		expect(out.indexOf('Stop the Run')).toBeLessThan(out.search(/Go On|Start the Schedule/));
	});

	it('tells a routine hold for the check from one that needs a person', () => {
		const chip = (waiting: string) => render(StateChip, { props: { run: { state: 'review', phase: 'model_check', model: { waiting } } as never } }).body;
		expect(text(chip('check'))).toContain('Holding for the Model Check');
		expect(text(chip('acknowledge'))).toContain('Holding for a Person');
		expect(nextWords(next)).not.toMatch(/undefined/);
	});
});

describe('choosing the model', () => {
	function choosing(preview: Partial<MimoModelPreview>) {
		const acq = screen({});
		acq.model.draft.source = 'model';
		acq.model.previewed = { key: 'k', preview: { ...structuredClone(PREVIEW), ...preview } };
		return acq;
	}
	const burst = golden('event_twr_model').data.model.burst;

	it('starts on Compare, with the cost of a check burst above the choice of mode', () => {
		expect(defaultModelDraft().mode).toBe('compare');
		const html = render(ModelSource, { props: { model: choosing({ burst } as never).model } }).body;
		const at = html.indexOf('data-testid="model-source-burst"');
		expect(at).toBeGreaterThan(-1);
		expect(at).toBeLessThan(html.indexOf('data-testid="model-mode-step"'));
		expect(text(html)).not.toMatch(/low-level|low level/);
	});

	it('asks for the design in the words of the form when nothing could be compared without it', () => {
		const refusal = { reason: 'bad_params', message: 'A model names its design: give "identity.design.name", or the test article\'s name in the setup.' };
		const modes = { ...PREVIEW.modes, step: { allowed: false, refusal } };
		const { model } = choosing({ comparison: null, modes } as never);
		model.draft.identity.design = '';
		const out = text(render(ModelSource, { props: { model } }).body);
		expect(out).toMatch(/Not compared yet\. Name the article's design.*Then compare again\./);
		expect(out).not.toContain('identity.design');
	});

	it('says first, and in the form\'s words, why the model cannot stand in', () => {
		const c = structuredClone(PREVIEW.comparison!);
		c.cannot_stand_in_because = ['the design differs'];
		expect(refusedWords(c, [], false)).toMatch(/model of another design/);
		const html = render(ModelSource, { props: { model: choosing({ comparison: c }).model } }).body;
		expect(html.indexOf('model-would-refuse')).toBeGreaterThan(-1);
		expect(html.indexOf('model-would-refuse')).toBeLessThan(html.indexOf('data-testid="model-compare-again"'));
	});

	it('says that a channel has no place, whose it is and what to do, and never one role against the same', () => {
		const row = (channel: number, label: string, has_place: boolean) => ({ channel, label, has_place });
		const table = [{ index: 1, enabled: true, role: 'control', description: 'Base' }];
		const c = structuredClone(PREVIEW.comparison!);
		c.cannot_stand_in_because = ["the model's channel 1 (Base) has no match in this test"];
		c.identity.only_in_model = [row(1, 'Base', false), row(3, 'Shaker', false)];
		c.identity.only_in_test = [row(1, 'Base', true)];
		expect(refusedWords(c, table, true)).toMatch(/^The model was stored with no whole place for Base, Shaker, .*measure the model again\.$/);
		c.identity.only_in_model = [row(1, 'Base', true)];
		c.identity.only_in_test = [row(1, 'Base', false)];
		expect(refusedWords(c, table, true)).toMatch(/^This test has no whole place for Base\. Give each channel a node and direction/);
		c.identity.only_in_test = [row(1, 'Base', true)];
		expect(refusedWords(c, table, true)).toMatch(/^The model's Base is at another node or direction/);
	});

	it('says that the model was measured at another sample rate, before the run and beside a change it can explain', () => {
		const rate = { part: 'station', name: 'sample_rate', outcome: 'differs' as const, model: '4096 Hz', test: '8192 Hz' };
		const c = structuredClone(PREVIEW.comparison!);
		const said = /measured at 4096 Hz and this test samples at 8192 Hz/;
		const before = () => text(render(ModelSource, { props: { model: choosing({ comparison: c }).model } }).body);
		expect(before()).not.toMatch(said);
		c.identity.differences = [rate];
		expect(before()).toMatch(said);
		expect(before()).toMatch(/Station: sample rate/);
		const m = copy();
		const last = m.checks.at(-1)!;
		last.verdict = 'changed';
		m.identity.differences = [rate];
		expect(text(render(ModelCheck, { props: { model: screen({ state: 'running', phase: 'model_check', model: m }).model } }).body)).toMatch(said);
	});

	it('says before the run that a model with under half of the lines gives no verdict', () => {
		const shown = (known: number) => {
			const c = structuredClone(PREVIEW.comparison!);
			c.lines = { known, band: 496 };
			return text(render(ModelSource, { props: { model: choosing({ comparison: c }).model } }).body);
		};
		expect(shown(244)).toMatch(/244 of the test's 496 lines\. A check needs half of them for a verdict, so it would read Not Judged/);
		expect(shown(248)).not.toMatch(/needs half/);
	});

	it('asks for the serial number, not for a declaration, when the unit is not known', () => {
		expect(setupWords('remounted', { outcome: 'not_stated' } as never)).toMatchObject({ word: 'Unit Not Known', text: expect.stringMatching(/serial number/) });
		expect(setupWords('remounted', { outcome: 'same' } as never).word).not.toBe('Unit Not Known');
		// Declared untouched, and a control gauge was no control in the model: never "not declared untouched".
		expect(setupWords('remounted', { outcome: 'same' } as never, ['channels: role: monitor in the model, control here'])).toMatchObject({ word: 'Not the Same Setup', text: expect.stringMatching(/declared untouched, but the setup is not the model's\..*monitor in the model, control here/) });
		expect(setupWords('remounted', { outcome: 'same' } as never, ['nobody declared the setup untouched since the model was measured']).text).toBe('The same unit, on a setup not declared untouched.');
	});

	it('is on the list of what is left before a run until it is loaded', () => {
		const acq = screen({});
		expect(acq.model.missing).toBeNull();
		acq.model.draft.source = 'model';
		expect(acq.model.missing).toMatch(/^load the stored model/);
		expect(readyNote([], acq.model.missing)).toMatch(/^1 thing before a run: load the stored model/);
	});
});

describe('TWR', () => {
	it('warns where the drive is set that its identification answers above the test', () => {
		const twr = new TwrStore(screen({}), { local: null });
		expect(render(TwrIdentification, { props: { twr } }).body).toContain('twr-id-not-known');
		const burst = structuredClone(golden('event_twr_model').data.model.burst);
		burst.identification = { ...burst.identification, above_test: true, message: 'The identification answers 16 dB over the test.' };
		twr.model.previewed = { key: '', preview: { ...PREVIEW, burst } as never };
		Object.defineProperty(twr.model, 'previewStale', { value: false });
		expect(text(render(TwrIdentification, { props: { twr } }).body)).toMatch(/Louder than the test.*16 dB over the test/);
	});

	it('says the burst plays, not that it is between plays', () => {
		expect(twrLevelStatus({ state: 'running', phase: 'check_burst', plays: {} } as never)).toEqual(modelRunNow('check_burst'));
	});
});

describe('the words of a reading', () => {
	it('names where a resonance went, and never writes minus zero', () => {
		const r = { resonance_shifts: [], resonances_gone: [{ mode: 2, f_hz: 420 }], resonances_appeared: [{ f_hz: 445 }] };
		expect(movedTo(r as never)).toMatchObject({ from: 420, to: 445 });
		expect(signed(-0.01, 1)).not.toMatch(/-0\.0/);
		expect(hz(420.0001)).toBe('420');
	});

	it('gives one rule for the gauge that stands apart', () => {
		expect(oneGaugeWords(MODEL.checks[0])).toMatch(/gauge|reads/i);
	});

	it('leaves the computer\'s own words out of a refusal', () => {
		expect(plainWords('/x: Not a directory (os error 20)')).toBe('/x: that is a file or runs through one, not a folder');
		// as Windows says the same four
		expect(plainWords('The path could not be read: The system cannot find the path specified. (os error 3).')).toBe('The path could not be read: there is nothing at that path.');
		expect(plainWords('C:\\m: Access is denied. (os error 5)')).toBe('C:\\m: this computer does not let the control service in there');
		expect(plainWords('C:\\m: The media is write protected. (os error 19)')).toMatch(/nothing can be written there$/);
		expect(plainWords('C:\\m: The directory name is invalid. (os error 267)')).toMatch(/not a folder$/);
		expect(plainWords('An earlier check held its run 20261224-180441-f1507810 (entry 1).')).toMatch(/^An earlier check held its run of \S.*2026.* \(entry 1\)\.$/);
		expect(plainWords('The disk failed (os error 5).')).toBe('The disk failed.');
		expect(plainWords(`hash sha256:${'a'.repeat(64)}`)).toBe('hash sha256:aaaaaaaaaaaa...');
	});
});

describe('the level while the check plays', () => {
	it('never says that nothing drives', () => {
		const at = (phase: string) => text(render(LevelCard, { props: { run: screen({ state: 'running', phase, model: copy() }).run as never, frame: null } }).body);
		expect(at('check_burst')).toMatch(/Playing the check of the stored model.*Not at test level/);
		expect(at('check_burst')).not.toMatch(/Not driving/);
	});
});

describe('the level while a run ramps down', () => {
	it('names no level it heads for and no time left at the one it leaves', () => {
		const at = (state: string, phase: string) => {
			const run = screen({ state, phase, level_db: 0 }).run!;
			const frame = { run_id: run.run_id, level_db: -27.5, commanded_db: 0, at_level_s: 7, level_s: 60, remaining_at_level_s: 53, channels: [], alarms: [] };
			return text(render(LevelCard, { props: { run: run as never, frame: frame as never } }).body);
		};
		expect(at('running', 'engaged')).toMatch(/to 0\.0 dB.*left/);
		expect(at('stopping', 'ramping_down')).toMatch(/Stopping, ramping down from -27\.5 dB/);
		expect(at('stopping', 'ramping_down')).not.toMatch(/to 0\.0 dB|left/);
	});
});

describe('a run stopped at its check', () => {
	const side = (model: ModelStatus) => text(render(ModelRun, { props: { model: screen({ state: 'finished', phase: 'stopped', model }).model } }).body);
	it('does not say it used the model, and says the hold stays open', () => {
		const held = copy({ held: true, mode: 'step', mode_in_force: 'step', waiting: null, hold: { because: ['over_upper_gate'], message: 'Over.' } as never });
		expect(side(held)).toMatch(/Stored Model Not Used.*ended before it used the model\. The hold stays open for the next run/);
		expect(side({ ...held, checks: [], hold: null, waiting: 'check' } as never)).toMatch(/ended before it used the model\./);
		expect(side({ ...held, hold: null, waiting: null } as never)).toMatch(/used the stored FRF/);
	});
});

describe('the time at full level on MIMO Random', () => {
	it('reads that it runs until stopped only when no time is set', () => {
		const at = (more: Partial<MimoStatus>) => {
			const status = { ...golden('event_mimo_random_status').data, state: 'running', phase: 'full_level', at_level_s: 5, remaining_at_level_s: null, ...more } as MimoStatus;
			return text(render(MimoLevelCard, { props: { status } }).body);
		};
		expect(at({})).toMatch(/at this level, runs until stopped/);
		expect(at({ remaining_at_level_s: 25 })).not.toMatch(/until stopped/);
		expect(at({ phase: 'engaged' })).not.toMatch(/until stopped/);
	});
});

describe('what the climb that made a model met', () => {
	const climb = { abrupt: [{ level: 2, asked_db: -8.5, from_ceiling_db: -6, reasons: ['Resonance 1 at 26.3 Hz moved 2.22 percent in one step, seen most at gauge 7.'] }], closing: { state: 'not_judged' as const, changed: false } };
	const card = (preview: Partial<MimoModelPreview>, loaded: Partial<ModelStatus> | null = null) => {
		const acq = screen({ model: loaded ? copy(loaded) : undefined });
		acq.model.draft.source = 'model';
		acq.model.previewed = { key: '', preview: { ...PREVIEW, ...preview } };
		return render(ModelSource, { props: { model: acq.model } }).body;
	};

	it('is said on the card before the model is loaded, as its own page says it', () => {
		const said = text(card({ climb }));
		expect(said).toContain('The Response Jumped at One Level');
		expect(said).toContain("Level 2, asked -6.0 dB from the run's ceiling (-8.5 dB from the highest test): Resonance 1 at 26.3 Hz moved 2.22 percent in one step, seen most at gauge 7.");
		expect(said).toContain('The closing survey, when the model was stored Not Judged The closing survey could not be compared with the opening one.');
	});

	it('is said of a loaded model that no preview on the card stands for', () => {
		expect(card({ climb }, { climb })).not.toContain('model-loaded-climb');
		expect(card({ content_hash: 'sha256:other', climb: null }, { climb })).toContain('model-loaded-climb-jumped');
	});

	it('is not said of a clean climb, or of a model no climb made', () => {
		for (const none of [null, undefined, { abrupt: [], closing: { state: 'unchanged' as const, changed: false } }]) expect(card({ climb: none })).not.toContain('model-preview-climb');
	});

	it("is in the words of the model's own page, held against them", () => {
		const python = readFileSync(resolve(process.cwd(), '../src/hertzforge/core/article_model_reading.py'), 'utf-8').replace(/'\s*\n\s*'/g, '');
		expect(python).toContain(ABRUPT_WORDS);
		for (const said of Object.values(CLOSING_SAID)) for (const words of [said.word, said.message]) expect(python).toContain(words);
	});

	it('names the level a check compares with, where it is not the level read', () => {
		const at = (checked?: number) => card({}, { level: { ...MODEL.level, index: 3, of: 4, checked } });
		expect(text(at(0))).toMatch(/Checked against Level 0, the model's survey\./);
		for (const same of [3, undefined]) expect(at(same)).not.toContain('model-checked-against');
	});
});
