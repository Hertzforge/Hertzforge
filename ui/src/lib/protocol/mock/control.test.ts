/**
 * The mock control service's hardware and Random methods, through the real client and codec:
 * what the shell's Acquire & Control workspace will be built against.
 */
import { describe, expect, it } from 'vitest';
import { RequestError, ServiceClient } from '../client.svelte';
import type {
	ChannelRow,
	ChannelTable,
	ChannelsSetResult,
	LogEntry,
	RandomConfig,
	RandomConfigResult,
	RandomConfigureResult,
	RandomDryRunResult,
	RandomLive,
	RandomState,
	SessionChanged,
	SessionClaimResult,
	SessionState,
	StationList
} from '../types';
import { createControlServer, type ControlServerOptions } from './control';
import { dt9837StationOf, lanxiStationOf, niStationOf } from '../types';
import { mockSocketFactory, type MockServer } from './socket';

const until = async (cond: () => boolean, ms = 5000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error('timed out waiting');
		await new Promise((r) => setTimeout(r, 5));
	}
};

function connect(server: MockServer) {
	const c = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
	c.connect();
	return c;
}

async function refusal(p: Promise<unknown>): Promise<RequestError> {
	const err = await p.then(
		() => null,
		(e: unknown) => e
	);
	expect(err).toBeInstanceOf(RequestError);
	return err as RequestError;
}

/** A short schedule so a run finishes in a second or two at the test speed. */
function config(overrides: Partial<RandomConfig> = {}): RandomConfig {
	return {
		title: 'Qualification Random',
		profile: {
			breakpoints: [
				{ freq_hz: 20, psd_g2_hz: 0.01 },
				{ freq_hz: 80, psd_g2_hz: 0.04 },
				{ freq_hz: 350, psd_g2_hz: 0.04 },
				{ freq_hz: 2000, psd_g2_hz: 0.007 }
			],
			alarm_db: [3, 3],
			abort_db: [6, 6]
		},
		acquisition: { fs_hz: 8192, n_pts: 1024, n_avg: 2 },
		schedule: { mode: 'auto', levels: [{ db: -6, dwell_s: 1 }, { db: 0 }], full_level_s: 2 },
		...overrides
	};
}

/** A server, a controlling client, and everything it is sent. */
async function setup(options: ControlServerOptions = {}) {
	const server = createControlServer({ speed: 10, ...options });
	const c = connect(server);
	const states: RandomState[] = [];
	const lives: RandomLive[] = [];
	const logs: LogEntry[] = [];
	c.on('random.state', (d) => states.push(d as unknown as RandomState));
	c.on('random.live', (d) => lives.push(d as unknown as RandomLive));
	c.on('random.log', (d) => {
		const event = d as unknown as { run_id: string; entries: LogEntry[] };
		expect(event.run_id).toMatch(/^r-/);
		logs.push(...event.entries);
	});
	await c.whenOpen();
	const claim = await c.request<SessionClaimResult>('session.claim', { name: 'Shell on bench-pc' });
	return { server, c, states, lives, logs, claim };
}

