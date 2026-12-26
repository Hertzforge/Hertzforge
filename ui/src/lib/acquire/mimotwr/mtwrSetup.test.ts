/**
 * MIMO TWR's setup, grid, words and verbs, without a service: the draft fitted to the table, the
 * reference set's columns offered by name then by order, what the editor can name before anything
 * is sent, the configuration sent and read back, a service finding placed on its row, a law refused
 * for the setup's shape, the answers to a prediction hold, the error grid's marks, the readings
 * table's order, the end in plain words, and what the run offers.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import type { ChannelRow } from '$lib/protocol/types';
import type { LawEntry } from '$lib/protocol/mimo';
import type { MimoTwrPlayRow, MimoTwrReferenceFacts, MimoTwrState } from '$lib/protocol/mimoTwr';
import { defaultMtwrSetup, fitMtwrChannels, fromMtwrConfig, lawRefusal, localErrors, mtwrByKey, mtwrSectionOf, offerColumns, parseRungs, setInputRole, toMtwrConfig, useReference, assignColumn, feeds } from './mtwrSetup';
import { errorGrid, readingRows, sortReadings } from './mtwrGrid';
import { endWords, gateWords, holdWords, isUnseenDriveHold, ladderRungs, predictionCells, rungVerdict, unseenWords } from './mtwrWords';
import { servedWaits, stationWaits } from './mtwrStation';
import { TABLE_RESTORED_WAIT } from '../actions';
import { mtwrBarActions, mtwrOwnActions, mtwrStartWaits, type MtwrVerbContext } from './mtwrVerbs';
import { holdAnswers, outOfReachPct, widenedGateMin } from './mtwrStore.svelte';

function row(index: number, role: ChannelRow['role'], description = `${role} ${index}`): ChannelRow {
	return { index, enabled: true, description, role, physical: null, units: role === 'drive' ? 'V' : 'g' } as unknown as ChannelRow;
}

const rows = [row(1, 'control', 'Front Z'), row(2, 'control', 'Rear Z'), row(3, 'control', 'Cab'), row(4, 'drive'), row(5, 'drive'), row(6, 'monitor', 'strain 1'), row(7, 'monitor')];

const set: MimoTwrReferenceFacts = {
	sha256: 'a'.repeat(64),
	rate_hz: 4096,
	frames: 32768,
	path: '/data/road',
	columns: ['left_y', 'rear_z', 'front_z', 'strain_1'].map((name) => ({ name, unit: name.startsWith('strain') ? 'ue' : 'g', peak: 1, rms: 0.3 }))
};

function ready() {
	const d = defaultMtwrSetup();
	fitMtwrChannels(d, rows);
	for (const x of d.drives) x.ceiling_vpk = 4;
	useReference(d, set, rows);
	assignColumn(d, 'left_y', 3);
	d.law = { id: 'matrix', params: { gain: 0.5 } };
	return d;
}

function playRow(index: number, rung: number, errs: number[], gate = 10, kind: MimoTwrPlayRow['kind'] = 'play'): MimoTwrPlayRow {
	const controls = errs.map((e, i) => ({ channel: String(i + 1), rms_error_pct: e, gate_pct: gate, passed: e <= gate }));
	return {
		index,
		kind,
		rung,
		rung_db: [-6, 0][rung] ?? 0,
		verdict: { passed: controls.every((c) => c.passed), global_rms_error_pct: Math.max(...errs), controls },
		readings: { opposition_ratio: 0.1 * index, max_drive_share_pct: 50, condition_max: 3 + index },
		drive_vpk: [1 + index, 2],
		limited: false
	} as unknown as MimoTwrPlayRow;
}

describe('the MIMO TWR setup', () => {
	it('fits the draft to the table: controls, drives and monitors, a new drive with no ceiling', () => {
		const d = defaultMtwrSetup();
		expect(fitMtwrChannels(d, rows)).toBe(true);
		expect(d.controls.map((c) => c.channel)).toEqual([1, 2, 3]);
		expect(d.drives.map((x) => [x.channel, Number.isNaN(x.ceiling_vpk)])).toEqual([
			[4, true],
			[5, true]
		]);
		expect(d.inputs.map((x) => [x.channel, x.role])).toEqual([
			[6, 'monitor'],
			[7, 'monitor']
		]);
		expect(localErrors(d)['drives.0.ceiling_vpk']).toEqual(["Give the drive's ceiling in volts peak. There is no default: it is your amplifier input."]);
	});

	it("offers the set's columns by name, and never by their place in the set", () => {
		const cols = offerColumns(
			set.columns.map((c) => c.name),
			[1, 2, 3],
			[6, 7],
			rows
		);
		// front_z and rear_z by their description, strain_1 to the monitor named so; nothing says left_y is the cab's
		expect(cols).toEqual([
			{ column: 'left_y', channel: null },
			{ column: 'rear_z', channel: 2 },
			{ column: 'front_z', channel: 1 },
			{ column: 'strain_1', channel: 6 }
		]);
	});

	it('gives a column to the channel at its node and direction, whatever order the station lists them in', () => {
		const at = (index: number, description: string, node: number | null, direction = 'Z+') => ({ ...row(index, 'control', description), node, direction: node === null ? '' : direction });
		const offered = (station: ChannelRow[], names = ['101Z+', '102Z+', '103Z+', '104Z+']) => offerColumns(names, station.map((r) => r.index), [], station).map((c) => c.channel);
		const four = [at(1, '104Z+', 104), at(2, 'Rib', 102), at(3, '101Z+', null), at(4, 'Tip', 103)];
		expect(offered(four)).toEqual([3, 2, 4, 1]);
		// the opposite direction is another place, one place at two rows is neither's, and a row called one place that states another is neither
		expect(offered([at(1, 'Rib', 101, 'Z-')], ['101Z+'])).toEqual([null]);
		expect(offered([at(1, 'A', 101), at(2, 'B', 101)], ['101Z+'])).toEqual([null]);
		expect(offered([at(3, '101Z+', 101), at(4, '101Z+', 103)], ['101Z+', '103Z+'])).toEqual([null, null]);
		const d = defaultMtwrSetup();
		fitMtwrChannels(d, four);
		d.reference.columns = [{ column: '104Z+', channel: 1 }, { column: '103Z+', channel: 2 }];
		expect(feeds(d, four).map((f) => [f.channel, f.column, f.differs])).toEqual([[1, '104Z+', false], [2, '103Z+', true], [3, null, false], [4, null, false]]);
	});

	it("takes the set's rate, and names a control without a column and a rate other than the set's", () => {
		const d = ready();
		expect(d.fs_hz).toBe(4096);
		expect(localErrors(d, set)).toEqual({});
		assignColumn(d, 'left_y', null);
		expect(localErrors(d, set)['reference.columns']).toEqual(['Control 3 has no reference column: assign one to every control.']);
		assignColumn(d, 'left_y', 3);
		d.fs_hz = 8192;
		expect(localErrors(d, set).fs_hz).toEqual(["The set is at 4096 Hz; the run's rate must be the set's."]);
		// a rate read from a time column is the rate it plainly is
		d.fs_hz = 4095.9999998;
		expect(localErrors(d, set).fs_hz).toBeUndefined();
		expect(localErrors(defaultMtwrSetup())['reference.sha256']).toEqual(['Import the reference set.']);
	});

	it('loses a monitor\'s column when it stops being a monitor, and asks a limit channel for a bound', () => {
		const d = ready();
		setInputRole(d, 6, 'limit');
		expect(d.reference.columns.find((c) => c.column === 'strain_1')?.channel).toBeNull();
		expect(localErrors(d, set)['inputs.6.peak']).toEqual(['Give a peak bound, a running rms bound, or both.']);
		d.inputs[0].peak = 300;
		expect(localErrors(d, set)['inputs.6.peak']).toBeUndefined();
	});

	it('names rungs that do not rise to full level, and bands out of order', () => {
		const d = ready();
		d.ladder.rungs_db = parseRungs('-12, -6, -3');
		expect(localErrors(d, set)['ladder.rungs_db']).toEqual(['The last level is full level, 0 dB.']);
		d.ladder.rungs_db = parseRungs('-6 -9 0');
		expect(localErrors(d, set)['ladder.rungs_db']).toEqual(['The levels rise from one to the next.']);
		d.ladder.rungs_db = [-6, 0];
		d.tolerances.envelope_alarm_frac = 0.6;
		expect(localErrors(d, set)['tolerances.envelope_alarm_frac']).toEqual(['The alarm band is at most the abort band.']);
	});

	it("starts from the protocol's defaults: 1 point out of the envelope and a first drive bound of 2", () => {
		const d = defaultMtwrSetup();
		expect(d.tolerances.envelope_points_out).toBe(1);
		expect(d.limits.first_drive_ratio).toBe(2);
	});

	it('names an abort band over 1 and more than 64 samples out', () => {
		const d = ready();
		d.tolerances.envelope_abort_frac = 1.5;
		d.tolerances.envelope_points_out = 65;
		const e = localErrors(d, set);
		expect(e['tolerances.envelope_abort_frac']).toEqual(["The abort band is above 0 and at most 1 of the reference's peak."]);
		expect(e['tolerances.envelope_points_out']).toEqual(['Samples out in a row run from 1 to 64.']);
		d.tolerances.envelope_abort_frac = 1;
		d.tolerances.envelope_points_out = 64;
		expect(localErrors(d, set)['tolerances.envelope_abort_frac']).toBeUndefined();
		expect(localErrors(d, set)['tolerances.envelope_points_out']).toBeUndefined();
	});

	it('names a rise over 120 dB and a first drive bound over 10, and takes 120 dB and 10', () => {
		const d = ready();
		d.limits.max_peak_rise_db = 121;
		d.limits.max_line_rise_db = 1000;
		d.limits.first_drive_ratio = 10.5;
		const e = localErrors(d, set);
		expect(e['limits.max_peak_rise_db']).toEqual(['A rise a play is at most 120 dB.']);
		expect(e['limits.max_line_rise_db']).toEqual(['A rise a play is at most 120 dB.']);
		expect(e['limits.first_drive_ratio']).toEqual(['The first drive bound is at most 10 times the reference.']);
		d.limits.max_peak_rise_db = 120;
		d.limits.max_line_rise_db = 120;
		d.limits.first_drive_ratio = 10;
		const ok = localErrors(d, set);
		expect([ok['limits.max_peak_rise_db'], ok['limits.max_line_rise_db'], ok['limits.first_drive_ratio']]).toEqual([undefined, undefined, undefined]);
	});

	it("takes the unseen drive's limits at 5/20 and 10/25 %, off as null, and names one out of range or an alarm over its stop", () => {
		const d = ready();
		expect([d.limits.unseen_share_alarm_pct, d.limits.unseen_share_stop_pct, d.limits.unseen_peak_alarm_pct, d.limits.unseen_peak_stop_pct]).toEqual([5, 20, 10, 25]);
		d.limits.unseen_peak_stop_pct = null;
		d.limits.unseen_share_alarm_pct = null;
		const off = localErrors(d, set);
		expect([off['limits.unseen_peak_stop_pct'], off['limits.unseen_share_alarm_pct']]).toEqual([undefined, undefined]);
		expect(toMtwrConfig(d, null).limits.unseen_peak_stop_pct).toBeNull();
		d.limits.unseen_share_stop_pct = 0;
		d.limits.unseen_peak_alarm_pct = 101;
		d.limits.unseen_peak_stop_pct = 50;
		d.limits.unseen_share_alarm_pct = 30;
		const e = localErrors(d, set);
		expect(e['limits.unseen_share_stop_pct']).toEqual(["The unseen drive's share limit is above 0 and at most 100 %, or off."]);
		expect(e['limits.unseen_peak_alarm_pct']).toEqual(["The unseen drive's peak limit is above 0 and at most 100 %, or off."]);
		d.limits.unseen_share_stop_pct = 20;
		d.limits.unseen_peak_alarm_pct = 10;
		expect(localErrors(d, set)['limits.unseen_share_alarm_pct']).toEqual(["The unseen drive's share alarm is at most its stop."]);
	});

	it('sends every item of the screen, and reads back to the same draft', () => {
		const d = ready();
		setInputRole(d, 7, 'limit');
		d.inputs[1].peak = 2;
		d.controls[1].gate_pct = 12;
		d.conditioning.highpass_hz = 0.5;
		d.prediction = { judge_reachable: true, peak_velocity: 0.8, displacement_pkpk: 0.05 };
		d.ladder.repeats = { kind: 'count', count: 3, duration_s: 60 };
		const c = toMtwrConfig(d, null);
		expect(c.channels.map((x) => `${x.role}:${x.channel}`)).toEqual(['control:1', 'control:2', 'control:3', 'monitor:6', 'limit:7', 'drive:4', 'drive:5']);
		expect(c.channels.find((x) => x.channel === '7')?.limit).toEqual({ peak: 2, running_rms: null, rms_window_s: 0.1 });
		expect(c.ladder.repeats).toEqual({ kind: 'count', count: 3 });
		expect(c.reference.columns.find((x) => x.column === 'strain_1')?.channel).toBe('6');
		const back = fromMtwrConfig(c);
		expect(toMtwrConfig(back, null)).toEqual(c);
	});

	it("places a service finding on the draft's row, and in its section", () => {
		const d = ready();
		const sent = toMtwrConfig(d, null);
		const ix = sent.channels.findIndex((x) => x.channel === '5');
		const by = mtwrByKey([{ field: `config.channels[${ix}].ceiling_vpk`, reason: 'bad_params', message: 'Too high.' }, { field: 'config.reference.columns[2].channel', reason: 'bad_params', message: 'Not a control.' }, { field: 'config.law.id', reason: 'law_record_too_long', message: 'Too long.' }], sent);
		expect(by).toEqual({ 'drives.1.ceiling_vpk': ['Too high.'], 'reference.columns': ['Not a control.'], 'law.id': ['Too long.'] });
		expect(['drives.1.ceiling_vpk', 'reference.columns', 'fs_hz', 'identification.level_db', 'prediction.judge_reachable', 'limits.law_misses', 'ladder.repeats', 'law.id'].map(mtwrSectionOf)).toEqual(['channels', 'reference', 'reference', 'identification', 'prediction', 'tolerances', 'ladder', 'law']);
	});

	it("refuses a law for the setup's shape, saying which shape", () => {
		const paired = { id: 'paired', name: 'Paired', shapes: ['square', 'more_controls_than_drives'] } as unknown as LawEntry;
		expect(lawRefusal(paired, 3, 2)).toBeNull();
		expect(lawRefusal(paired, 2, 4)).toBe('Not for fewer controls than drives: Paired does not accept that shape.');
	});
});

describe('the prediction hold', () => {
	const held = [
		{ channel: '2', unreachable_pct: 14.2, untrusted_pct: 0 },
		{ channel: '4', unreachable_pct: 22, untrusted_pct: 0 }
	];

	it('waits for a choice on every held control', () => {
		expect(holdAnswers(held, { '2': { choice: 'judge_reachable', gate_pct: 15 } }).problem).toBe('Choose for control 4: judge it against the reachable reference, or widen its gate.');
	});

	it('holds on the unreachable part and the untrusted share together, as the engine does, and takes a widened gate only over that', () => {
		// 1.5 % unreachable on the trusted lines and 13.2 % the identification cannot see: 13.28 % out of reach.
		const c = { channel: '1', unreachable_pct: 1.5, untrusted_pct: 13.2 };
		expect(outOfReachPct(c)).toBeCloseTo(13.285, 3);
		expect(holdAnswers([c], { '1': { choice: 'widen_tolerance', gate_pct: 10 } }).problem).toBe("Control 1's widened gate must be over its 13.3 % out of reach.");
		expect(holdAnswers([c], { '1': { choice: 'widen_tolerance', gate_pct: 14 } }).problem).toBeNull();
		// a gate equal to what is out of reach is not over it, as the engine refuses it
		expect(holdAnswers(held, { '2': { choice: 'judge_reachable', gate_pct: 0 }, '4': { choice: 'widen_tolerance', gate_pct: 22 } }).problem).toBe("Control 4's widened gate must be over its 22 % out of reach.");
		expect(widenedGateMin(c)).toBe(14);
		expect(widenedGateMin({ unreachable_pct: 22, untrusted_pct: 0 })).toBe(23);
	});

	it('sends both choices, a widened gate only when it is over what is out of reach', () => {
		expect(holdAnswers(held, { '2': { choice: 'judge_reachable', gate_pct: 0 }, '4': { choice: 'widen_tolerance', gate_pct: 20 } }).problem).toBe("Control 4's widened gate must be over its 22 % out of reach.");
		expect(holdAnswers(held, { '2': { choice: 'judge_reachable', gate_pct: 0 }, '4': { choice: 'widen_tolerance', gate_pct: 25 } })).toEqual({
			answers: [
				{ channel: '2', choice: 'judge_reachable' },
				{ channel: '4', choice: 'widen_tolerance', gate_pct: 25 }
			],
			problem: null
		});
	});
});

describe('the error grid and the readings', () => {
	const plays = [playRow(0, 0, [30, 12]), playRow(1, 0, [8, 9]), playRow(2, 1, [14, 6]), playRow(3, 1, [7, 5]), playRow(4, 1, [6, 4], 10, 'repeat')];

	it('lays out controls by plays, each cell its number and whether it passed, each rung named once', () => {
		const g = errorGrid(plays, ['1', '2']);
		expect(g.controls).toEqual(['1', '2']);
		expect(g.cells[0].map((c) => c?.text)).toEqual(['30', '8', '14', '7', '6']);
		expect(g.cells[0].map((c) => c?.passed)).toEqual([false, true, false, true, true]);
		expect(g.cells[0][0]?.label).toBe('Control 1, play 1 at -6 dB: over its gate, 30 % rms error');
		expect(g.columns.map((c) => c.firstOfRung)).toEqual([true, false, true, false, true]);
		expect(g.hidden).toBe(0);
	});

	it('shows the latest plays when there are more than fit, and leaves a control not judged empty', () => {
		const g = errorGrid(plays, ['1', '2', '9'], 3);
		expect(g.hidden).toBe(2);
		expect(g.columns.map((c) => c.index)).toEqual([2, 3, 4]);
		expect(g.cells[2]).toEqual([null, null, null]);
	});

	it('sorts the readings by any column, the play breaking ties', () => {
		const r = readingRows(plays);
		expect(sortReadings(r, 'global_rms_error_pct', true).map((x) => x.play)).toEqual([5, 4, 2, 3, 1]);
		expect(sortReadings(r, 'passed', false).map((x) => x.play)).toEqual([2, 4, 5, 1, 3]);
		expect(r[2].max_drive_vpk).toBe(3);
	});

	it('counts each rung\'s plays for the ladder', () => {
		expect(ladderRungs([-6, 0], plays, 1)).toEqual([
			{ db: -6, plays: 2, passed: true, now: false },
			{ db: 0, plays: 2, passed: true, now: true }
		]);
	});

	it("says a rung the run ended on was stopped, not that it is still correcting", () => {
		const r = { db: -9, plays: 1, passed: false, now: true };
		expect(rungVerdict(r, false)).toBe('Correcting');
		expect(rungVerdict(r, true)).toBe('Stopped here');
		expect(rungVerdict({ ...r, plays: 0 }, true)).toBe('Stopped here');
		expect(rungVerdict({ ...r, now: false }, true)).toBe('Not passed');
		expect(rungVerdict({ ...r, now: false, plays: 0 }, true)).toBe('-');
		expect(rungVerdict({ ...r, passed: true }, true)).toBe('Passed');
	});
});

describe('the end and the verbs', () => {
	it('says what stopped the run, naming the channel and where in the record', () => {
		expect(endWords({ outcome: 'aborted', trip: { kind: 'limit_peak', channel: '7', value: 2.16, bound: 2, at_frame: 8192, reason: null }, message: '' } as never, 4096)).toBe('Aborted by a Protection. Limit channel 7 went over its peak bound: 2.16 against 2, 2 s into the record.');
	});

	const ctx = (run: Partial<MimoTwrState> | null, extra: Partial<MtwrVerbContext> = {}): MtwrVerbContext => ({
		connected: true,
		controller: true,
		run: run ? ({ state: 'running', phase: 'waiting', mode: 'auto', rung: 0, levels_db: [-6, 0], last_play: null, plays: { done: 0, at_rung: 0, of_rung: 8, repeats: 0, of_repeats: 1 }, ...run } as MtwrVerbContext['run']) : null,
		setup: 'applied',
		setupErrors: 0,
		busy: null,
		pending: null,
		holdProblem: null,
		...extra
	});

	it('names a structure in the service\'s waits as Configure does', () => {
		const message = 'The simulator\'s structure "twr-big" plays at 8192 Hz; the run asks 4096 Hz.';
		expect(servedWaits([{ reason: 'arm_refused', message }], { 'twr-big': 'Linear, Large' })[0]).toMatch(/^The simulator's structure "Linear, Large" plays at 8192 Hz/);
	});

	it('says at once which rate the structures play at and where the rate is changed, each structure by the one name', () => {
		const structures = [{ name: 'twr-linear-4x4', inputs: 4, drives: 4, rate_hz: 8192 }, { name: 'twr-tall-6x3', inputs: 6, drives: 3, rate_hz: 8192 }];
		const words = { 'twr-linear-4x4': 'Linear, 4 inputs by 4 drives', 'twr-tall-6x3': 'Linear, 6 inputs by 3 drives' };
		const seat = { structures, inputs: 4, drives: 4, fsHz: 4096, seeded: true };
		const message = "MIMO TWR on the simulator plays one of its structures; choose one with the station's simulator models (twr-linear-4x4, twr-tall-6x3). Of these, none of them has 4 inputs and 4 drives at 4096 Hz, so this setup cannot run on the simulator as it is.";
		const [choose, rate, ...rest] = servedWaits([{ reason: 'structure_not_chosen', message }], words, seat);
		expect(rest).toEqual([]);
		expect(choose).toBe('Choose the simulated structure MIMO TWR is played on, under Configure. This table fits "Linear, 4 inputs by 4 drives".');
		expect(rate).toMatch(/^The structures of this size play at 8192 Hz only, and the reference is at 4096 Hz\. .*Specify.*new revision.*seed/);
		expect(servedWaits([{ reason: 'structure_not_chosen', message }], words, { ...seat, seeded: false })[1]).toMatch(/Reference & Conditioning/);
		// one chosen: its rate, and no advice to choose another, since every one plays at that rate
		const chosen = servedWaits([{ reason: 'arm_refused', message: 'The simulator\'s structure "twr-linear-4x4" plays at 8192 Hz; the run asks 4096 Hz.' }], words, seat)[0];
		expect(chosen).toMatch(/^The simulator's structure "Linear, 4 inputs by 4 drives" plays at 8192 Hz; the run asks 4096 Hz\. .*new revision/);
		expect(chosen).not.toMatch(/Choose another structure/);
		// no structure of the table's size: the service's sentence, each by its name
		expect(servedWaits([{ reason: 'structure_not_chosen', message }], words, { ...seat, inputs: 5 })[0]).toMatch(/\("Linear, 4 inputs by 4 drives", "Linear, 6 inputs by 3 drives"\)/);
	});

	it('says every thing the station lacks at once, before Start is pressed', () => {
		const sim = (twr_structure: string | null) => ({ kind: 'sim', simulator: { shock_plant: null, sine_structure: null, twr_structure } }) as never;
		const list = [{ name: 'a', inputs: 4, drives: 4, rate_hz: 8192 }];
		const rows = ['control', 'control', 'drive'].map((role, index) => ({ index, role, enabled: true })) as never;
		expect(stationWaits(sim(null), list, rows, 4096)).toEqual(['Choose the simulated structure MIMO TWR is played on, under Configure.']);
		const both = stationWaits(sim('a'), list, rows, 4096);
		expect(both).toHaveLength(2);
		expect(both[0]).toMatch(/has 4 responses and 4 drives, and the channel table has 2 enabled inputs and 1 drives/);
		expect(both[1]).toMatch(/plays at 8192 Hz, and the reference is at 4096 Hz/);
		expect(stationWaits({ kind: 'ni', devices: [] } as never, list, rows, 4096)).toEqual([]);
		expect(mtwrBarActions(ctx({ state: 'configured' }, { stationWaits: both })).start).toEqual({ visible: true, enabled: false, reason: '2 things hold Start, each listed with what to do.' });
		expect(mtwrBarActions(ctx({ state: 'configured' }, { stationWaits: both.slice(1) })).start.reason).toBe(both[1]);
		const all = ctx({ state: 'configured' }, { setup: 'changed', tableRestored: true, limitsWait: 'Type a measured-level abort.', stationWaits: both });
		expect(mtwrStartWaits(all)).toEqual([TABLE_RESTORED_WAIT, 'The setup changed since it was applied. Apply it first.', 'Type a measured-level abort.', ...both]);
		expect(mtwrBarActions(all).start.reason).toBe('5 things hold Start, each listed with what to do.');
		expect(mtwrBarActions(all).arm.reason).toBe('5 things hold Arm, each listed with what to do.');
		// a changed setup can still be applied
		expect(mtwrBarActions(all).apply.enabled).toBe(true);
		expect(mtwrBarActions(ctx({ state: 'configured' })).start.enabled).toBe(true);
	});

	it('is a setup to apply again once the station\'s structure changed, as the service asks', () => {
		const text = ['mimotwr/mtwrStore', 'mimoshock/msStore', 'mimosine/msineStore', 'mimomixed/mmixStore'].map((f) => readFileSync(fileURLToPath(new URL('../' + f + '.svelte.ts', import.meta.url)), 'utf8'));
		for (const store of text) expect(store).toContain('canonical({ config: this.wire, model: this.stationModel })');
	});

	it('offers New Run while held, and Resolve only once every held control is answered', () => {
		const held = ctx({ state: 'held', phase: 'prediction_hold' }, { holdProblem: 'Choose for control 2.' });
		expect(mtwrBarActions(held).reset.enabled).toBe(true);
		expect(mtwrOwnActions(held).resolve).toEqual({ visible: true, enabled: false, reason: 'Choose for control 2.' });
		expect(mtwrOwnActions({ ...held, holdProblem: null }).resolve.enabled).toBe(true);
	});

	it("offers the unseen drive's hold its choices in its own phase only, and says a reading in short words", () => {
		const held = ctx({ state: 'held', phase: 'unseen_drive_hold', mode: 'manual' });
		expect(isUnseenDriveHold(held.run)).toBe(true);
		expect(mtwrOwnActions(held).unseen).toEqual({ visible: true, enabled: true, reason: null });
		expect(mtwrOwnActions(held).resolve.visible).toBe(false);
		expect(mtwrOwnActions({ ...held, controller: false }).unseen.enabled).toBe(false);
		expect(mtwrOwnActions(ctx({ state: 'held', phase: 'prediction_hold' })).unseen.visible).toBe(false);
		expect(mtwrBarActions(held).reset.enabled).toBe(true);
		expect(unseenWords({ share_pct: 12.5, peak_v: [0.1, 2.6], peak_pct: [1, 26] })).toBe('12.5 % of the energy, peak 26 % of a ceiling');
		expect(unseenWords(null)).toBe('');
	});

	it('offers the manual verbs between plays only, and the rungs within the ladder', () => {
		const manual = ctx({ mode: 'manual', phase: 'waiting', rung: 0 });
		const own = mtwrOwnActions(manual);
		expect(own.iterate.enabled).toBe(true);
		expect(own.play.reason).toBe('This level has not passed: play a correction first.');
		expect(own.rung_down.reason).toBe('Already at the first level.');
		// Up only once the rung in force has passed, as the service's ladder allows.
		expect(own.rung_up.reason).toBe('This level has not passed: the ladder goes up after a pass.');
		expect(own.rung_to.enabled).toBe(true);
		expect(mtwrOwnActions(ctx({ mode: 'manual', phase: 'playing' })).iterate.reason).toBe('A play is in flight.');
		expect(mtwrOwnActions(ctx({ mode: 'auto' })).iterate.visible).toBe(false);
	});

	it('offers a rung up after a pass, a rung down at any rung over the first, and no rung move in auto or review', () => {
		const passed = { verdict: { passed: true, global_rms_error_pct: 4, controls: [] } } as unknown as NonNullable<MtwrVerbContext['run']>['last_play'];
		const after = mtwrOwnActions(ctx({ mode: 'manual', phase: 'holding', rung: 0, last_play: passed, plays: { done: 2, at_rung: 2, of_rung: 8, repeats: 0, of_repeats: 1 } }));
		expect(after.rung_up.enabled).toBe(true);
		// Moved to a rung and nothing played there yet: the last pass was at another rung.
		const moved = mtwrOwnActions(ctx({ mode: 'manual', phase: 'waiting', rung: 1, levels_db: [-12, -6, 0], last_play: passed, plays: { done: 2, at_rung: 0, of_rung: 8, repeats: 0, of_repeats: 1 } }));
		expect(moved.rung_up.enabled).toBe(false);
		expect(moved.rung_down.enabled).toBe(true);
		expect(moved.rung_to.enabled).toBe(true);
		expect(mtwrOwnActions(ctx({ mode: 'manual', state: 'review', phase: 'awaiting_review' })).rung_down.visible).toBe(false);
		expect(mtwrOwnActions(ctx({ mode: 'auto', phase: 'holding' })).rung_to.visible).toBe(false);
		expect(mtwrOwnActions(ctx({ mode: 'manual', phase: 'iterating', rung: 1 })).rung_down.reason).toBe('A play is in flight.');
	});

	it("says an envelope trip's worst excursion beside the sample that tripped", () => {
		const trip = { kind: 'envelope', channel: '1', value: 0.6, bound: 0.5, at_frame: 4096, worst: { channel: '2', value: 0.9, bound: 0.5, at_frame: 4915 } };
		expect(endWords({ outcome: 'aborted', trip, message: '' } as never, 4096)).toBe("Aborted by a Protection. Control 1 left its envelope's abort band: 0.6 against 0.5, 1 s into the record; the play's worst was 0.9 against 0.5, 1.8 times the band, on control 2, 1.2 s into the record.");
		// A trip with no worst reads as before.
		expect(endWords({ outcome: 'aborted', trip: { ...trip, worst: undefined }, message: '' } as never, 4096)).toBe("Aborted by a Protection. Control 1 left its envelope's abort band: 0.6 against 0.5, 1 s into the record.");
	});

	it("gives the prediction's three numbers for each control: untrusted, unreachable on trusted lines, and the total", () => {
		const c = { channel: '4', unreachable_pct: 49.83, untrusted_pct: 6.1, unreachable_total_pct: 50.2, gate_pct: 10, held: true, peak_velocity: null, displacement_pkpk: null, note: null };
		expect(predictionCells(c)).toEqual({ untrusted: '6.1 %', unreachable: '49.8 %', total: '50.2 %' });
	});

	it("says each control's place against its gate, and the hold's answer once given", () => {
		const c = { channel: '4', unreachable_pct: 84, untrusted_pct: 0, unreachable_total_pct: 84, gate_pct: 10, held: true, peak_velocity: null, displacement_pkpk: null, note: null };
		expect(gateWords(c)).toEqual({ over: true, words: 'Over: held' });
		expect(gateWords({ ...c, held: false, choice: 'judge_reachable' })).toEqual({ over: false, words: 'Over its gate: judged on the reachable reference' });
		expect(gateWords({ ...c, held: false, unreachable_pct: 2, choice: 'judge_reachable' })).toEqual({ over: false, words: 'Judged on the reachable reference' });
		expect(gateWords({ ...c, held: false, gate_pct: 94, choice: 'widen_tolerance' })).toEqual({ over: false, words: 'Gate widened to 94 %' });
		expect(gateWords({ ...c, held: false, unreachable_pct: 2 })).toEqual({ over: false, words: 'Within' });
	});

	it('places a control against its gate by what is out of reach, the two parts together', () => {
		const c = { channel: '1', unreachable_pct: 2, untrusted_pct: 9.9, unreachable_total_pct: 10.1, gate_pct: 10, held: false, peak_velocity: null, displacement_pkpk: null, note: null };
		expect(gateWords(c)).toEqual({ over: true, words: 'Over: answered' });
		expect(holdWords({ held: true, controls: [{ ...c, held: true }] } as never)).toBe('Part of the reference is out of reach at control 1, 10.1 % against a gate of 10 %. Choose for each: judge it against the part the drives can reach (said on the record), or widen its gate over that part.');
	});
});
