/** The Model Finder's setup rules, verbs, words and plots on their own. */
import { readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { FINDER_END_REASONS, type FinderPlan, type FinderBurstSpectra, type FinderFrf, type FinderLive, type FinderMatrix, type FinderRun } from '$lib/protocol/modelFinder';
import type { ChannelRow } from '$lib/protocol/types';
import { refusalFacts, refusalTitle } from '../words';
import { newBreakpoint } from '../setup';
import { buildParams, defaultFinderSetup, finderChannels, finderSectionOf, fitLines, keyOf, driveIsExample, findingWords, isExample, localErrors, localWarnings, fromFinderConfig, mergeFinderSetup, newTest, parseLadder, toFinderConfig, within } from './finderSetup';
import { finderActions, finderPrimary, releaseAction, settingAction, surveyAgainAction, type FinderVerbContext } from './finderVerbs';
import { aheadRows, burstView, frfView, hzPlace, hzTicks, liveView, matrixCells, matrixLevels, planView } from './finderViews';
import { timeWords } from '$lib/model/modelWords';
import { againWords, BURST_OUTCOME_WORDS, closingHelp, closingMark, CONTINUE_WORDS, continueWords, END_REASON_WORDS, endWords, HOLD_WORDS, holdTitle, openHoldWords, LOWERED_WORDS, nearestCut, playingStep, NEXT_WORDS, overWords, playingNow, protectionSettings, releasedWords, stageWords, stoppedWords, verdictMark } from './finderWords';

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

	it('takes the lines of the tests its station runs, until a person or a setup says others', () => {
		const lines = (d: ReturnType<typeof defaultFinderSetup>, drives: number) => {
			fitLines(d, drives);
			return [d.estimation.fs_hz, d.estimation.n_pts];
		};
		const d = defaultFinderSetup();
		expect([lines(d, 1), lines(d, 4), lines(d, 0), lines(d, 1)]).toEqual([[8192, 8192], [12800, 16384], [12800, 16384], [8192, 8192]]);
		// typed, and they stay, even as the other station's
		d.estimation = { fs_hz: 12800, n_pts: 16384 };
		expect([lines(d, 1), lines(d, 4), lines(d, 1)]).toEqual(Array(3).fill([12800, 16384]));
		// one that came with a setup, or from an older shell, is nobody's default
		const c = toFinderConfig(defaultFinderSetup(), ROWS, [{} as never]);
		expect(lines(fromFinderConfig(c), 4)).toEqual([8192, 8192]);
		expect(lines(mergeFinderSetup({ estimation: { fs_hz: 8192, n_pts: 8192 } }), 4)).toEqual([8192, 8192]);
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
		expect(Object.keys(e).map(finderSectionOf).sort()).toEqual(['article', 'channels', 'channels', 'levels', 'levels', 'record', 'tests', 'tests']);
		expect(localErrors(d, [row(1, 'monitor')]).channels).toHaveLength(2);
	});

	it('says what a number may be in plain words, on its own field, before anything is sent', () => {
		const d = defaultFinderSetup();
		// the setup a person starts from asks for one thing, whose name the model carries
		expect(Object.keys(localErrors(d, ROWS))).toEqual(['identity.design.name']);
		d.identity.design = 'Bracket';
		d.limits['4'] = 0;
		d.estimation = { fs_hz: 100, n_pts: 3000 };
		d.levels = { ...d.levels, ceiling_percent: 90, burst_frames: 4, growth_cap_db: 30, exposure_budget_s: 0, ladder_db: [-6, -12] };
		d.drives['5'] = { ceiling_vrms: 0, peak_v: 6, abort_vrms: null, shaker_text: '', moving_mass_lb: 0 };
		d.tests[0].tables = { all: [newBreakpoint(500, 'psd', 0), newBreakpoint(20, 'psd', 0.001)] };
		const e = localErrors(d, ROWS);
		expect(Object.keys(e).sort()).toEqual(['drive.5.ceiling_vrms', 'estimation.fs_hz', 'estimation.n_pts', 'levels.burst_frames', 'levels.ceiling_percent', 'levels.exposure_budget_s', 'levels.growth_cap_db', 'levels.ladder_db', 'limit.4.ceiling', 'series.0.table.all.profile.breakpoints.0.value', 'series.0.table.all.profile.breakpoints.1.freq_hz']);
		// counted on the tab that has the field, in the screen's words and with rows counted as the screen does
		expect(finderSectionOf('estimation.fs_hz')).toBe('tests');
		expect(e['series.0.table.all.profile.breakpoints.1.freq_hz'][0]).toBe("Row 2: the frequency is above row 1's, 500 Hz.");
		expect(JSON.stringify(e)).not.toMatch(/model_finder\.|config\.|fs_hz is|n_pts is|anchor/);
		// what the service says of the frame lands on the same fields
		for (const field of ['fs_hz', 'n_pts', 'grid.fs_hz', 'config.grid.n_pts']) expect(keyOf({ field } as never, ROWS, d)).toBe(`estimation.${field.split('.').at(-1)}`);
	});

	it('warns of a band cut by the sample rate, a climb under the survey and a limit under the noise', () => {
		const d = defaultFinderSetup();
		expect(localWarnings(d, ROWS, null)['estimation.fs_hz']).toBeUndefined();
		d.estimation.fs_hz = 4096;
		d.tests[0].tables = { all: [newBreakpoint(20, 'psd', 0.001), newBreakpoint(2000, 'psd', 0.001)] };
		expect(localWarnings(d, ROWS, null)['estimation.fs_hz'][0]).toBe('A test goes to 2000 Hz and this sample rate measures only to 1600 Hz, so the part above it is left out. Use 5120 Hz or more to keep it.');
		const line = (part: string, response_percent: number) => ({ part, response_percent }) as FinderPlan['rows'][number];
		const plan = (top: number) => ({ rows: [line('opening_survey_1', 8), line('level', top)], grid: { band_hz: [20, 1020] }, series: [{ control_rms: [{ channel: 1, rms: 1 }] }] }) as unknown as FinderPlan;
		expect(localWarnings(d, ROWS, plan(2))['levels.ladder_db'][0]).toContain('2% of the highest test, no higher than the surveys at 8%');
		expect(localWarnings(d, ROWS, plan(75))['levels.ladder_db']).toBeUndefined();
		d.limits['4'] = 1e-12;
		expect(localWarnings(d, ROWS, plan(75))['limit.4.ceiling'][0]).toContain("This limit is 90 dB under the highest test's average");
		d.limits['4'] = 0.01;
		expect(localWarnings(d, ROWS, plan(75))['limit.4.ceiling']).toBeUndefined();
	});

	it('marks the values it filled in as examples until a person edits them or says they are theirs', () => {
		const d = defaultFinderSetup();
		const said = () => Object.keys(localWarnings(d, ROWS, null)).filter((k) => k.endsWith('example'));
		expect(said()).toEqual(['series.0.example', 'drive.5.example']);
		expect(isExample(d.tests[0])).toBe(true);
		d.tests[0].tables.all[0].psd_g2_hz = 0.002;
		expect(isExample(d.tests[0])).toBe(false);
		d.drives['5'] = { ceiling_vrms: 2, peak_v: 6, abort_vrms: null, shaker_text: '', moving_mass_lb: 0 };
		expect(driveIsExample(d, 5)).toBe(false);
		expect(said()).toEqual([]);
		const mine = defaultFinderSetup();
		mine.tests[0].example = false;
		expect(isExample(mine.tests[0])).toBe(false);
	});

	it('still marks as examples the values an earlier version filled in', () => {
		const earlier = () => [newBreakpoint(20, 'psd', 0.001), newBreakpoint(80, 'slope', 3), newBreakpoint(500, 'psd', 0.004), newBreakpoint(1000, 'slope', -3)];
		const kept = { ...newTest('Qualification'), tables: { all: earlier() } };
		const d = mergeFinderSetup(JSON.parse(JSON.stringify({ estimation: { fs_hz: 4096, n_pts: 4096 }, tests: [kept] })));
		expect(isExample(d.tests[0])).toBe(true);
		expect(localWarnings(d, ROWS, null)['series.0.example'][0]).toContain('still has example values');
		d.tests[0].tables.all[3].freq_hz = 900;
		expect(isExample(d.tests[0])).toBe(false);
		const mine = mergeFinderSetup({ tests: [{ ...kept, example: false }] });
		expect(isExample(mine.tests[0])).toBe(false);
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
		expect(releaseAction(ctx({ run }), 'continue', 'why', 'R. Example').visible).toBe(false);
		expect(releaseAction(ctx({ run }), 'end_climb', ' ', 'R. Example')).toMatchObject({ enabled: false, reason: 'Say why, for the record.' });
		expect(releaseAction(ctx({ run }), 'end_climb', 'why', ' ')).toMatchObject({ enabled: false, reason: 'Give your name.' });
		expect(releaseAction(ctx({ run }), 'end_climb', 'why', 'R. Example').enabled).toBe(true);
		expect(releaseAction(ctx({ run, controller: false }), 'end_climb', 'why', 'R. Example').enabled).toBe(false);
		expect(releaseAction(ctx({ run: at('running') }), 'end_climb', 'why', 'R. Example').visible).toBe(false);
	});

	it('changes a protection or the ceiling only on an applied setup that is not armed', () => {
		expect(settingAction(ctx({ run: at('configured'), setup: 'applied' })).enabled).toBe(true);
		for (const c of [ctx(), ctx({ run: at('configured'), setup: 'changed' }), ctx({ run: at('armed'), setup: 'applied' }), ctx({ run: at('running'), setup: 'applied' }), ctx({ run: at('configured'), setup: 'applied', controller: false })]) expect(settingAction(c).enabled).toBe(false);
	});
});

