/**
 * The hardware and Random control goldens (schema/golden/) through the shell's codec and types.
 *
 * Each typed literal below is the golden's content written against the TypeScript types, so the
 * type check proves the types accept what the contract says, and the test proves the golden says
 * exactly that.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { decodeFrame, dtypeOf, encodeFrame, withShape } from './codec';
import type {
	Dtype,
	Event,
	RandomConfig,
	RandomData,
	RandomLive,
	RandomLiveHead,
	RandomState,
	RandomSubscribeResult,
	SpectrumView,
	ResponseErr,
	ResponseOk,
	StationList,
	ChannelTable,
	RandomLogEvent,
	SessionChanged,
	StationArming,
	Request
} from './types';
import { CONTROL_TOPICS, dt9837StationOf, lanxiStationOf, niStationOf } from './types';
import type { MimoModelEvent, MimoModelStoreParams, RandomModelAcknowledgeParams, RandomModelCheckParams, RandomModelLoadParams } from './mimo';

const golden = (name: string) => fileURLToPath(new URL(`../../../../schema/golden/${name}`, import.meta.url));
const readBin = (name: string) => new Uint8Array(readFileSync(golden(name)));
const readJson = (name: string) => JSON.parse(readFileSync(golden(name), 'utf-8'));

type Expected = { dtype: Dtype; shape: number[]; values: number[] };
const isExpected = (v: unknown): v is Expected => typeof v === 'object' && v !== null && 'dtype' in v && 'values' in v;

function toTyped(node: unknown): unknown {
	if (isExpected(node)) {
		const ctor = { f32: Float32Array, f64: Float64Array, i32: Int32Array, u32: Uint32Array, u8: Uint8Array }[node.dtype];
		return withShape(ctor.from(node.values), node.shape);
	}
	if (Array.isArray(node)) return node.map(toTyped);
	if (node !== null && typeof node === 'object') return Object.fromEntries(Object.entries(node).map(([k, v]) => [k, toTyped(v)]));
	return node;
}

const TEXT = [
	'request_random_configure',
	'response_random_configure',
	'response_station_list',
	'response_station_list_simulate',
	'response_channels_get',
	'event_random_state',
	'event_session_changed',
	'event_station_arming',
	'event_random_log',
	'request_random_model_store',
	'request_random_model_load',
	'request_random_model_check',
	'request_random_model_acknowledge',
	'event_random_model',
	'request_random_subscribe',
	'response_random_subscribe',
	'response_error_controller_held',
	'response_error_above_spec_unconfirmed',
	'response_error_table_invalid',
	'request_channels_set_restored',
	'response_channels_get_restored',
	'response_error_table_not_applied',
	'request_channels_apply',
	'response_channels_apply'
];

describe('the stored-model messages of a Random test match their types', () => {
	it('a check can rely on an earlier one, and the one after the run can renew the model', () => {
		const load = readJson('request_random_model_load.json') as Request<RandomModelLoadParams>;
		const store = readJson('request_random_model_store.json') as Request<MimoModelStoreParams>;
		const ack = readJson('request_random_model_acknowledge.json') as Request<RandomModelAcknowledgeParams>;
		expect([load.method, load.params.mode, 'check_after' in load.params]).toEqual(['random.model.load', 'step', false]);
		expect([store.method, store.params.path]).toEqual(['random.model.store', load.params.path]);
		expect([ack.method, ack.params.reason.length > 0]).toEqual(['random.model.acknowledge', true]);
		const ev = readJson('event_random_model.json') as Event<MimoModelEvent>;
		expect([ev.topic, ev.data.model.check_after, ev.data.model.waiting]).toEqual([CONTROL_TOPICS.model, true, null]);
		const check = readJson('request_random_model_check.json') as Request<RandomModelCheckParams>;
		expect([check.method, check.params.recent]).toEqual(['random.model.check', true]);
		const [before, after] = ev.data.model.checks;
		expect([before.relied_on?.seq, before.exposure.seconds]).toEqual([4, 0]);
		expect([after.kind, after.against_before?.verdict, after.action.kind]).toEqual(['after_test', 'current', 'burst_refresh']);
		expect(after.renewed?.content_hash).toBe(after.action.child_model);
		expect(ev.data.model.time?.default_mode).toBe('step');
		expect(ev.data.model.content_hash).toBe(load.params.content_hash);
	});
});

describe('random.live golden', () => {
	it('encodes byte for byte from its expected form', () => {
		const message = toTyped(readJson('event_random_live.expected.json')) as Record<string, unknown>;
		const bytes = encodeFrame(message) as Uint8Array;
		expect(Array.from(bytes)).toEqual(Array.from(readBin('event_random_live.bin')));
	});

	it('decodes into three views with every series stepped on the same lines', () => {
		const event = decodeFrame(readBin('event_random_live.bin')) as unknown as Event<RandomLive>;
		const live: RandomLive = event.data;
		expect(event.topic).toBe('random.live');
		expect([live.source, live.class]).toEqual(['HARDWARE', 'ni_real']);
		const [control, drive, run] = live.views;
		expect(control.series.map((s) => s.role)).toEqual(['measured', 'reference', 'tolerance', 'tolerance', 'abort', 'abort']);
		expect(drive.y.unit).toBe('V²/Hz');
		expect(run.view).toBe('reading');
		const lines = Array.from(control.series[0].x);
		for (const s of [...control.series, ...drive.series]) {
			expect(s.shape).toBe('steps');
			expect(dtypeOf(s.x)).toBe('f64');
			expect(Array.from(s.x)).toEqual(lines);
			expect(s.edges?.length).toBe(lines.length + 1);
		}
		expect(live.alarms).toEqual([{ kind: 'envelope', lines: 2, worst_db: 3.4 }]);
		expect(live.lines).toEqual({ in_band: 317, alarm: 2, abort: 0 });
	});
});

describe('the live fields every frame carries', () => {
	it('random.live carries the commanded level, the level time and the control error', () => {
		const live = (decodeFrame(readBin('event_random_live.bin')) as unknown as Event<RandomLive>).data;
		const head: Partial<RandomLiveHead> = {
			level_db: 0,
			commanded_db: 0,
			at_level_s: 12.5,
			remaining_at_level_s: 287.5,
			level_s: 300,
			control_rms_g: 6.02,
			reference_rms_g: 6.06,
			control_error_db: -0.06
		};
		expect(live).toMatchObject(head);
		// In the contract's order: each new field right after the one it belongs beside.
		const keys = Object.keys(live);
		expect(keys.indexOf('commanded_db')).toBe(keys.indexOf('level_db') + 1);
		expect(keys.indexOf('level_s')).toBe(keys.indexOf('remaining_at_level_s') + 1);
		expect(keys.indexOf('control_error_db')).toBe(keys.indexOf('reference_rms_g') + 1);
	});
});

describe('random.data golden', () => {
	it('encodes byte for byte from its expected form', () => {
		const message = toTyped(readJson('event_random_data.expected.json')) as Record<string, unknown>;
		const bytes = encodeFrame(message) as Uint8Array;
		expect(Array.from(bytes)).toEqual(Array.from(readBin('event_random_data.bin')));
	});

	it('carries the live head and each subscribed plot by its id, one view per resolved channel', () => {
		const event = decodeFrame(readBin('event_random_data.bin')) as unknown as Event<RandomData>;
		const data: RandomData = event.data;
		expect(event.topic).toBe('random.data');
		expect('views' in data).toBe(false);
		expect([data.run_id, data.commanded_db, data.level_s, data.control_error_db]).toEqual(['r-0007', 0, 300, -0.06]);
		expect(data.plots.map((p) => [p.id, p.quantity, p.channels, p.views.length])).toEqual([
			['ctl', 'control', null, 1],
			['lim', 'response', [1, 2], 2],
			['t1', 'time', [1], 1],
			['frf', 'frf', null, 1]
		]);
		const [ch1, ch2] = data.plots[1].views as SpectrumView[];
		expect([ch1.title, ch2.title]).toEqual(['Channel 1: Control', 'Channel 2: Fixture corner']);
		expect(ch1.series.map((s) => s.role)).toEqual(['measured']);
		expect(ch2.series.map((s) => [s.name, s.role, s.shape])).toEqual([
			['Channel 2', 'measured', 'steps'],
			['Limit', 'limit', 'steps']
		]);
		// The limit covers only the lines its rows cover.
		expect(Array.from(ch2.series[1].x)).toEqual([106.25, 112.5]);
		expect(ch2.series[1].edges?.length).toBe(3);
		const frf = data.plots[3].views[0] as SpectrumView;
		expect([frf.title, frf.y.unit, frf.y.scale, frf.series[0].name]).toEqual(['Drive to control', 'g/V', 'log', 'Control']);
		const time = data.plots[2].views[0] as SpectrumView;
		expect([time.x.label, time.x.unit, time.x.scale, time.y.unit, time.y.scale]).toEqual(['Time', 's', 'linear', 'g', 'linear']);
		expect(time.series[0].shape).toBeUndefined();
		expect(time.link).toBeUndefined();
	});

	it('the subscribe answer fills every default and names the quantities offered', () => {
		const res = (decodeFrame(readFileSync(golden('response_random_subscribe.json'), 'utf-8')) as unknown as ResponseOk<RandomSubscribeResult>).result;
		const expected: RandomSubscribeResult = {
			default: false,
			rate_hz: 5,
			plots: [
				{ id: 'ctl', quantity: 'control' },
				{ id: 'lim', quantity: 'response', channels: 'limited' },
				{ id: 't2', quantity: 'time', channels: [2, 3], points: 1024 }
			],
			quantities: ['control', 'control_error', 'drive', 'response', 'time', 'spectrogram', 'frf', 'coherence', 'readings']
		};
		expect(res).toEqual(expected);
	});
});

describe('control text goldens', () => {
	for (const name of TEXT) {
		it(`${name} decodes and re-encodes as the same compact text frame`, () => {
			const text = readFileSync(golden(`${name}.json`), 'utf-8');
			const message = decodeFrame(text);
			expect(message).toEqual(JSON.parse(text));
			expect(encodeFrame(message)).toBe(JSON.stringify(JSON.parse(text)));
		});
	}

	it('a refusal carries its reason and detail', () => {
		const err = decodeFrame(readFileSync(golden('response_error_controller_held.json'), 'utf-8')) as ResponseErr;
		expect(err.error).toMatchObject({ code: 'refused', reason: 'controller_held', detail: { holder: 'Shell on bench-pc' } });
		const invalid = decodeFrame(readFileSync(golden('response_error_table_invalid.json'), 'utf-8')) as ResponseErr;
		expect(invalid.error.reason).toBe('table_invalid');
		expect((invalid.error.detail?.errors as { reason: string }[]).map((e) => e.reason)).toEqual(['zero_sensitivity', 'physical_channel_shared']);
	});

	it('the configure request is a RandomConfig', () => {
		const config: RandomConfig = {
			title: 'Qualification Random',
			profile: {
				breakpoints: [
					{ freq_hz: 20, psd_g2_hz: 0.01 },
					{ freq_hz: 80, slope_db_oct: 3 },
					{ freq_hz: 350, psd_g2_hz: 0.04, alarm_db: [2, 2] },
					{ freq_hz: 2000, slope_db_oct: -3 }
				],
				alarm_db: [3, 3],
				abort_db: [6, 6]
			},
			acquisition: { fs_hz: 8192, n_pts: 2048, n_avg: 4 },
			schedule: { mode: 'auto', levels: [{ db: -12, dwell_s: 30 }, { db: -6, dwell_s: 30 }, { db: 0 }], full_level_s: 300 },
			control: {
				composite: 'weighted_avg',
				control_dof: 120,
				damping: 4,
				max_lines_out: 10,
				max_loops_out: 5,
				max_sigma: 5,
				drive_ceiling_vrms: 2.5,
				drive_abort_vrms: null,
				review_after_sysid: true,
				pretest: { averages: 4, level_db: -20, max_vrms: 0.5, start_vrms: 0.01, shaped: false },
				level_ramp_s: 3,
				shutdown_ramp_s: 3
			},
			limits: [{ channel: 2, kind: 'response', rows: [{ freq_hz: 20, ceiling: 0.2 }, { freq_hz: 2000, ceiling: 0.2 }] }],
			feasibility: null
		};
		expect(readJson('request_random_configure.json').params.config).toEqual(config);
	});

	it('the aborted run state is a RandomState', () => {
		const state: RandomState = {
			run_id: 'r-0007',
			state: 'finished',
			phase: 'aborted',
			title: 'Qualification Random',
			source: 'HARDWARE',
			station: {
				kind: 'ni',
				class: 'ni_real',
				devices: [
					{ id: 'cDAQ1Mod1', serial: '01A2B3C4' },
					{ id: 'cDAQ1Mod2', serial: '01A2B3C5' }
				]
			},
			grid: { fs_hz: 51200, n_pts: 8192, df_hz: 6.25, lines: 317, loop_s: 0.64, actual: true },
			clock: 'shared',
			mode: 'auto',
			levels_db: [-12, -6, 0],
			level_db: null,
			full_level_s: 300,
			elapsed_s: 131.2,
			at_level_s: 42.5,
			remaining_at_level_s: null,
			alarm: false,
			feasibility: {
				verdict: 'not_evaluated',
				message: 'No shaker was given, so the profile was not checked against shaker ratings.',
				checks: null
			},
			end: {
				outcome: 'aborted',
				message: 'Envelope abort: 14 lines outside the abort band, worst +7.2 dB, at 0.0 dB.',
				at_s: 131.2,
				level_db: 0,
				trip: { kind: 'envelope', abort_lines: 14, worst_db: 7.2, at_level_db: 0, at_loop: 212 }
			},
			review: {
				level_db: 0,
				summary: '4 channels: 1 dead, 1 predicted to alarm, 1 limiting, 1 with nothing wrong',
				counts: { dead: 1, abort: 0, alarm: 1, check: 0, limiting: 1, ok: 0, plain: 1 },
				drive: { rms_v: 0.4123, ceiling_v: 2.5, mark: 'plain', flags: [] },
				controls: [1, 2],
				rows: [
					{ channel: 1, description: 'Control', control: true, limited: false, unit: 'g', snr_db: 31.3, rms: 6.021, peak: 31.2, mark: 'alarm', flags: ['3 of 317 lines predicted outside the alarm band, worst +3.4 dB at 512 Hz'] },
					{ channel: 2, description: 'Fixture corner', control: false, limited: true, unit: 'g', snr_db: 28, rms: 7.35, peak: 38.1, mark: 'limiting', flags: ['Limit will be active from 480 to 524 Hz: it holds the drive down on 12 lines, by up to 2.1 dB'] },
					{ channel: 3, description: 'Lid', control: false, limited: false, unit: 'g', snr_db: null, rms: null, peak: null, mark: 'dead', flags: ['No response to the drive. Check the gauge and its cable'] },
					{ channel: 4, description: 'Base', control: false, limited: false, unit: 'g', snr_db: 30.5, rms: 5.9, peak: 30.6, mark: 'plain', flags: [] }
				],
				basis: 'Predicted from this identification, taking the article to respond in proportion to the drive.'
			},
			record: { folder: '/home/operator/Hertzforge_Data/20261101-142233_random_r-0007', streams: 'on', problem: null }
		};
		expect((decodeFrame(readFileSync(golden('event_random_state.json'), 'utf-8')) as unknown as Event<RandomState>).data).toEqual(state);
	});

	it('a service that runs simulations only lists the simulator alone and states its speed', () => {
		const list = (readJson('response_station_list_simulate.json') as ResponseOk<StationList>).result;
		expect(list.stations.map((s) => s.kind)).toEqual(['sim']);
		expect(list.stations[1]).toBeUndefined();
		expect(list.selected.simulator?.speed).toBe(1);
		expect(list.selected.source).toBe('SIM');
	});

	it('the station list, channel table and session change match their types', () => {
		const stations = (readJson('response_station_list.json') as ResponseOk<StationList>).result;
		expect(stations.stations.map((s) => s.kind)).toEqual(['sim', 'ni', 'dt9837', 'lanxi']);
		const ni = niStationOf(stations)!;
		const dt = dt9837StationOf(stations)!;
		expect(dt.devices.map((d) => [d.id, d.product, d.simulated, d.experimental])).toEqual([['DT9837A-1', 'DT9837A', false, false]]);
		const lx = lanxiStationOf(stations)!;
		expect(lx.devices.map((d) => [d.id, d.experimental, d.firmware, d.in_use])).toEqual([['192.168.1.20', true, '2.10.0.344', null]]);
		expect(lx.unanswered.map((a) => a.address)).toEqual(['192.168.1.21']);
		expect(ni.devices.map((d) => [d.id, d.parent, d.timing_family])).toEqual([
			['cDAQ1', null, 'cDAQ1'],
			['cDAQ1Mod1', 'cDAQ1', 'cDAQ1'],
			['cDAQ1Mod2', 'cDAQ1', 'cDAQ1']
		]);
		expect(stations.selected).toEqual({
			kind: 'ni',
			devices: ['cDAQ1Mod1', 'cDAQ1Mod2'],
			class: 'ni_real',
			source: 'HARDWARE',
			inputs: 4,
			outputs: 4,
			timing_family: 'cDAQ1',
			sample_rates_hz: [2048, 2560, 3200, 51200 / 12, 5120, 6400, 51200 / 6, 10240, 12800, 51200 / 3, 25600, 51200],
			capabilities: { max_input_v: 5, max_output_v: 10, iepe: true, sample_rate_hz: { min: 1652, max: 51200 } }
		} satisfies StationList['selected']);

		const table = (readJson('response_channels_get.json') as ResponseOk<ChannelTable>).result;
		expect(table.channels.every((c) => c.interface === 'single_ended')).toBe(true);
		expect(table.report.warnings.map((w) => w.reason)).toEqual(['drive_channel_present']);

		const session: SessionChanged = { role: 'observer', controller: { name: 'Shell on bench-pc', present: false }, orphan_s: 21.5 };
		expect(readJson('event_session_changed.json').data).toEqual(session);
		expect(readJson('event_station_arming.json').data).toEqual({ active: true, step: 'settling', elapsed_s: 12.5 } satisfies StationArming);

		const log: RandomLogEvent = {
			run_id: 'r-0007',
			entries: [{ seq: 41, at_unix: 1793577731.2, kind: 'trip', text: 'Envelope abort: 14 lines outside the abort band, worst +7.2 dB, at 0.0 dB.' }]
		};
		expect(readJson('event_random_log.json').data).toEqual(log);
	});
});
