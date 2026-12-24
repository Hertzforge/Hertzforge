/** The Model Finder's setup rules, verbs, words and plots on their own. */
import { readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import type { FinderBurstSpectra, FinderFrf, FinderLive, FinderRun } from '$lib/protocol/modelFinder';
import type { ChannelRow } from '$lib/protocol/types';
import { newBreakpoint } from '../setup';
import { buildParams, defaultFinderSetup, finderChannels, finderSectionOf, keyOf, localErrors, mergeFinderSetup, newTest, parseLadder, toFinderConfig, within } from './finderSetup';
import { finderActions, finderPrimary, narrowDipsAction, releaseAction, settingAction, type FinderVerbContext } from './finderVerbs';
import { burstView, frfView, liveView, planView } from './finderViews';
import { BURST_OUTCOME_WORDS, closingMark, CONTINUE_WORDS, END_REASON_WORDS, endWords, HOLD_WORDS, nearestCut, NEXT_WORDS, overWords, playingNow, stoppedWords, verdictMark } from './finderWords';

const DIR = `${dirname(fileURLToPath(import.meta.url))}/../../../../../schema/golden/`;
const golden = (name: string) => JSON.parse(readFileSync(`${DIR}${name}.json`, 'utf-8'));
const HELD = golden('event_model_finder_status').data as FinderRun;
const DONE = golden('event_model_finder_finished').data as FinderRun;
const PLAYING = golden('event_model_finder_playing').data as FinderRun;
const NEXT = golden('event_model_finder_next').data as FinderRun;
const FAILED = golden('event_model_finder_failed').data as FinderRun;
const SIM_ONLY = golden('response_error_model_finder_simulator_only').error.message as string;

const row = (index: number, role: ChannelRow['role'], enabled = true) => ({ index, role, enabled, description: `${role} ${index}`, units: 'g' }) as unknown as ChannelRow;
const ROWS = [row(1, 'control'), row(2, 'control'), row(3, 'monitor'), row(4, 'monitor'), row(5, 'drive'), row(6, 'monitor', false)];

const ctx = (over: Partial<FinderVerbContext> = {}): FinderVerbContext => ({ connected: true, controller: true, run: null, setup: 'none', setupErrors: 0, pending: null, busy: null, runsHere: { allowed: true, reason: null, message: null }, ...over });
const at = (state: FinderRun['state'], hold: FinderRun['hold'] = null) => ({ state, hold });

describe('the Model Finder setup', () => {
	it('reads the enabled rows: a monitor with a ceiling is a limit, the others are measured', () => {
		const d = defaultFinderSetup();
		d.limits['4'] = 0.02;
		d.limits['6'] = 0.02; // its row is off
		const ch = finderChannels(ROWS, d);
		expect([ch.controls, ch.limits, ch.monitors, ch.drives].map((l) => l.map((r) => r.index))).toEqual([[1, 2], [4], [3], [5]]);
		const c = toFinderConfig(d, ROWS, [{} as never]);
		expect(c.channels.limits).toEqual([{ channel: 4, ceiling: 0.02 }]);
		expect(c.levels?.ceiling_percent).toBe(75);
		expect('law' in c).toBe(false);
	});

	it('asks for a reference from one table for every control or one each, independent of each other', () => {
		const d = defaultFinderSetup();
		const t = d.tests[0];
		t.tables = { all: [newBreakpoint(20, 'psd', 0.001), newBreakpoint(500, 'psd', 0.001)] };
		const controls = finderChannels(ROWS, d).controls;
		let p = buildParams(d, t, controls)!;
		expect(p.tables).toHaveLength(2);
		expect(p.tables[0].rows).toEqual(p.tables[1].rows);
		expect(p.unspecified).toBe('independent');
		t.same = false;
		t.tables['2'] = [newBreakpoint(20, 'psd', 0.004), newBreakpoint(500, 'psd', 0.004)];
		p = buildParams(d, t, controls)!;
		expect(p.tables[0].rows).not.toEqual(p.tables[1].rows);
		t.source = 'held';
		expect(buildParams(d, t, controls)).toBeNull();
	});

	it('names what is missing before anything is sent, each on its own tab', () => {
		const d = defaultFinderSetup();
		d.title = ' ';
		d.levels.ladder_db = parseLadder('-12, x, 0');
		d.levels.burst_frames = NaN;
		d.drives['5'] = { ceiling_vrms: NaN, peak_v: 3, abort_vrms: null, shaker_text: '{', moving_mass_lb: 0 };
		d.tests.push({ ...newTest(''), source: 'held' });
		const e = localErrors(d, ROWS);
		expect(Object.keys(e).sort()).toEqual(['drive.5.ceiling_vrms', 'drive.5.shaker', 'identity.design.name', 'levels.burst_frames', 'levels.ladder_db', 'series.1.name', 'series.1.reference', 'title']);
		expect(Object.keys(e).map(finderSectionOf).sort()).toEqual(['article', 'article', 'channels', 'channels', 'levels', 'levels', 'tests', 'tests']);
		expect(localErrors(d, [row(1, 'monitor')]).channels).toHaveLength(2);
	});

	it("puts the service's findings on the fields they are about", () => {
		const d = defaultFinderSetup();
		d.limits['4'] = 0.02;
		expect(keyOf({ field: 'config.channels.drives[0].ceiling_vrms' } as never, ROWS, d)).toBe('drive.5.ceiling_vrms');
		expect(keyOf({ field: 'config.channels.limits[0].ceiling' } as never, ROWS, d)).toBe('limit.4.ceiling');
		expect(keyOf({ field: 'config.levels.ladder_db[2]' } as never, ROWS, d)).toBe('levels.ladder_db.2');
		expect(keyOf({ field: 'config.series[1].reference' } as never, ROWS, d)).toBe('series.1.reference');
		expect(within({ 'series.0.table.all.profile.x': ['a'], 'series.1.x': ['b'] }, 'series.0.table.all')).toEqual({ 'profile.x': ['a'] });
	});

	it('fills in what an older draft lacks', () => {
		const d = mergeFinderSetup({ title: 'Kept', levels: { ceiling_percent: 50 } as never });
		expect([d.title, d.levels.ceiling_percent, d.levels.burst_frames, d.tests.length]).toEqual(['Kept', 50, 32, 1]);
	});
});

describe('what a Model Finder run offers', () => {
	it('never offers to arm or start where the service refuses the station, and says its reason', () => {
		const here = { allowed: false, reason: 'simulator_only', message: SIM_ONLY } as FinderVerbContext['runsHere'];
		const a = finderActions(ctx({ run: at('configured'), setup: 'applied', runsHere: here }));
		expect([a.arm.enabled, a.start.enabled]).toEqual([false, false]);
		expect([a.arm.reason, a.start.reason]).toEqual([SIM_ONLY, SIM_ONLY]);
		expect(finderActions(ctx({ run: at('armed'), setup: 'applied', runsHere: here })).start.enabled).toBe(false);
	});

	it('keeps Stop and Abort in reach of any screen while the run is live, with or without control', () => {
		for (const s of ['starting', 'armed', 'running', 'held'] as const) {
			const a = finderActions(ctx({ run: at(s), controller: false, busy: 'Start' }));
			expect([s, a.stop.enabled, a.abort.enabled]).toEqual([s, true, true]);
			expect(a.start.enabled).toBe(false);
		}
		const down = finderActions(ctx({ run: at('stopping') }));
		expect([down.stop.enabled, down.abort.enabled]).toEqual([false, true]);
		expect(finderActions(ctx({ run: at('finished') })).stop.visible).toBe(false);
	});

	it('sends a changed setup before it starts one', () => {
		expect(finderPrimary(ctx())).toBe('apply');
		expect(finderPrimary(ctx({ run: at('configured'), setup: 'applied' }))).toBe('start');
		expect(finderPrimary(ctx({ run: at('configured'), setup: 'changed' }))).toBe('apply');
		expect(finderActions(ctx({ run: at('configured'), setup: 'changed' })).start.enabled).toBe(false);
	});

	it('releases a hold only with the words it lists, a reason, and control', () => {
		const run = at('held', { ...HELD.hold!, actions: ['end_climb'] });
		expect(releaseAction(ctx({ run }), 'continue', 'why').visible).toBe(false);
		expect(releaseAction(ctx({ run }), 'end_climb', ' ')).toMatchObject({ enabled: false, reason: 'Say why, for the record.' });
		expect(releaseAction(ctx({ run }), 'end_climb', 'why').enabled).toBe(true);
		expect(releaseAction(ctx({ run, controller: false }), 'end_climb', 'why').enabled).toBe(false);
		expect(releaseAction(ctx({ run: at('running') }), 'end_climb', 'why').visible).toBe(false);
	});

	it('changes a protection or the ceiling only on an applied setup that is not armed', () => {
		expect(settingAction(ctx({ run: at('configured'), setup: 'applied' })).enabled).toBe(true);
		for (const c of [ctx(), ctx({ run: at('configured'), setup: 'changed' }), ctx({ run: at('armed'), setup: 'applied' }), ctx({ run: at('running'), setup: 'applied' }), ctx({ run: at('configured'), setup: 'applied', controller: false })]) expect(settingAction(c).enabled).toBe(false);
	});
});

describe('the last burst with narrow dips', () => {
	it('goes on only with every protection on, and off at any time before the run is armed', () => {
		const set = { ...HELD, state: 'configured' as const, hold: null };
		const less = { ...set, protections: { ...set.protections, widened_dips: { ...set.protections.widened_dips, on: false } } };
		expect(narrowDipsAction(ctx({ run: set, setup: 'applied' }), true).enabled).toBe(true);
		expect(narrowDipsAction(ctx({ run: less, setup: 'applied' }), true)).toMatchObject({ enabled: false, reason: 'It needs all three protections on.' });
		expect(narrowDipsAction(ctx({ run: less, setup: 'applied' }), false).enabled).toBe(true);
		expect(narrowDipsAction(ctx({ run: { ...set, state: 'running' }, setup: 'applied' }), true).enabled).toBe(false);
	});
});

describe('words, shapes and lines', () => {
	it('tells each verdict and each closing by a word and a shape of its own', () => {
		const of = (what: string | null, label = '') => verdictMark({ verdict: what ? ({ what, label } as never) : null });
		const marks = [of('as_predicted', 'As Predicted'), of('level_dependent', 'Level Dependent, Smooth'), of('abrupt', 'Abrupt'), of(null)];
		expect(new Set(marks.map((m) => m.mark)).size).toBe(4);
		expect(new Set(marks.map((m) => m.word)).size).toBe(4);
		expect(marks.every((m) => m.word)).toBe(true);
		expect(new Set(['current', 'drifted', 'changed', 'not_judged_burst'].map((v) => closingMark(v as never))).size).toBe(4);
		for (const w of [...Object.values(HOLD_WORDS), ...Object.values(BURST_OUTCOME_WORDS)]) expect(w).toMatch(/^[A-Z]/);
	});

	it('says which burst plays and where it is in it, and which is about to', () => {
		expect(playingNow({ ...HELD, state: 'held' })).toBeNull();
		expect(playingNow(DONE)).toBeNull();
		expect(playingNow(PLAYING)).toEqual({ title: 'Burst 2', line: 'Playing -4.5 dB, half step: stage 3 of 4, frame 5 of 8.' });
		expect(playingNow({ ...PLAYING, playing: { ...PLAYING.playing!, settling: true } })?.line).toContain('settling');
		expect(playingNow(NEXT)?.line).toBe('About to play -4.5 dB, half step.');
		expect(playingNow({ ...NEXT, next: null })?.line).toBe('Working out the next burst.');
		expect(playingNow({ ...PLAYING, part: 'noise', playing: null })?.line).toContain('drives at zero');
		expect([overWords(-7.5), overWords(1.25)]).toEqual(['7.5 dB under', '1.3 dB over']);
		// not called the highest: a reading over fewer frames may be higher and further from a cut
		expect(nearestCut({ over_db: -8, channel: 1, hz: 92, frames: 5 }, (c) => `${c}, Base`)).toBe('Nearest to a cut in this burst: 1, Base, 8.0 dB under its limit at 92 Hz, over 5 frames.');
		expect(nearestCut({ over_db: 2, channel: 1, hz: 92 }, () => 'Base')).toBe('Nearest to a cut in this burst: Base, 2.0 dB over its limit at 92 Hz.');
	});

	it('ends every run in plain words with what to do next, a named end in its own', () => {
		const named = endWords(FAILED.end!);
		expect(named.title).toBe('Failed: The Gauges Did Not Follow the Drives');
		const titles = Object.values(END_REASON_WORDS).map((w) => w.title);
		expect(new Set(titles).size).toBe(4);
		for (const w of [...Object.values(END_REASON_WORDS).map((x) => x.next), ...Object.values(NEXT_WORDS)]) expect(w).toMatch(/^[A-Z].*\.$/s);
		expect(endWords({ outcome: 'aborted', reason: null }).title).toBe('Aborted on Command');
		expect(stoppedWords({ samples: 256, of: 4096 })).toBe('The drives stopped 256 samples into a frame of 4096.');
		expect(stoppedWords({ samples: 4096, of: 4096 })).toContain('between two frames');
		expect(stoppedWords(null)).toBeNull();
		// each hold says what going on does; after a burst far over a limit it is no higher level
		expect(Object.keys(CONTINUE_WORDS).sort()).toEqual(Object.keys(HOLD_WORDS).sort());
		expect(CONTINUE_WORDS.far_over).toContain('No higher level');
	});

	it('draws the running response against its limit, and nothing when nothing plays', () => {
		const live = golden('response_model_finder_live').result as FinderLive;
		const v = liveView(live, '1, Base')!;
		expect(v.view.series.map((x) => x.name)).toEqual(['Measured', 'Predicted', 'Asked For', 'Limit']);
		expect(new Set(v.styles.map((x) => String(x.dash))).size).toBe(4);
		expect(liveView({ ...live, what: 'survey', asked: null, predicted: null }, 'x')!.view.series.map((x) => x.name)).toEqual(['Measured', 'Limit']);
		expect(liveView({ ...live, what: 'nothing' }, 'x')).toBeNull();
	});

	it('draws the plan under its ceiling, a burst in four line styles, and a line style to a level', () => {
		const p = planView(HELD.plan)!;
		expect(p.view.series[0].x).toHaveLength(2 * HELD.plan.rows.length);
		// a step, not a slope: no two values at one time
		expect(Array.from(p.view.series[0].x).every((v, i, x) => i === 0 || v > x[i - 1])).toBe(true);
		expect(Math.max(...p.view.series[0].y)).toBeLessThanOrEqual(HELD.plan.ceiling_db + 1e-9);
		expect(new Set(p.styles.map((s) => String(s.dash))).size).toBe(3);
		const b = burstView(golden('response_model_finder_burst').result as FinderBurstSpectra, '1, Base');
		expect(b.view.series.map((s) => s.name)).toEqual(['Measured', 'Predicted', 'Asked For', 'Limit']);
		expect(new Set(b.styles.map((s) => String(s.dash))).size).toBe(4);
		const none = burstView({ ...(golden('response_model_finder_burst').result as FinderBurstSpectra), limit: null, asked: null }, 'x');
		expect(none.view.series).toHaveLength(2);
		const f = frfView(golden('response_model_finder_frf').result as FinderFrf, 'magnitude');
		expect(new Set(f.styles.map((s) => String(s.dash))).size).toBe(3);
		const both = frfView(golden('response_model_finder_frf').result as FinderFrf, 'magnitude', 'surveys');
		expect(both.view.series[0].name).toBe('Opening Survey');
		expect(both.view.series[1].name).toBe('Opening Survey, Repeated');
		expect(both.styles[0].dash).not.toEqual(both.styles[1].dash);
		const sv = frfView(golden('response_model_finder_frf').result as FinderFrf, 'singular');
		expect(sv.view.series).toHaveLength(6);
		expect(sv.styles[0]).toEqual(sv.styles[1]);
	});
});