describe('the bounds the service holds', () => {
	it('names a gauge drop and a frame it would refuse, and calls what the simulator plays a structure', () => {
		const at = (drop: number, n_pts: number) => {
			const d = defaultFinderSetup();
			d.levels.gauge_drop_db = drop;
			d.estimation.n_pts = n_pts;
			const e = localErrors(d, []);
			return [e['levels.gauge_drop_db']?.[0], e['estimation.n_pts']?.[0]];
		};
		expect(defaultFinderSetup().levels.gauge_drop_db).toBe(10);
		expect([at(3, 1048576), at(20, 64)]).toEqual([[undefined, undefined], [undefined, undefined]]);
		expect(at(2.9, 2097152)).toEqual(['From 3 to 20 dB.', 'The frame is a power of two from 64 to 1,048,576 samples, such as 2048 or 4096.']);
		expect(findingWords({ reason: 'plant_unknown', message: 'the plant "A" has no output there; see the plant file' })).toBe('the structure "A" has no output there; see the plant file');
	});
});

describe('a gauge that fell, and a hold left open', () => {
	it('opens a setup that has the gauge drop by its older name', () => {
		const levels = { ...defaultFinderSetup().levels, gauge_drop_db: undefined, limit_gauge_drop_db: 7 };
		delete levels.gauge_drop_db;
		expect(mergeFinderSetup({ levels } as never).levels).toMatchObject({ gauge_drop_db: 7 });
		expect(mergeFinderSetup({ levels } as never).levels).not.toHaveProperty('limit_gauge_drop_db');
		const c = toFinderConfig(defaultFinderSetup(), [], [null as never]);
		const opened = fromFinderConfig({ ...c, levels: levels as never }).levels;
		expect([opened.gauge_drop_db, 'limit_gauge_drop_db' in opened]).toEqual([7, false]);
	});

	it('suspects the gauge and not the article, and tells the one in the climb from the one in a survey', () => {
		const fell = endWords({ outcome: 'climb_ended', reason: 'control_gauge' }, [], undefined, null);
		expect(fell.title).toBe('Climb Ended: A Control Gauge Read Far Too Low');
		expect(fell.next).toMatch(/Suspect that gauge, its cable or its mounting, not the article/);
		expect(endWords({ outcome: 'failed', reason: 'control_gauge' }, [], undefined, null).title).toBe('Failed: A Control Gauge Does Not Answer');
		expect(CONTINUE_WORDS.control_gauge).toContain('No higher level');
	});

	it('suspects a sharp resonance and no gauge when one line read over its limit in the opening survey', () => {
		const said = endWords({ outcome: 'failed', reason: 'survey_line_over', part: 'opening_survey_1' }, [], undefined, null);
		expect(said.title).toBe('Failed: One Line Read Over Its Limit in the Opening Survey');
		expect(said.next).toContain('a sharp resonance there is the likely cause');
		expect(said.next).toContain('Set Frame to 8192 samples');
		expect(said.next).not.toMatch(/cable|sensitivity/);
		expect(endWords({ outcome: 'failed', reason: 'control_gauge' }, [], undefined, null).next).toBe("Check that gauge, its cable and its channel's sensitivity. Then start again.");
	});

	it('says of every hold an end can leave open why, and what a person does', () => {
		const schema = JSON.parse(readFileSync(`${dirname(fileURLToPath(import.meta.url))}/../../../../../schema/protocol.schema.json`, 'utf-8'));
		const names = schema.$defs.modelFinderEnd.properties.hold.oneOf[0].properties.what.enum as never[];
		expect(names).toContain('burst_over_limit');
		for (const what of names) {
			const kept = openHoldWords({ what, part: 'climb', recorded: true });
			expect(kept.why).not.toMatch(/because [a-z]*_/);
			expect(kept.next).toMatch(/holds until a person acknowledges it/);
			const lost = openHoldWords({ what, part: 'climb', recorded: false });
			expect(lost.title).toBe('A Hold Stays Open and Could Not Be Recorded');
			expect(lost.next).toMatch(/no test drives these channels, no Model Finder run is armed.*has room.*Leave the control service running/);
		}
		expect(refusalTitle('model_hold_not_recorded', 'refused')).toBe('The Register of Holds Cannot Be Written');
		expect(refusalFacts('model_hold_not_recorded', undefined).join(' ')).toMatch(/^Nothing was played by this request\. .*another service.*ask again.*has room.*Leave the control service running/);
	});
});

