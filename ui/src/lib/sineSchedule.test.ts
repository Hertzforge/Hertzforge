/**
 * The Sine level schedule as the operator sees it, rendered on the server: each level's sweeps with
 * the ways they go, a dwell's seconds, the totals the service worked out, and an end a setup was
 * saved with.
 */
import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import SineControl from '$lib/acquire/sine/SineControl.svelte';
import SineLevelCard from '$lib/acquire/sine/SineLevelCard.svelte';
import SineModeEditor from '$lib/acquire/sine/SineModeEditor.svelte';
import SineProfileEditor from '$lib/acquire/sine/SineProfileEditor.svelte';
import SineScheduleEditor from '$lib/acquire/sine/SineScheduleEditor.svelte';
import { defaultSineSetup, type SineDraft } from '$lib/acquire/sine/sineSetup';

const DERIVED = { total_sweeps: 6, test_s: 1196, identification_s: 30, identification_g_rms: 0.07, grid: { fs_hz: 16384, tick_s: 0.01, actual: false }, band_hz: [20, 2000], tracking: { verdict: 'ok', message: null } };
function shown(edit: (d: SineDraft) => void = () => {}, derived: object = {}, page: unknown = SineScheduleEditor, more: object = {}): string {
	const setup = defaultSineSetup();
	edit(setup);
	const sine = { setup, locked: false, fieldErrors: {}, fieldWarnings: {}, specScaleDb: 0, ...more, key: 'k', checkedKey: 'k', check: { views: [], derived: { ...DERIVED, ...derived } } };
	return render((page ?? SineScheduleEditor) as typeof SineScheduleEditor, { props: { sine } as never }).body.replace(/<!--.*?-->/g, '');
}
const CONTROL = { sineLaws: [], lawProblems: [], law: null, rows: [] };
const cell = (html: string, testid: string) => new RegExp(`data-testid="${testid}"[^>]*>([^<]*)`).exec(html)?.[1] ?? null;
const paths = (html: string) => [0, 1, 2, 3, 4].map((i) => cell(html, `sine-level-${i}-path`));