describe('controller and observers', () => {
	it('one client controls, the others observe and are refused by name', async () => {
		const { server, c, claim } = await setup();
		expect(claim).toMatchObject({ role: 'controller', resumed: false, heartbeat_s: 5, timeout_s: 30 });
		const other = connect(server);
		const changes: SessionChanged[] = [];
		other.on('session.changed', (d) => changes.push(d as unknown as SessionChanged));
		await other.whenOpen();
		expect(await other.request<SessionState>('session.state')).toMatchObject({ role: 'observer', controller: { name: 'Shell on bench-pc', present: true } });
		const held = await refusal(other.request('session.claim'));
		expect([held.code, held.reason, held.detail]).toEqual(['refused', 'controller_held', { holder: 'Shell on bench-pc' }]);
		const e = await refusal(other.request('station.select', { kind: 'sim' }));
		expect([e.reason, e.detail?.holder]).toEqual(['not_controller', 'Shell on bench-pc']);
		// reading needs no control
		expect((await other.request<ChannelTable>('channels.get')).revision).toBe(1);
		await c.request('session.release');
		await until(() => changes.some((s) => s.controller === null));
		expect((await other.request<SessionClaimResult>('session.claim')).role).toBe('controller');
		// each connection's copy says whether it holds control
		await until(() => changes.some((s) => s.role === 'controller'));
		expect(changes.filter((s) => s.controller === null).every((s) => s.role === 'observer')).toBe(true);
		c.close();
		other.close();
	});

	it("the holder's lease moves the seat to a new connection while the old one is still present", async () => {
		// A reloaded page: its new connection claims before the old one is seen to go.
		const { server, c, claim } = await setup();
		const again = connect(server);
		await again.whenOpen();
		const wrong = await refusal(again.request('session.claim', { lease: 'L-999' }));
		expect(wrong.reason).toBe('controller_held');
		const back = await again.request<SessionClaimResult>('session.claim', { lease: claim.lease });
		expect(back).toMatchObject({ role: 'controller', resumed: true, lease: claim.lease });
		const e = await refusal(c.request('station.select', { kind: 'sim' }));
		expect(e.reason).toBe('not_controller');
		c.close();
		again.close();
	});

	it('observers may stop and abort, nothing else', async () => {
		const { server, c, states, logs } = await setup();
		const long = config({ schedule: { mode: 'auto', levels: [{ db: 0 }], full_level_s: 600 }, control: { review_after_sysid: false } });
		await c.request('random.configure', { config: long });
		await c.request('random.start');
		await until(() => states.at(-1)?.phase === 'full_level');
		const observer = connect(server);
		await observer.whenOpen();
		const table = await observer.request<ChannelTable>('channels.get');
		for (const [method, params] of [
			['station.select', { kind: 'sim' }],
			['channels.set', { revision: table.revision, channels: table.channels }],
			['random.configure', { config: long }],
			['random.arm', {}],
			['random.start', {}],
			['random.proceed', {}],
			['random.level', { delta_db: 1 }],
			['random.mode', { mode: 'manual' }],
			['random.reset', {}],
			['random.clear', {}]
		] as const) {
			const e = await refusal(observer.request(method, params));
			expect([method, e.reason, e.detail?.holder]).toEqual([method, 'not_controller', 'Shell on bench-pc']);
		}
		expect(states.at(-1)?.phase).toBe('full_level');

		// the gentler way out: the controlled stop, named in the end message
		const stopping = await observer.request<RandomState>('random.stop');
		expect([stopping.state, stopping.phase]).toEqual(['stopping', 'ramping_down']);
		await until(() => states.at(-1)?.state === 'finished');
		expect(states.at(-1)?.end?.outcome).toBe('operator_stop');
		expect(states.at(-1)?.end?.message).toMatch(/\(observer\)/);

		// and the abort, at once
		await c.request('random.reset');
		await c.request('random.start');
		await until(() => states.at(-1)?.phase === 'full_level');
		const aborted = await observer.request<RandomState>('random.abort');
		expect([aborted.state, aborted.end?.outcome]).toEqual(['finished', 'operator_abort']);
		expect(logs.some((x) => x.text.startsWith('abort requested by') && x.text.endsWith('(observer)'))).toBe(true);
		expect((await observer.request<RandomState>('random.abort')).end?.outcome).toBe('operator_abort');
		c.close();
		observer.close();
	});
});

