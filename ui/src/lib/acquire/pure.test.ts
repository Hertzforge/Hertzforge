/** The pure parts of Acquire & Control: setup conversion, run bar rules, table helpers, words. */
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import type { ChannelRow, NiDevice, RandomState, RefusalReason } from '$lib/protocol/types';
import { primaryAction, runActions, type RunContext } from './actions';
import { byField, defaultSetup, fromConfig, holdWords, itemKey, localErrors, scheduleWords, toConfig } from './setup';
import { bindUnbound, newRow, rowFindings, tableChanges } from './table';
import { clock, db, levelReadout, outcomeTone, overloadNote, RANGE_MEANING, refusalTitle, stationWords, toRefusal, tripFacts } from './words';

function state(over: Partial<RandomState>): RandomState {
	return {
		run_id: 'r-0001',
		state: 'configured',
		phase: 'idle',
		title: 'T',
		source: 'SIM',
		station: { kind: 'sim', class: 'sim', devices: [] },
		grid: null,
		clock: null,
		mode: 'auto',
		levels_db: [-6, 0],
		level_db: null,
		full_level_s: 10,
		elapsed_s: null,
		at_level_s: null,
		remaining_at_level_s: null,
		alarm: false,
		feasibility: null,
		end: null,
		...over
	};
}

const ctx = (over: Partial<RunContext>): RunContext => ({
	connected: true,
	role: 'controller',
	run: null,
	setup: 'none',
	setupErrors: 0,
	busy: null,
	pending: null,
	...over
});

describe('setup', () => {
	it('sends anchors and slopes as the protocol has them, with row bands only where set', () => {
		const d = defaultSetup();
		d.breakpoints[2].alarm_db = [2, 2];
		const c = toConfig(d);
		expect(c.profile.breakpoints[0]).toEqual({ freq_hz: 20, psd_g2_hz: 0.01 });
		expect(c.profile.breakpoints[1]).toEqual({ freq_hz: 80, slope_db_oct: 3 });
		expect(c.profile.breakpoints[2]).toEqual({ freq_hz: 350, psd_g2_hz: 0.04, alarm_db: [2, 2] });
		// The last level holds for full_level_s and carries no dwell.
		expect(c.schedule.levels.at(-1)).toEqual({ db: 0 });
		expect(c.schedule.levels[0]).toEqual({ db: -12, dwell_s: 30 });
		expect(c.feasibility).toBeNull();
		expect(c.control?.shutdown_ramp_s).toBe(3);
		expect(c.control?.level_ramp_s).toBe(3);
		expect(toConfig(fromConfig(c))).toEqual(c);
	});

	it('keeps the law\'s trust gate through a load and a save', () => {
		const c = toConfig(defaultSetup());
		expect(c.control?.trust_coherence).toBe(0.5);
		expect(c.control?.trust_h_floor_frac).toBe(0);
		c.control = { ...c.control, trust_coherence: 0.3, trust_h_floor_frac: 0.01 };
		const back = toConfig(fromConfig(c));
		expect(back.control?.trust_coherence).toBe(0.3);
		expect(back.control?.trust_h_floor_frac).toBe(0.01);
		const d = defaultSetup();
		d.control.trust_h_floor_frac = NaN;
		expect(localErrors(d)['control.trust_h_floor_frac']).toEqual(['Enter a number.']);
	});

	it('locates every finding the way the editor keys its fields', () => {
		expect(itemKey({ reason: 'frequency_not_ascending', message: '', row: 2 })).toBe('profile.breakpoints.2.freq_hz');
		expect(itemKey({ reason: 'first_row_not_anchor', message: '', row: 0 })).toBe('profile.breakpoints.0.kind');
		expect(itemKey({ reason: 'out_of_range', message: '', field: 'control.damping' })).toBe('control.damping');
		expect(itemKey({ reason: 'zero_sensitivity', message: '', channel: 3 })).toBeNull();
		expect(itemKey({ reason: 'weight_negative', message: '', field: 'control.weights[1].weight' })).toBe('control.weights');
		expect(itemKey({ reason: 'limit_on_control_channel', message: '', channel: 1 })).toBe('limits');
		expect(byField([{ reason: 'dwell_missing', message: 'm', field: 'schedule.levels.0' }])).toEqual({ 'schedule.levels.0': ['m'] });
	});

	it('names a field holding no number, and an unreadable shaker record', () => {
		const d = defaultSetup();
		d.acquisition.n_avg = 2.5;
		d.feasibility.enabled = true;
		d.feasibility.shaker_text = 'not json';
		const e = localErrors(d);
		expect(e['acquisition.n_avg']).toEqual(['Enter a whole number.']);
		expect(e['feasibility.shaker']?.[0]).toMatch(/does not read/);
		// A new setup asks for one thing: the drive ceiling, which no station knows.
		expect(Object.keys(localErrors(defaultSetup()))).toEqual(['control.drive_ceiling_vrms']);
	});
});