describe('a survey taken again', () => {
	const BACK = golden('event_model_finder_came_back').data as FinderRun;
	const open = { ...BACK, closing: { ...BACK.closing!, may_survey_again: true } };
	it("is a person's, from a finished run that has something to survey, and says why it waits", () => {
		expect(surveyAgainAction(ctx({ run: open }))).toEqual({ visible: true, enabled: true, reason: null });
		expect(surveyAgainAction(ctx({ run: BACK })).visible).toBe(false);
		expect(surveyAgainAction(ctx({ run: { ...open, state: 'running' } })).visible).toBe(false);
		expect(surveyAgainAction(ctx({ run: open, controller: false })).reason).toBe('Take control to survey the article again.');
		expect(surveyAgainAction(ctx({ run: open, runsHere: { allowed: false, reason: 'simulator_only', message: 'Only on the simulator.' } })).reason).toBe('Only on the simulator.');
	});
	it('says what it plays and what the article will have seen, and when that is over the budget', () => {
		const row = open.plan.rows.find((r) => r.part === 'closing_survey')!;
		expect(againWords(open)).toContain(`for ${timeWords(row.time_s)}`);
		expect(againWords(open)).toContain(`${timeWords(open.exposure.ceiling_s + row.ceiling_s)} of the budget of ${timeWords(open.exposure.budget_s)}.`);
		expect(againWords({ ...open, exposure: { ...open.exposure, ceiling_s: open.exposure.budget_s! } })).toContain('which is over it');
	});
});