describe('stations', () => {
	it('lists the simulator and the NI chassis, and never tags driver-simulated devices HARDWARE', async () => {
		const { c } = await setup();
		const list = await c.request<StationList>('station.list');
		expect(list.stations.map((s) => s.kind)).toEqual(['sim', 'ni', 'dt9837', 'lanxi']);
		expect(list.selected).toMatchObject({ kind: 'sim', class: 'sim', source: 'SIM' });
		const ni = niStationOf(list)!;
		expect(ni.devices.map((d) => [d.id, d.parent, d.timing_family, d.simulated])).toEqual([
			['cDAQ1', null, 'cDAQ1', true],
			['cDAQ1Mod1', 'cDAQ1', 'cDAQ1', true],
			['cDAQ1Mod2', 'cDAQ1', 'cDAQ1', true]
		]);
		const { selected } = await c.request<{ selected: StationList['selected'] }>('station.select', { kind: 'ni', devices: ['cDAQ1Mod1', 'cDAQ1Mod2'] });
		expect(selected).toMatchObject({ class: 'ni_simulated', source: 'SIM', inputs: 4, outputs: 4, timing_family: 'cDAQ1' });
		expect((await refusal(c.request('station.select', { kind: 'ni' }))).reason).toBe('bad_params');
		const absent = await refusal(c.request('station.select', { kind: 'ni', devices: ['cDAQ2Mod1'] }));
		expect([absent.reason, absent.detail?.missing]).toEqual(['devices_absent', ['cDAQ2Mod1']]);
		c.close();
	});

	it('names a missing driver, and tags physical devices HARDWARE', async () => {
		const none = await setup({ niInstalled: false });
		const list = await none.c.request<StationList>('station.list');
		expect(niStationOf(list)).toMatchObject({ available: false, unavailable: { reason: 'ni_driver_unavailable' }, devices: [] });
		expect((await refusal(none.c.request('station.select', { kind: 'ni', devices: ['cDAQ1Mod1'] }))).reason).toBe('ni_driver_unavailable');
		none.c.close();

		const real = await setup({ niReal: true });
		const { selected } = await real.c.request<{ selected: StationList['selected'] }>('station.select', { kind: 'ni', devices: ['cDAQ1Mod1', 'cDAQ1Mod2'] });
		expect([selected.class, selected.source]).toEqual(['ni_real', 'HARDWARE']);
		real.c.close();
	});

	it('lists the DT9837A as unavailable without its driver, and refuses selecting it by name', async () => {
		const { c } = await setup();
		const list = await c.request<StationList>('station.list');
		expect(dt9837StationOf(list)).toMatchObject({ experimental: true, available: false, unavailable: { reason: 'dt9837_driver_unavailable' }, devices: [] });
		expect((await refusal(c.request('station.select', { kind: 'dt9837', devices: ['DT9837A-1'] }))).reason).toBe('dt9837_driver_unavailable');
		c.close();
	});

	it('lists the DT9837A emulator only when it is on, and selects it as SIM without an acknowledgment', async () => {
		const { c } = await setup({ dt9837Emulator: true });
		const dt = dt9837StationOf(await c.request<StationList>('station.list'))!;
		expect(dt.devices.map((d) => [d.id, d.simulated, d.experimental])).toEqual([['DT9837A-EMU', true, false]]);
		expect(dt.devices[0].inputs.map((x) => x.id)).toEqual(['DT9837A-EMU/ai0', 'DT9837A-EMU/ai1', 'DT9837A-EMU/ai2', 'DT9837A-EMU/ai3']);
		const { selected } = await c.request<{ selected: StationList['selected'] }>('station.select', { kind: 'dt9837', devices: ['DT9837A-EMU'] });
		expect(selected).toMatchObject({ kind: 'dt9837', class: 'dt9837_emulated', source: 'SIM', inputs: 4, outputs: 1, experimental: false });
		expect((await refusal(c.request('station.select', { kind: 'dt9837', devices: ['DT9837A-EMU', 'DT9837A-1'] }))).reason).toBe('bad_params');
		c.close();
	});

	it('selects a physical DT9837A only with the acknowledgment, as experimental HARDWARE', async () => {
		const { c } = await setup({ dt9837Card: true });
		const refused = await refusal(c.request('station.select', { kind: 'dt9837', devices: ['DT9837A-1'] }));
		expect([refused.reason, refused.detail?.device]).toEqual(['experimental_not_acknowledged', 'DT9837A-1']);
		const { selected } = await c.request<{ selected: StationList['selected'] }>('station.select', { kind: 'dt9837', devices: ['DT9837A-1'], acknowledge_experimental: true });
		expect(selected).toMatchObject({ kind: 'dt9837', class: 'dt9837_real', source: 'HARDWARE', experimental: true, acknowledged_experimental: true });
		c.close();
	});

	it('asks for LAN-XI modules only at the addresses given, and refuses what is not one address', async () => {
		const { c } = await setup();
		const lanxi = lanxiStationOf(await c.request<StationList>('station.list'))!;
		expect([lanxi.available, lanxi.unavailable?.reason, lanxi.addresses]).toEqual([false, 'no_lanxi_addresses', []]);
		const set = (addresses: unknown[]) => c.request<StationList>('station.addresses', { kind: 'lanxi', addresses });
		const now = lanxiStationOf(await set(['192.168.1.20:80', '192.168.1.21']))!;
		expect(now.addresses).toEqual(['192.168.1.20', '192.168.1.21']);
		expect(now.devices.map((d) => d.id)).toEqual(['192.168.1.20']);
		expect(now.unanswered.map((u) => u.address)).toEqual(['192.168.1.21']);
		for (const wrong of [['module.local'], ['192.168.1.20', '192.168.1.20:80'], ['192.168.1.300']]) expect((await refusal(set(wrong))).reason).toBe('bad_params');
		expect((await refusal(c.request('station.select', { kind: 'lanxi', devices: ['192.168.1.22'] }))).reason).toBe('hardware_busy');
		expect((await refusal(c.request('station.select', { kind: 'lanxi', devices: ['192.168.1.20', '127.0.0.1:8090'] }))).reason).toBe('mixed_simulated_and_real');
		expect((await refusal(c.request('station.select', { kind: 'lanxi', devices: ['192.168.1.20'], ptp: { domain: 1 } }))).reason).toBe('bad_params');
		const { selected } = await c.request<{ selected: StationList['selected'] }>('station.select', { kind: 'lanxi', devices: ['192.168.1.20'], acknowledge_experimental: true });
		expect(selected).toMatchObject({ kind: 'lanxi', class: 'lanxi_real', source: 'HARDWARE', inputs: 4, outputs: 0 });
		expect((await refusal(set([]))).reason).toBe('bad_params');
		c.close();
	});
});