describe('run bar', () => {
	it('offers the next step and says why anything else waits', () => {
		expect(primaryAction(ctx({}))).toBe('apply');
		expect(primaryAction(ctx({ run: state({}), setup: 'applied' }))).toBe('start');
		expect(primaryAction(ctx({ run: state({ state: 'blocked', phase: 'feasibility_blocked' }), setup: 'applied' }))).toBe('override');
		expect(primaryAction(ctx({ run: state({ state: 'review', phase: 'awaiting_review' }) }))).toBe('proceed');
		expect(primaryAction(ctx({ run: state({ state: 'running', phase: 'engaged' }) }))).toBeNull();
		expect(primaryAction(ctx({ run: state({ state: 'finished', phase: 'stopped' }), setup: 'applied' }))).toBe('reset');
		expect(primaryAction(ctx({ run: state({ state: 'finished', phase: 'stopped' }), setup: 'changed' }))).toBe('apply');

		const a = runActions(ctx({ setupErrors: 2 }));
		expect(a.apply).toEqual({ visible: true, enabled: false, reason: 'Fix the 2 errors in the setup first.' });
		expect(runActions(ctx({ pending: 'Apply the channel table edits, or discard them, first.' })).apply.reason).toMatch(/channel table/);
		expect(runActions(ctx({ run: state({}), setup: 'changed' })).start.reason).toMatch(/changed since it was applied/);
		expect(runActions(ctx({ connected: false, run: state({}) })).start.reason).toBe('The control service is not connected.');
	});

	it('lets an observer stop and abort, and nothing else', () => {
		const running = runActions(ctx({ role: 'observer', run: state({ state: 'running', phase: 'engaged', mode: 'manual' }), busy: 'Level Up' }));
		expect(running.stop.enabled).toBe(true);
		expect(running.abort.enabled).toBe(true);
		expect(running.level.reason).toBe('Take control to change the level.');
		expect(running.mode.enabled).toBe(false);
		expect(running.apply.visible).toBe(false);
		const stopping = runActions(ctx({ run: state({ state: 'stopping', phase: 'ramping_down' }) }));
		expect(stopping.stop.enabled).toBe(false);
		expect(stopping.abort.enabled).toBe(true);
		const idle = runActions(ctx({ run: state({}) }));
		expect(idle.abort.visible).toBe(false);
	});

	it('steps the level only on the manual ladder while driving', () => {
		const auto = runActions(ctx({ run: state({ state: 'running', phase: 'engaged', mode: 'auto' }) }));
		expect(auto.level.reason).toMatch(/manual/);
		const sysid = runActions(ctx({ run: state({ state: 'running', phase: 'sysid', mode: 'manual' }) }));
		expect(sysid.level.reason).toMatch(/once the run is driving/);
		const manual = runActions(ctx({ run: state({ state: 'running', phase: 'full_level', mode: 'manual' }) }));
		expect(manual.level.enabled).toBe(true);
	});
});

describe('channel table', () => {
	const devices: NiDevice[] = [
		{ id: 'c1', product: 'chassis', serial: '', simulated: true, parent: null, slot: null, timing_family: 'c1', inputs: [], outputs: [] },
		{ id: 'c1m1', product: 'in', serial: '', simulated: true, parent: 'c1', slot: 1, timing_family: 'c1', inputs: [{ id: 'ai0', label: 'ai0' }, { id: 'ai1', label: 'ai1' }], outputs: [] },
		{ id: 'c1m2', product: 'out', serial: '', simulated: true, parent: 'c1', slot: 2, timing_family: 'c1', inputs: [], outputs: [{ id: 'ao0', label: 'ao0' }] }
	];

	it('makes new rows with IEPE off and binds unbound rows to free channels by direction', () => {
		const rows: ChannelRow[] = [newRow(1, 'control'), newRow(2, 'drive'), newRow(3, 'monitor'), newRow(4, 'monitor')];
		rows[2].physical = { device: 'c1m1', channel: 'ai0' };
		expect(rows.every((r) => r.interface === 'single_ended' && r.iepe_bias_v === null)).toBe(true);
		const { rows: out, bound } = bindUnbound(rows, devices, ['c1m1', 'c1m2']);
		expect(bound).toBe(2);
		expect(out[0].physical).toEqual({ device: 'c1m1', channel: 'ai1' });
		expect(out[1].physical).toEqual({ device: 'c1m2', channel: 'ao0' });
		expect(out[3].physical).toBeNull();
	});

	it('puts each finding on its row and cell, and says what changed between revisions', () => {
		const f = rowFindings({
			errors: [{ reason: 'channel_unbound', message: 'unbound', channel: 1 }, { reason: 'no_channel_enabled', message: 'none', channel: null }],
			warnings: [{ reason: 'bias_on_single_ended', message: 'bias', channel: 1 }]
		});
		expect(f.rows.get(1)?.map((x) => [x.level, x.cell])).toEqual([
			['error', 'physical'],
			['warning', 'interface']
		]);
		expect(f.table.map((x) => x.reason)).toEqual(['no_channel_enabled']);

		const before = [newRow(1, 'control'), newRow(2, 'drive')];
		const after = [{ ...newRow(1, 'control'), sensitivity_mv_per_eu: 10, abort: { accel_g: 30, velocity_ips: null, displacement_mil: null } }, newRow(3, 'monitor')];
		expect(tableChanges(before, after)).toEqual(['Channel 1: sensitivity, measured-level abort changed.', 'Channel 3 added (Monitor).', 'Channel 2 removed (Drive).']);
	});
});

