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
import type { MimoModelPreview, MimoStatus } from '$lib/protocol/mimo';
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
import { answerOf, bannerWords, noMoreBursts, deciding, defaultModelDraft, hz, loadWhy, movedTo, nextWords, notCheckedWords, openHolds, oneGaugeWords, onlyInRegister, plainWords, reasonWhy, refusedWords, setupWords, signed, type ModelStatus } from './model';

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
		expect(bannerWords(read('changed'), 'running')?.text).toMatch(/ at [\d.]+ Hz\./);

		expect(bannerWords(read('current'), 'running')).toBeNull();
		expect(bannerWords(copy({ held: true }), 'running')).toBeNull();
	});

	it('goes by the reading that decides: one against a refresh, not the one against the measurement', () => {
		const c = structuredClone(MODEL.checks[0]);
		const quiet = { ...c, against_refresh: { seq: 3, content_hash: 'x', verdict: 'current', would_read: null, alarms: c.alarms, decides: true, reading: { ...c.reading!, worst_third_octave: { center_hz: 200, value: 0.01 } } } };
		expect(bannerWords(read('changed', { against_refresh: quiet.against_refresh }), 'running')).toBeNull();
		expect(deciding(quiet as never)).toMatchObject({ value: 0.01, of: 'the refresh' });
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

	it('says first, and in the form\'s words, why the model cannot stand in', () => {
		const c = structuredClone(PREVIEW.comparison!);
		c.cannot_stand_in_because = ['the design differs'];
		expect(refusedWords(c, [], false)).toMatch(/model of another design/);
		const html = render(ModelSource, { props: { model: choosing({ comparison: c }).model } }).body;
		expect(html.indexOf('model-would-refuse')).toBeGreaterThan(-1);
		expect(html.indexOf('model-would-refuse')).toBeLessThan(html.indexOf('data-testid="model-compare-again"'));
	});

	it('asks for the serial number, not for a declaration, when the unit is not known', () => {
		expect(setupWords('remounted', { outcome: 'not_stated' } as never)).toMatchObject({ word: 'Unit Not Known', text: expect.stringMatching(/serial number/) });
		expect(setupWords('remounted', { outcome: 'same' } as never).word).not.toBe('Unit Not Known');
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