describe('channel table', () => {
	it('starts single-ended, refuses a stale revision and an invalid table by name, and checks a dry run', async () => {
		const { c } = await setup();
		const table = await c.request<ChannelTable>('channels.get');
		expect(table.channels.map((r) => [r.index, r.role, r.interface])).toEqual([
			[1, 'control', 'single_ended'],
			[2, 'drive', 'single_ended']
		]);
		const rows: ChannelRow[] = table.channels.map((r) => ({ ...r }));
		const stale = await refusal(c.request('channels.set', { revision: 0, channels: rows }));
		expect([stale.reason, stale.detail]).toEqual(['stale_revision', { current: 1, provided: 0 }]);

		const broken = rows.map((r) => (r.index === 1 ? { ...r, sensitivity_mv_per_eu: 0 } : r));
		const invalid = await refusal(c.request('channels.set', { revision: 1, channels: broken }));
		expect(invalid.reason).toBe('table_invalid');
		expect((invalid.detail?.errors as { reason: string; channel: number }[]).map((e) => [e.reason, e.channel])).toEqual([['zero_sensitivity', 1]]);

		const dry = await c.request<ChannelsSetResult>('channels.set', { revision: 1, channels: broken, dry_run: true });
		expect([dry.revision, dry.report.errors.length]).toEqual([1, 1]);

		// decided by the project's owner: a negative sensitivity is refused, the row, the column and
		// the value in the words; polarity is the row's own column. Falsified by dropping the check.
		const inverted = rows.map((r) => (r.index === 1 ? { ...r, sensitivity_mv_per_eu: -100 } : r));
		const negative = await refusal(c.request('channels.set', { revision: 1, channels: inverted }));
		expect(negative.reason).toBe('table_invalid');
		const said = negative.detail?.errors as { reason: string; channel: number; message: string }[];
		expect(said.map((e) => [e.reason, e.channel])).toEqual([['negative_sensitivity', 1]]);
		expect(said[0].message).toContain('channel 1');
		expect(said[0].message).toContain('sensitivity_mv_per_eu');
		expect(said[0].message).toContain('-100');

		const monitor = { ...rows[0], index: 3, role: 'monitor' as const, description: 'Fixture corner' };
		const written = await c.request<ChannelsSetResult>('channels.set', { revision: 1, channels: [...rows, monitor] });
		expect(written.revision).toBe(2);
		c.close();
	});

	it('on NI hardware, every enabled row is bound to a channel of the selected devices', async () => {
		const { c } = await setup();
		await c.request('station.select', { kind: 'ni', devices: ['cDAQ1Mod1', 'cDAQ1Mod2'] });
		const unbound = await c.request<ChannelTable>('channels.get');
		expect(unbound.report.errors.map((e) => e.reason)).toEqual(['channel_unbound', 'channel_unbound']);
		const rows = unbound.channels;
		const bind = (row: ChannelRow, device: string, channel: string) => ({ ...row, physical: { device, channel } });
		const wrong = await c.request<ChannelsSetResult>('channels.set', {
			revision: unbound.revision,
			channels: [bind(rows[0], 'cDAQ1Mod2', 'ao0'), bind(rows[1], 'cDAQ1Mod2', 'ao0')],
			dry_run: true
		});
		expect(wrong.report.errors.map((e) => e.reason)).toEqual(['physical_channel_wrong_direction', 'physical_channel_shared']);
		const ok = await c.request<ChannelsSetResult>('channels.set', {
			revision: unbound.revision,
			channels: [bind(rows[0], 'cDAQ1Mod1', 'ai0'), bind(rows[1], 'cDAQ1Mod2', 'ao0')]
		});
		expect(ok.report.errors).toEqual([]);
		c.close();
	});
});