describe('words', () => {
	it('shows the last level in force once a run has ended, never the stop ramp\'s tail', () => {
		// While the run lives: the level the drive is at, against the level commanded.
		expect(levelReadout(-6.2, -6, null)).toEqual({ level: -6.2, commanded: -6, ended: false });
		// Ended: the last frame holds the ramp's tail (-248.8 dB); the readout shows the end's level.
		expect(levelReadout(-248.8, -248.8, { level_db: 0 })).toEqual({ level: 0, commanded: null, ended: true });
		// Ended before it drove: no level at all.
		expect(levelReadout(-120, -120, { level_db: null })).toEqual({ level: null, commanded: null, ended: true });
	});

	it('says Overload only while an input is in it; otherwise the word is only defined', () => {
		expect(overloadNote([])).toBeNull();
		expect(overloadNote([3])).toBe('Overload: channel 3 reached the top of its range during this run (90 % of it in the run, or 98 % at the station).');
		expect(overloadNote([1, 3])).toMatch(/^Overload: channels 1, 3 reached the top of their range/);
		expect(RANGE_MEANING).toMatch(/^OK, or Overload once the input reaches the top of its range/);
	});

	it('gives every refusal reason a heading, and keeps the service message verbatim', () => {
		const reasons: RefusalReason[] = [
			'bad_params', 'not_controller', 'controller_held', 'run_active', 'not_configured', 'run_finished', 'wrong_state',
			'manual_mode_required', 'not_a_rung', 'feasibility_exceeded', 'override_not_needed', 'arm_refused',
			'ni_driver_unavailable', 'no_ni_devices', 'scan_failed', 'devices_absent', 'mixed_simulated_and_real',
			'mixed_timing_families', 'not_enough_channels', 'hardware_busy', 'stale_revision', 'table_invalid',
			'config_invalid', 'shaker_record_invalid', 'shutting_down'
		];
		for (const r of reasons) expect(refusalTitle(r)).not.toBe('Not Done');
		const r = toRefusal('Use Station', new RequestError('refused', 'Selected device not present: cDAQ2.', 'station.select', 'devices_absent', { missing: ['cDAQ2'], found: ['cDAQ1'] }));
		expect(r.title).toBe('Devices Not Found');
		expect(r.message).toBe('Selected device not present: cDAQ2.');
		expect(r.facts).toEqual(['Missing: cDAQ2', 'Found: cDAQ1']);
		expect(toRefusal('Arm', new RequestError('timeout', 'random.arm got no response within 10 s.', 'random.arm')).title).toBe('No Answer in Time');
		expect(toRefusal('Arm', new RequestError('timeout', 'random.arm got no response within 10 s.', 'random.arm')).message).toBe('The service did not answer within 10 s. It may still be at work on it: look at the state shown before you try again.');
	});

	it('shows a trip by its axis and facts, and every outcome but two as an abort', () => {
		const facts = tripFacts({ kind: 'kinematic', channel: 2, axis: 'displacement', value: 41.2, limit: 40, at_level_db: 0, at_loop: 99 });
		expect(facts.slice(0, 4)).toEqual([
			{ label: 'Axis', value: 'Displacement' },
			{ label: 'Channel', value: '2' },
			{ label: 'Value', value: '41.2 mil' },
			{ label: 'Limit', value: '40 mil' }
		]);
		expect(tripFacts({ kind: 'law_fault', reason: 'over_budget', consecutive: 3, at_level_db: -6, at_loop: 14 })).toEqual([
			{ label: 'Loops in a row', value: '3' },
			{ label: 'Last problem', value: 'The control law took longer than its time budget' },
			{ label: 'At level', value: '-6.0 dB' },
			{ label: 'At loop', value: '14' }
		]);
		expect(outcomeTone('completed')).toBe('pass');
		expect(outcomeTone('operator_stop')).toBe('info');
		expect(outcomeTone('reset')).toBe('info');
		expect(outcomeTone('cleared')).toBe('info');
		for (const o of ['operator_abort', 'safe_stop', 'aborted', 'held', 'fault', 'law_fault'] as const) expect(outcomeTone(o)).toBe('fail');
		expect(db(-6)).toBe('-6.0 dB');
		expect(db(0)).toBe('0.0 dB');
		expect(db(3.04)).toBe('+3.0 dB');
		expect(clock(42)).toBe('42.0 s');
		expect(clock(725)).toBe('12:05');
	});
});