describe('the Sine level schedule', () => {
	it('gives each level its sweeps and the ways they go, and the totals to read', () => {
		const html = shown();
		expect(paths(html)).toEqual(['Up', 'Down', 'Up', 'Down', 'Up, down']);
		expect(html).toContain('data-testid="sine-level-4-hold"');
		expect([cell(html, 'sine-total-sweeps'), cell(html, 'sine-schedule-time')]).toEqual(['6', '1196 s']);
		expect(paths(shown((d) => (d.test.sweep.direction = 'down')))[4]).toBe('Down, up');
		expect(paths(shown((d) => (d.schedule.start_db = -6)))).toEqual(['Not run', 'Not run', 'Up', 'Down', 'Up, down']);
	});

	it('says the way back of a one-direction path is not driven and not counted, and asks no first sweep', () => {
		const html = shown((d) => (d.test.sweep.path = 'every_down'));
		expect(paths(html)).toEqual(['Down', 'Down', 'Down', 'Down', 'Down, 2 times']);
		expect(html).toContain('high edge with nothing driven');
		expect(html).not.toContain('sine-dir-up');
		expect(shown()).toContain('sine-dir-up');
	});

	it('counts a dwell in seconds, with no path', () => {
		const html = shown((d) => (d.test.kind = 'dwell'), { total_sweeps: null });
		expect(html).not.toContain('sine-path-up_down');
		expect(paths(html)).toEqual([null, null, null, null, null]);
		expect(html).toContain('data-testid="sine-level-0-hold"');
		expect(cell(html, 'sine-total-sweeps')).toBeNull();
	});

	it('runs until the operator stops it in manual', () => {
		const html = shown((d) => (d.schedule.mode = 'manual'), { total_sweeps: null, test_s: null });
		expect(cell(html, 'sine-schedule-time')).toBe('Until you stop it');
		expect(html).toContain('the run goes on until you stop it');
	});

	it('says an end a setup was saved with, in place of counts that do not apply', () => {
		const html = shown((d) => (d.test.saved_end = { test: 'sweep', end: { sweeps: null, duration_s: 900 }, rungs: { per_level: { sweeps: 1 }, full_level: { sweeps: 2 } } }));
		expect(html).toContain('after 900 s of test time');
		expect(html).toContain('Let the Level Schedule End It');
		expect(html).not.toContain('sine-level-0-hold');
	});

	it('is the only place a count is given: the Test page has none', () => {
		const html = shown(() => {}, {}, SineModeEditor);
		for (const id of ['sine-sweeps', 'sine-end-sweeps', 'sine-duration', 'sine-dir-up']) expect(html).not.toContain(`data-testid="${id}"`);
		expect(html).toContain('sine-start');
	});

	it('marks the levels above the test spec by name, with what the service says they come to', () => {
		const marked = (html: string) => [0, 1, 2, 3, 4].filter((i) => html.includes(`data-testid="sine-level-${i}-above"`));
		expect(marked(shown())).toEqual([]);
		expect(marked(shown(undefined, {}, undefined, { specScaleDb: 6 }))).toEqual([3, 4]);
		const over = (d: SineDraft) => (d.schedule.levels[4] = 3);
		const html = shown(over, {}, undefined, { fieldWarnings: { 'schedule.levels.4': ['+3 dB: 1.413 g peak'] } });
		expect(marked(html)).toEqual([4]);
		expect(html).toContain('Above Test Spec');
		expect(html).toContain('+3 dB: 1.413 g peak');
		expect(shown(over)).toContain('Did you mean -3 dB?');
	});

	it('scales the spec on its peak, shown before and after in each row\'s own unit', () => {
		const derived = { scale: { by: 'peak_g', value: 2, db: 6.021, spec_peak_g: 1, peak_g: 2, rows: [{ freq_hz: 20, quantity: 'disp_pp_in', spec_value: 0.01, value: 0.02 }], message: 'Scaled 2x on peak g (+6.02 dB): 2 g peak, where the test spec is 1 g peak.' } };
		const html = shown((d) => (d.scale = { how: 'multiplier', multiplier: 2, db: 0 }), derived, SineProfileEditor, { acq: {}, imported: null });
		for (const said of ['2x on peak g is +6 dB', 'Scaled 2x on peak g', '0.01 in pk-pk', '0.02 in pk-pk', '1.000 g', 'Above Test Spec']) expect(html).toContain(said);
		expect(html).not.toContain('scale-on-psd');
	});

	it('says on the run that its level is above the spec, and the scale', () => {
		const status = { state: 'running', phase: 'engaged', test: 'sweep', mode: 'auto', levels_db: [-6, 0], spec_scale_db: 6, level_db: 0, sweeps: { done: 0, of: 1 }, end: null };
		const card = (over: object) => render(SineLevelCard, { props: { status: { ...status, ...over }, live: null } as never }).body;
		expect(card({})).toContain('sine-level-above');
		expect(card({})).toContain('Test spec scaled +6 dB');
		expect(card({ level_db: -6 })).not.toContain('sine-level-above');
		expect(card({ spec_scale_db: undefined })).not.toContain('sine-level-scale');
	});

	it('says what the tracking filter set itself to, in the setup and on the run', () => {
		const message = 'The tracking filter sets itself to 12.4 Hz to follow this sweep; the setup\'s 2 Hz is too narrow for it.';
		const set = { tracking: { verdict: 'set', ratio: 0.2, at_hz: null, message, set_to: { kind: 'fixed', hz: 12.4 } } };
		for (const page of [SineModeEditor, SineControl]) {
			expect(shown(() => {}, set, page, CONTROL)).toContain(message);
			expect(shown(() => {}, {}, page, CONTROL)).not.toContain('sets itself to');
		}
		expect(shown(() => {}, set, SineModeEditor)).not.toMatch(/aq-notice aq-small[^"]* warn/);
		const card = (over: object) => render(SineLevelCard, { props: { status: { state: 'running', phase: 'engaged', test: 'sweep', mode: 'auto', levels_db: [0], level_db: 0, end: null, ...over }, live: null } as never }).body;
		expect(card({ tracking_set: { kind: 'proportional', pct: 22.5, max_hz: 100 } })).toContain('Tracking filter set itself to 22.5% of the frequency, at most 100 Hz to follow the sweep');
		expect(card({})).not.toContain('sine-level-tracking');
	});
});