describe('Random configuration', () => {
	it('names every error, and derives the grid and the reference rms', async () => {
		const { c } = await setup();
		const bad = config({
			profile: { breakpoints: [{ freq_hz: 20, slope_db_oct: 3 }, { freq_hz: 10, psd_g2_hz: 0.04 }] },
			schedule: { mode: 'auto', levels: [{ db: 0, dwell_s: 1 }, { db: -6 }], full_level_s: 2 },
			control: { damping: 12 }
		});
		const e = await refusal(c.request('random.configure', { config: bad }));
		expect(e.reason).toBe('config_invalid');
		expect((e.detail?.errors as { reason: string }[]).map((x) => x.reason)).toEqual([
			'first_row_not_anchor',
			'frequency_not_ascending',
			'levels_not_ascending',
			'out_of_range'
		]);
		const dry = await c.request<RandomDryRunResult>('random.configure', { config: bad, dry_run: true });
		expect([dry.errors.length, dry.derived, dry.views]).toEqual([4, null, []]);

		// A clean dry run carries the profile on the grid, stepped, for the screen to draw.
		const clean = await c.request<RandomDryRunResult>('random.configure', { config: config(), dry_run: true });
		const [reference] = clean.views;
		expect(reference.series.map((x) => x.role)).toEqual(['reference', 'tolerance', 'tolerance', 'abort', 'abort']);
		expect(reference.series.every((x) => x.shape === 'steps' && x.edges?.length === x.x.length + 1)).toBe(true);
		expect(reference.series[0].x.length).toBe(clean.derived?.grid.lines);
		expect((await c.request<RandomConfigResult>('random.config')).run_id).toBe(null);

		const ok = await c.request<RandomConfigureResult>('random.configure', { config: config() });
		expect(ok.state).toMatchObject({ state: 'configured', phase: 'idle', source: 'SIM', station: { kind: 'sim', class: 'sim' }, level_db: null, end: null });
		expect(ok.derived.grms_g).toBeCloseTo(6.06, 1);
		expect(ok.derived.grid).toEqual({ fs_hz: 8192, n_pts: 1024, df_hz: 8, lines: 248, loop_s: 0.25, actual: false });
		expect(ok.derived.control_channels).toEqual([1]);

		// A second screen reads back what the run was configured with.
		const back = await c.request<RandomConfigResult>('random.config');
		expect(back.run_id).toBe(ok.state.run_id);
		expect(back.config?.title).toBe('Qualification Random');
		expect(back.derived).toEqual(ok.derived);
		expect(back.views[0].title).toBe('Reference');
		c.close();
	});
});