describe('words, shapes and lines', () => {
	it('tells each verdict and each closing by a word and a shape of its own', () => {
		const of = (what: string | null, label = '') => verdictMark({ verdict: what ? ({ what, label } as never) : null, outcome: { what: 'completed' } as never });
		const marks = [of('as_predicted', 'As Predicted'), of('level_dependent', 'Level Dependent, Smooth'), of('abrupt', 'Abrupt'), of(null)];
		expect(new Set(marks.map((m) => m.mark)).size).toBe(4);
		expect(new Set(marks.map((m) => m.word)).size).toBe(4);
		expect(marks.every((m) => m.word)).toBe(true);
		const of2 = (verdict: string, size: string | null = null) => closingMark({ verdict, size } as never);
		expect(new Set([of2('current'), of2('coming_back', 'drifted'), of2('different', 'drifted'), of2('different', 'changed'), of2('not_judged_burst'), of2('compared_only')]).size).toBe(6);
		expect([of2('came_back'), of2('not_measured')]).toEqual(['pass', 'unknown']);
		for (const w of [...Object.values(HOLD_WORDS), ...Object.values(BURST_OUTCOME_WORDS)]) expect(w).toMatch(/^[A-Z]/);
	});

	it('says which burst plays and where it is in it, and which is about to', () => {
		expect(playingNow({ ...HELD, state: 'held' })).toBeNull();
		expect(playingNow(DONE)).toBeNull();
		expect(playingNow(PLAYING)).toEqual({ title: 'Burst 2', line: 'Playing -4.5 dB, half step: stage 3 of 4, frame 5 of 8.' });
		expect(playingStep(PLAYING)).toBe('2. -4.5 dB');
		expect(playingNow({ ...PLAYING, playing: { ...PLAYING.playing!, settling: true } })?.line).toContain('settling');
		expect(playingNow(NEXT)?.line).toBe('About to play -4.5 dB, half step.');
		expect(playingNow({ ...NEXT, next: null })?.line).toBe('Working out the next burst.');
		expect(playingNow({ ...PLAYING, part: 'noise', playing: null })?.line).toContain('drives at zero');
		expect([overWords(-7.5), overWords(1.25)]).toEqual(['7.5 dB under', '1.3 dB over']);
		// not called the highest: a reading over fewer frames may be higher and further from a cut
		expect(nearestCut({ over_db: -8, channel: 1, hz: 92, frames: 5 }, (c) => `${c}, Base`, true)).toBe('Nearest to a cut while it played: 1, Base, 8.0 dB under its limit at 92 Hz, averaged over 5 frames so far.');
		// A burst that is over is not "so far".
		expect(nearestCut({ over_db: -8, channel: 1, hz: 92, frames: 32 }, () => 'Base')).toMatch(/averaged over 32 frames\.$/);
		expect(nearestCut({ over_db: 2, channel: 1, hz: 92 }, () => 'Base')).toBe('Nearest to a cut while it played: Base, 2.0 dB over its limit at 92 Hz.');
	});

	it('ends every run in plain words with what to do next, a named end in its own', () => {
		const named = endWords(FAILED.end!, [], undefined, null);
		expect(named.title).toBe('Failed: The Gauges Did Not Follow the Drives');
		// the reasons are the contract's own list, read from its schema, and none goes unnamed
		const listed = readFileSync(`${DIR}../protocol.schema.json`, 'utf-8').match(/\{"enum": (\["not_reached", [^\]]*"most_bursts"[^\]]*\])/)![1];
		expect(JSON.parse(listed)).toEqual([...FINDER_END_REASONS, null]);
		expect(Object.keys(END_REASON_WORDS).sort()).toEqual([...FINDER_END_REASONS].sort());
		const titles = Object.values(END_REASON_WORDS).map((w) => w.title);
		expect(new Set(titles).size).toBe(19);
		for (const w of [...Object.values(END_REASON_WORDS).map((x) => x.next), ...Object.values(NEXT_WORDS)]) expect(w).toMatch(/^[A-Z].*\.$/s);
		expect(endWords({ outcome: 'aborted', reason: null }, [], undefined, null).title).toBe('Aborted on Command');
		// a limit gauge dead at a survey is not one that fell in the climb: the first left no model
		expect(endWords({ outcome: 'failed', reason: 'limit_gauge' }, [], undefined, null).next).toContain('No level was played');
		expect(endWords({ outcome: 'climb_ended', reason: 'limit_gauge' }, [], undefined, null).next).toContain('The model holds the levels measured');
		// a folder lost while a stop was on its way is said with the stop, and the exposure is to be noted by hand
		expect(endWords({ outcome: 'operator_stop', reason: 'record_incomplete' }, [], undefined, null).title).toBe("Stopped on Command, and the Run's Folder Is Not Complete");
		expect(endWords({ outcome: 'failed', reason: 'record_incomplete' }, [], undefined, null).next).toContain('Note what the article has seen');
		expect(stoppedWords({ samples: 256, of: 4096 })).toBe('The drives stopped 256 samples into a frame of 4096.');
		expect(stoppedWords({ samples: 4096, of: 4096 })).toContain('between two frames');
		expect(stoppedWords(null)).toBeNull();
		// each hold says what going on does; after a burst far over a limit it is no higher level
		expect(Object.keys(CONTINUE_WORDS).sort()).toEqual(Object.keys(HOLD_WORDS).sort());
		expect(CONTINUE_WORDS.far_over).toContain('No higher level');
		expect(CONTINUE_WORDS.limit_gauge).toContain('No higher level');
		// the same hold in the closing survey is another thing: no climb is left to go on with
		expect(continueWords({ what: 'survey_over_limit', part: 'closing_survey' })).toMatch(/closing survey again.*Stop ends the run.*nothing says whether the article changed/);
		expect(continueWords({ what: 'survey_over_limit', part: 'opening_survey_1' })).toBe(CONTINUE_WORDS.survey_over_limit);
		expect(holdTitle({ what: 'survey_over_limit', part: 'closing_survey' })).toBe('Held: The Closing Survey Went Over a Limit');
		expect(holdTitle({ what: 'survey_over_limit', part: 'opening_survey_1' })).toBe(HOLD_WORDS.survey_over_limit);
		// a hold an earlier run left says nothing of how this one went
		expect(endWords({ outcome: 'completed', reason: null }, [{ hold: 'earlier_hold', action: 'continue' }], undefined, { verdict: 'current' }).title).toBe('Completed');
		expect(releasedWords({ hold: 'earlier_hold', asked_db: null, action: 'continue', reason: 'Looked at it.', by: 'A', seat: 'Shell', at_unix: 0 })).toMatch(/^Before anything was driven the run held/);
	});

	it('says how far under its level a survey was taken, and what the early cuts are', () => {
		expect([stageWords(0), stageWords(undefined)]).toEqual(['', '']);
		expect(stageWords(-6)).toBe("Taken 6 dB under the opening survey's level.");
		expect(protectionSettings('measured_limit', HELD.protections.measured_limit.settings)).toMatch(/3 dB over on few frames, 5 dB over inside a frame length/);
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

	it('says an article on its way back is not shown to be changed, and that unchanged is not linear', () => {
		for (const verdict of ['coming_back', 'different', 'not_judged_setup'] as const) expect(closingHelp({ verdict, surveys: 1 })).toBeNull();
		for (const verdict of ['current', 'came_back'] as const) expect(closingHelp({ verdict, surveys: 3 })).toMatch(/not say that the article responds alike/);
		// one that matched the first time was never seen away, so nothing came back
		expect(closingHelp({ verdict: 'current', surveys: 1 })).toBe('This does not say that the article responds alike at every level.');
		expect(closingHelp({ verdict: 'current', surveys: 2 })).toContain('came back from the climb');
	});

	it('gives each level still to come its prediction, and none before there is one', () => {
		expect(aheadRows(DONE)).toEqual([]);
		const rows = aheadRows(NEXT);
		expect(rows.map((r) => r.level_db)).toEqual([-6, -3, 0]);
		expect(rows[0].p.notches.map((n) => LOWERED_WORDS[n.by])).toEqual(['Widened Dip', 'Response Limit']);
		const first = NEXT.bursts[0];
		const after = (what: string, state: FinderRun['state'] = 'running') => aheadRows({ ...NEXT, state, bursts: [{ ...first, asked_db: -6, outcome: { ...first.outcome, what: what as never } }] }).map((r) => r.now);
		expect(after('completed')).toEqual(['played', 'to_come', 'to_come']);
		expect(after('cut')[0]).toBe('not_reached');
		// the level the drives play says so, and the next one before it starts, half steps and all
		const now = (over: Partial<FinderRun>) => aheadRows({ ...NEXT, bursts: [], ...over }).map((r) => r.now);
		expect(now({ next: null, playing: { asked_db: -3 } as never })).toEqual(['to_come', 'playing', 'to_come']);
		expect(now({ playing: null, next: { asked_db: 0 } as never })).toEqual(['to_come', 'to_come', 'next']);
		expect(now({ state: 'held', next: null, playing: { asked_db: -3 } as never })).toEqual(['to_come', 'to_come', 'to_come']);
		// a level the service refused was never played, and a run that is over has none to come
		expect(after('refused', 'finished')).toEqual(['not_played', 'not_played', 'not_played']);
		expect([hzPlace(10, [10, 1000]), hzPlace(100, [10, 1000]), hzPlace(9999, [10, 1000])]).toEqual([0, 50, 100]);
		expect(hzTicks([20, 1000])).toEqual([50, 100, 200, 500]);
		expect(hzTicks([64, 176])).toEqual([70, 100, 150]);
		expect(hzTicks([64, 80])).toHaveLength(3);
	});

	it('draws every pair at once, a line style to a level and one scale to a gauge', () => {
		const m = golden('response_model_finder_frf_matrix').result as FinderMatrix;
		const g = matrixCells(m);
		expect([g.rows.length, g.rows[0].cells.length, g.rows[0].cells[0].length]).toEqual([m.gauges.length, m.drives.length, m.levels.length]);
		expect(new Set(g.looks.map((l) => String(l.look.dash))).size).toBe(2);
		expect([g.rows[0].low, g.rows[0].high]).toEqual([0.125, 4]);
		// the largest value of the row is at the top of its plot, where that pair and level have it
		expect(g.rows[0].cells[0][0]).toMatch(/L[\d.]+ 2L/);
		expect(g.rows[0].cells[1].join('')).not.toMatch(/ 2(L|$)/);
		const known = [null, -6, -4.5, 0, -1].map((level_db, level) => ({ level, level_db }));
		expect(matrixLevels(known, false)).toEqual([0, 3]);
		expect(matrixLevels(known, true)).toEqual([0, 1, 2, 3, 4]);
		expect(matrixLevels(known.slice(0, 1), false)).toEqual([0]);
	});
});