describe('stationWords', () => {
	it('names the simulator as such, and hardware as hardware', () => {
		expect(stationWords({ source: 'SIM', cls: 'sim' })).toEqual({ text: 'Simulator', sim: true });
		expect(stationWords({ source: 'HARDWARE', cls: 'ni_simulated' })).toEqual({ text: 'NI simulated device', sim: true });
		expect(stationWords({ source: 'HARDWARE', cls: 'ni_real' })).toEqual({ text: 'NI hardware', sim: false });
		expect(stationWords(null)).toBeNull();
	});

	it('names a DT9837A by its class: the emulator is simulated, a card is hardware', () => {
		expect(stationWords({ source: 'SIM', cls: 'dt9837_emulated' })).toEqual({ text: 'DT9837A emulator', sim: true });
		expect(stationWords({ source: 'HARDWARE', cls: 'dt9837_real' })).toEqual({ text: 'DT9837A hardware', sim: false });
		expect(stationWords({ source: 'SIM', cls: 'lanxi_emulated' })).toEqual({ text: 'LAN-XI emulator', sim: true });
		expect(stationWords({ source: 'HARDWARE', cls: 'lanxi_real' })).toEqual({ text: 'LAN-XI hardware, experimental', sim: false });
	});
});

describe('nothingMissing', () => {
	it('says a summary is clear only where no tab has a warning', async () => {
		const { nothingMissing } = await import('./words');
		expect(nothingMissing([{ label: 'Channels', warnings: 0 }])).toBe('Nothing is missing.');
		expect(nothingMissing([{ label: 'Channels', warnings: 1 }, { label: 'Limits', warnings: 2 }])).toBe('Nothing is missing; 3 warnings to read on Channels and Limits.');
	});
});

describe('readyNote', () => {
	it('says nothing is missing, and names the tabs that hold warnings', async () => {
		const { readyNote } = await import('./words');
		expect(readyNote([{ label: 'Channels', warnings: 0 }])).toBe('Nothing is missing. Proceed to Run applies the setup.');
		expect(readyNote([{ label: 'Channels', warnings: 1 }, { label: 'Test', warnings: 0 }])).toBe('Nothing is missing; 1 warning to read on Channels. Proceed to Run applies the setup.');
		expect(readyNote([{ label: 'Profile', warnings: 2 }, { label: 'Test', warnings: 1 }, { label: 'Limits', warnings: 1 }])).toBe('Nothing is missing; 4 warnings to read on Profile, Test and Limits. Proceed to Run applies the setup.');
	});
});

describe('what a level holds for', () => {
	it('is words in a manual ladder that cannot be handed to automatic, and a typed time anywhere else', () => {
		// the run holds each level until it is stepped and the last until it is stopped
		expect(holdWords('manual', true, false)).toBe('until stepped');
		expect(holdWords('manual', true, true)).toBe('until stopped');
		// handed back to automatic during the run, the times apply from then on
		expect(holdWords('manual', false, false)).toBeNull();
		expect(holdWords('manual', false, true)).toBeNull();
		expect(holdWords('auto', true, false)).toBeNull();
		expect(holdWords('auto', true, true)).toBeNull();
	});

	it('says a run goes on until stopped only where nothing else ends it', () => {
		// a set time: the run ends by itself
		for (const fixed of [true, false]) {
			expect(scheduleWords('auto', fixed, 60)).toContain('holds full level for its time, and ends complete');
			expect(scheduleWords('auto', fixed, 60)).not.toContain('stop');
		}
		// none: with the fixed ladder there is no end, and elsewhere the service refuses the schedule
		expect(scheduleWords('auto', true, 0)).toContain('holds full level until you stop it: the time at full level is 0');
		expect(scheduleWords('auto', false, 0)).toContain('cannot start');
		// by hand
		expect(scheduleWords('manual', true, 60)).toContain('until stopped');
		expect(scheduleWords('manual', false, 60)).toContain('after its time at full level');
		expect(scheduleWords('manual', false, 60)).not.toContain('until stopped');
		expect(scheduleWords('manual', false, 0)).toContain('give it a time');
		// a field left empty is not a time of 0
		expect(scheduleWords('auto', true, NaN)).not.toContain('is 0');
	});
});