describe('a Random run', () => {
	it('identifies the system, holds for review, climbs the ladder and completes, live and stepped', async () => {
		const { c, states, lives, logs } = await setup();
		await c.request('random.configure', { config: config({ schedule: { mode: 'auto', levels: [{ db: -6, dwell_s: 1 }, { db: 0 }], full_level_s: 8 } }) });
		const armed = await c.request<RandomState>('random.arm');
		expect(armed).toMatchObject({ state: 'armed', phase: 'armed', clock: 'shared', grid: { actual: true }, feasibility: { verdict: 'not_evaluated' } });
		const started = await c.request<RandomState>('random.start');
		expect([started.state, started.phase]).toEqual(['running', 'sysid']);
		await until(() => states.at(-1)?.state === 'review');
		// The review hold carries the pre-run checks beside the verdict, and the log has them.
		const held = states.at(-1) as RandomState;
		expect(held.feasibility?.verdict).toBe('not_evaluated');
		expect(held.feasibility?.checks?.map((k) => [k.code, k.severity])).toEqual([
			['uncorrected_lines', 'info'],
			['drive_headroom', 'info']
		]);
		expect(logs.filter((l) => l.kind === 'feasibility').map((l) => l.text)).toContain('pre-run checks: no warnings');
		expect((await refusal(c.request('random.level', { delta_db: 1 }))).reason).toBe('manual_mode_required');
		await c.request('random.proceed');
		await until(() => states.at(-1)?.state === 'finished');

		const phases = [...new Set(states.map((s) => s.phase))];
		expect(phases).toEqual(['idle', 'armed', 'sysid', 'coherence_gate', 'awaiting_review', 'engaged', 'full_level', 'stopped']);
		const end = states.at(-1)?.end;
		expect(end).toMatchObject({ outcome: 'completed', trip: null, level_db: 0 });

		const live = lives.filter((l) => l.phase === 'full_level' && l.level_db === 0).at(-1) as RandomLive;
		expect([live.source, live.class]).toEqual(['SIM', 'sim']);
		const [control, drive, run] = live.views;
		expect(control.series.map((s) => s.name)).toEqual(['Control', 'Reference', 'Alarm high', 'Alarm low', 'Abort high', 'Abort low']);
		for (const s of [...control.series, ...drive.series]) {
			expect(s.shape).toBe('steps');
			expect(s.x.length).toBe(248);
			expect(s.edges?.length).toBe(249);
		}
		expect(run.view).toBe('reading');
		expect(live.lines.in_band).toBe(248);
		expect(Math.abs(20 * Math.log10((live.control_rms_g as number) / (live.reference_rms_g as number)))).toBeLessThan(1);
		expect(live.reference_rms_g).toBeCloseTo(6.06, 1);
		expect(live.channels).toEqual([expect.objectContaining({ index: 1, role: 'control', unit: 'g', overload: false })]);
		expect(lives.at(-1)?.state).toBe('finished');

		const log = await c.request<{ entries: LogEntry[]; next: number }>('random.log');
		expect(log.entries).toEqual(logs);
		expect(log.entries.map((e) => e.kind)).toContain('level');
		// the proceed names the seat holder that sent it
		expect(log.entries.map((e) => e.text)).toContain('Shell on bench-pc (controller) reviewed system identification and proceeded');
		expect((await refusal(c.request('random.start'))).reason).toBe('run_finished');
		expect((await c.request<RandomState>('random.reset')).state).toBe('configured');
		c.close();
	});

	it('steps the level by hand, and stops with the shutdown ramp', async () => {
		const { c, states } = await setup();
		const manual = config({
			schedule: { mode: 'manual', levels: [{ db: -6, dwell_s: 1 }, { db: -3, dwell_s: 1 }, { db: 0 }], full_level_s: 2 },
			control: { review_after_sysid: false }
		});
		await c.request('random.configure', { config: manual });
		await c.request('random.start');
		await until(() => states.at(-1)?.phase === 'engaged');
		expect((await c.request<{ level_db: number }>('random.level', { delta_db: 1 })).level_db).toBe(-5);
		expect((await c.request<{ level_db: number }>('random.level', { delta_db: 9 })).level_db).toBe(0);
		await until(() => states.at(-1)?.phase === 'full_level');
		const rung = await refusal(c.request('random.level', { to_db: -4 }));
		expect([rung.reason, rung.detail?.levels_db]).toEqual(['not_a_rung', [-6, -3, 0]]);
		expect((await c.request<{ level_db: number }>('random.level', { to_db: -3 })).level_db).toBe(-3);
		const stopping = await c.request<RandomState>('random.stop');
		expect([stopping.state, stopping.phase]).toEqual(['stopping', 'ramping_down']);
		await until(() => states.at(-1)?.state === 'finished');
		expect(states.at(-1)?.end?.outcome).toBe('operator_stop');
		// The end gives the level the stop began at, not the floor of the 40 dB ramp-down
		// (while stopping, the commanded level is that floor).
		expect(states.at(-1)?.end?.level_db).toBeCloseTo((stopping.level_db as number) + 40, 1);
		c.close();
	});

	it('aborts on the operator at once, and on a protection with its trip', async () => {
		const op = await setup();
		await op.c.request('random.configure', { config: config({ control: { review_after_sysid: false } }) });
		await op.c.request('random.start');
		await until(() => op.states.at(-1)?.phase === 'engaged');
		const aborted = await op.c.request<RandomState>('random.abort');
		expect([aborted.state, aborted.end?.outcome, aborted.end?.trip]).toEqual(['finished', 'operator_abort', null]);
		expect((await op.c.request<RandomState>('random.abort')).end?.outcome).toBe('operator_abort');
		op.c.close();

		const trip = await setup({ abortDemoAtS: 1 });
		await trip.c.request('random.configure', {
			config: config({ schedule: { mode: 'auto', levels: [{ db: 0 }], full_level_s: 120 }, control: { review_after_sysid: false } })
		});
		await trip.c.request('random.start');
		await until(() => trip.states.at(-1)?.state === 'finished', 8000);
		const end = trip.states.at(-1)?.end;
		expect(end?.outcome).toBe('aborted');
		expect(end?.trip).toMatchObject({ kind: 'envelope' });
		expect((end?.trip as { abort_lines: number }).abort_lines).toBeGreaterThan(10);
		expect(trip.lives.some((l) => l.alarms.some((a) => a.kind === 'envelope'))).toBe(true);
		trip.c.close();
	});

	it('is blocked by an exceeded feasibility until armed with an acknowledgement', async () => {
		const { c, logs } = await setup({ feasibilityExceeds: true });
		const shaker = { shaker: { name: 'Test shaker' }, moving_mass_lb: { armature: 20, slip_table: 0, drive_adapter: 2, fixturing: 15, test_article: 10 } };
		await c.request('random.configure', { config: config({ feasibility: shaker }) });
		expect((await refusal(c.request('random.arm', { override_ack: 'x' }))).reason).toBe('override_not_needed');
		const blocked = await refusal(c.request('random.arm'));
		expect(blocked.reason).toBe('feasibility_exceeded');
		expect((await c.request<RandomState>('random.state')).state).toBe('blocked');
		expect((await refusal(c.request('random.arm', { override_ack: '  ' }))).reason).toBe('bad_params');
		const armed = await c.request<RandomState>('random.arm', { override_ack: 'Fixture mass checked by hand; proceed.' });
		expect([armed.state, armed.feasibility?.verdict]).toEqual(['armed', 'exceeded']);
		expect(logs.filter((e) => e.kind === 'override').map((e) => e.text)).toEqual(['acknowledgement from Shell on bench-pc (controller): Fixture mass checked by hand; proceed.']);
		c.close();
	});

	it('runs on NI with the rate the hardware programs, and tags it HARDWARE only on physical devices', async () => {
		const { c } = await setup({ niReal: true });
		await c.request('station.select', { kind: 'ni', devices: ['cDAQ1Mod1', 'cDAQ1Mod2'] });
		const t = await c.request<ChannelTable>('channels.get');
		await c.request('channels.set', {
			revision: t.revision,
			channels: [
				{ ...t.channels[0], physical: { device: 'cDAQ1Mod1', channel: 'ai0' } },
				{ ...t.channels[1], physical: { device: 'cDAQ1Mod2', channel: 'ao0' } }
			]
		});
		const configured = await c.request<RandomConfigureResult>('random.configure', { config: config() });
		expect(configured.state.source).toBe('HARDWARE');
		const armed = await c.request<RandomState>('random.arm');
		expect(armed.grid).toMatchObject({ fs_hz: 8533.3333, actual: true });
		expect(armed.station).toEqual({
			kind: 'ni',
			class: 'ni_real',
			devices: [
				{ id: 'cDAQ1Mod1', serial: '01A2B3C4' },
				{ id: 'cDAQ1Mod2', serial: '01A2B3C5' }
			]
		});
		await c.request('random.abort');
		c.close();
	});

	it('refuses to arm a Random run on a physical DT9837A, and takes the rate asked on the emulator', async () => {
		for (const [options, device] of [
			[{ dt9837Card: true }, 'DT9837A-1'],
			[{ dt9837Emulator: true }, 'DT9837A-EMU']
		] as const) {
			const { c } = await setup(options);
			await c.request('station.select', { kind: 'dt9837', devices: [device], acknowledge_experimental: true });
			const t = await c.request<ChannelTable>('channels.get');
			await c.request('channels.set', {
				revision: t.revision,
				channels: [
					{ ...t.channels[0], physical: { device, channel: `${device}/ai0` } },
					{ ...t.channels[1], physical: { device, channel: `${device}/ao0` } }
				]
			});
			const configured = await c.request<RandomConfigureResult>('random.configure', { config: config() });
			if (device === 'DT9837A-1') {
				expect(configured.state.source).toBe('HARDWARE');
				expect((await refusal(c.request('random.arm'))).reason).toBe('arm_refused');
			} else {
				const armed = await c.request<RandomState>('random.arm');
				expect(armed.station).toMatchObject({ kind: 'dt9837', class: 'dt9837_emulated' });
				expect(armed.grid?.fs_hz).toBe(config().acquisition.fs_hz);
				await c.request('random.abort');
			}
			c.close();
		}
	});

	it('safe-stops a run whose controller went away and nobody claimed, and lets the holder resume', async () => {
		const { server, c, claim, states } = await setup({ timeoutS: 0.3 });
		await c.request('random.configure', { config: config({ schedule: { mode: 'auto', levels: [{ db: 0 }], full_level_s: 600 }, control: { review_after_sysid: false } }) });
		await c.request('random.start');
		await until(() => states.at(-1)?.phase === 'full_level');

		const watcher = connect(server);
		const seen: RandomState[] = [];
		const seats: SessionChanged[] = [];
		watcher.on('random.state', (d) => seen.push(d as unknown as RandomState));
		watcher.on('session.changed', (d) => seats.push(d as unknown as SessionChanged));
		await watcher.whenOpen();

		c.close(); // the controlling client goes
		await until(() => seats.some((s) => s.controller?.present === false && s.orphan_s !== null));
		// the holder comes back in time with its lease
		const back = connect(server);
		await back.whenOpen();
		expect(await back.request<SessionClaimResult>('session.claim', { lease: claim.lease })).toMatchObject({ resumed: true, lease: claim.lease });

		back.close(); // and goes again, for good
		await until(() => seen.at(-1)?.state === 'finished', 6000);
		expect(seen.some((s) => s.phase === 'ramping_down')).toBe(true);
		expect(seen.at(-1)?.end?.outcome).toBe('safe_stop');
		watcher.close();
	});

	it('shares one run slot with sim.*', async () => {
		const { c } = await setup();
		await c.request('random.configure', { config: config() });
		await c.request('random.arm');
		const e = await refusal(c.request('sim.start', { profile: 'qual', level_db: 0, speed: 1 }));
		expect([e.code, e.reason]).toEqual(['refused', 'run_active']);
		await c.request('random.abort');
		const { run_id } = await c.request<{ run_id: string }>('sim.start', { profile: 'qual', level_db: 0, speed: 1 });
		await c.request('random.reset');
		expect((await refusal(c.request('random.start'))).reason).toBe('run_active');
		await c.request('sim.stop');
		expect(await c.request('sim.state')).toEqual({ state: 'stopped', run_id });
		c.close();
	});
});
