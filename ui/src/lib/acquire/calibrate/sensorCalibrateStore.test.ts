/** The sensor calibration store against a fake control service: what it sends, and what it keeps of the answers. */
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import { SensorCalibrateStore, defaultSensorDraft, loadSensorDraft, sensorDraftProblem, toSensorConfigure, type SensorCalibrateClient, type SensorDraft } from './sensorCalibrateStore.svelte';
import { sensorRun } from './sensorCalibrateFixtures';

type Handler = (d: Record<string, unknown>) => void;

function fake(answers: Record<string, unknown | Error> = {}) {
	const sent: [string, unknown][] = [];
	const handlers = new Map<string, Handler>();
	const client = {
		request: async (method: string, params?: unknown) => {
			sent.push([method, params ?? {}]);
			const a = answers[method];
			if (a instanceof Error) throw a;
			return a ?? { run_id: null, state: 'none' };
		},
		on: (topic: string, fn: Handler) => {
			handlers.set(topic, fn);
			return () => handlers.delete(topic);
		}
	} as unknown as SensorCalibrateClient;
	return { client, sent, emit: (t: string, d: unknown) => handlers.get(t)?.(d as Record<string, unknown>) };
}

/** A draft that sends: a 10 mV/g gauge against a card at 100 Hz, side by side. */
function ready(over: Partial<SensorDraft> = {}): SensorDraft {
	return { ...defaultSensorDraft(), operator: 'K', sensor_model: 'Generic 10 mV/g IEPE', sensor_serial: 'T-1', ref_model: 'Generic 100 mV/g IEPE', ref_mv_per_g: '101.3', ref_hz: '100', drive_limit_v: '2', ...over };
}

describe('the sensor calibration setup', () => {
	it('asks for the operator, both gauges, the reference sensitivity and the drive limit before it sends', () => {
		expect(sensorDraftProblem(ready({ operator: ' ' }))).toMatch(/operator/);
		expect(sensorDraftProblem(ready({ sensor_serial: '' }))).toMatch(/model and serial/);
		expect(sensorDraftProblem(ready({ ref_model: '' }))).toMatch(/reference gauge/);
		expect(sensorDraftProblem(ready({ ref_mv_per_g: '' }))).toMatch(/reference’s sensitivity/);
		expect(sensorDraftProblem(ready({ ref_form: 'table', ref_table: '100, x' }))).toMatch(/Line 1/);
		expect(sensorDraftProblem(ready({ drive_limit_v: '' }))).toMatch(/drive limit/);
		expect(sensorDraftProblem(ready({ drive_limit_v: '-1' }))).toMatch(/positive/);
		expect(sensorDraftProblem(ready({ ref_class: 'working' }))).toMatch(/names the record/);
		expect(sensorDraftProblem(ready({ ref_due_on: '12/1/2027' }))).toMatch(/YYYY-MM-DD/);
		expect(sensorDraftProblem(ready({ station_record: 'rec-1' }))).toMatch(/gain match/);
		expect(sensorDraftProblem(ready({ blocks: '1' }))).toMatch(/2 blocks/);
		expect(sensorDraftProblem(ready({ band_lo_hz: '100' }))).toMatch(/both ends/);
		expect(sensorDraftProblem(ready({ band_lo_hz: '100', band_hi_hz: '50' }))).toMatch(/below/);
		expect(sensorDraftProblem(ready())).toBeNull();
	});

	it('sends the record’s entries as the service takes them, with blanks left to the defaults', () => {
		const p = toSensorConfigure(
			ready({ ref_uncertainty_pct: '2', ref_certificate: 'CARD-1', arrangement: 'side_by_side', relative_motion_pct: '0.5', remounts: '2', band_lo_hz: '20', band_hi_hz: '1000', side_motion_pct: '10', channel_mv_per_g: '10.12', station_record: 'rec-1', gain_match_db: '0.02' })
		);
		expect(p).toEqual({
			mode: 'comparison',
			operator: 'K',
			channel_mv_per_g: 10.12,
			sensor: { model: 'Generic 10 mV/g IEPE', serial: 'T-1', interface: 'iepe' },
			reference: { model: 'Generic 100 mV/g IEPE', reference_class: 'calibrated_gauge', certificate: 'CARD-1', sensitivity: [{ hz: 100, mv_per_g: 101.3 }], uncertainty: { pct: 2, distribution: { kind: 'rectangular' } } },
			mounting: { arrangement: 'side_by_side', relative_motion_pct: 0.5 },
			station: { drive_limit_v: 2, station_record: { record_id: 'rec-1', gain_match_db: 0.02 } },
			options: { channel_swap: true, remounts: 2, blocks: 4 },
			settings: { band_hz: [20, 1000], swap_at_band_ends: true, side_motion_pct: 10 }
		});
		const q = toSensorConfigure(ready({ mode: 'linearity', ref_form: 'table', ref_table: '1000, 10.2, -1\n100, 10.1', ref_uncertainty_pct: '1', ref_distribution: 'normal', ref_k: '2', linearity_levels_g: '1, 2, 5', channel_swap: false }));
		expect(q.reference.sensitivity).toEqual([
			{ hz: 100, mv_per_g: 10.1 },
			{ hz: 1000, mv_per_g: 10.2, phase_deg: -1 }
		]);
		expect(q.reference.uncertainty).toEqual({ pct: 1, distribution: { kind: 'normal', k: 2 } });
		expect(q.settings).toEqual({ linearity_levels_g: [1, 2, 5] });
		expect(q.options).toEqual({ channel_swap: false, remounts: 0, blocks: 4 });
	});

	it('reads a kept draft, and keeps the default for anything missing or wrong', () => {
		expect(loadSensorDraft('{"mode":"linearity","operator":"K","channel_swap":false}')).toMatchObject({ mode: 'linearity', operator: 'K', channel_swap: false, ref_class: 'calibrated_gauge' });
		expect(loadSensorDraft('{"mode":"other","ref_class":"anything","blocks":4}')).toMatchObject({ mode: 'comparison', ref_class: 'calibrated_gauge', blocks: '4' });
		expect(loadSensorDraft('not json')).toEqual(defaultSensorDraft());
	});
});

describe('the sensor calibration store', () => {
	it('plans the run, then acknowledges, confirms, measures and reviews as the service takes them', async () => {
		const configured = sensorRun({ state: 'configured', step: 0, acknowledged: false, waiting: { kind: 'acknowledgment', statements: ['a', 'b', 'c'] } });
		const f = fake({ 'calibrate.sensor.configure': configured });
		const s = new SensorCalibrateStore(f.client, { local: null });
		s.draft = ready();
		expect(await s.configure()).toBe(true);
		expect(s.run?.state).toBe('configured');
		expect(s.isLive).toBe(false);
		expect(s.sent?.reference.sensitivity).toEqual([{ hz: 100, mv_per_g: 101.3 }]);
		await s.acknowledge(['a', 'b', 'c']);
		await s.confirm('Connected');
		await s.measure();
		await s.review(true);
		await s.interrupt();
		await s.abort();
		expect(f.sent.map((x) => x[0])).toEqual([
			'calibrate.sensor.configure',
			'calibrate.sensor.acknowledge',
			'calibrate.sensor.confirm',
			'calibrate.sensor.run',
			'calibrate.sensor.review',
			'calibrate.sensor.interrupt',
			'calibrate.sensor.abort'
		]);
		expect(f.sent[1][1]).toEqual({ statements: ['a', 'b', 'c'] });
		expect(f.sent[3][1]).toEqual({ all: true });
		expect(f.sent[4][1]).toEqual({ accept: true });
	});

	it('does not take a refused plan, and keeps the service’s reason to show', async () => {
		const err = new RequestError('refused', 'no station calibration is in force and the channel swap is not used', 'calibrate.sensor.configure', 'plan_refused' as never);
		const f = fake({ 'calibrate.sensor.configure': err });
		const s = new SensorCalibrateStore(f.client, { local: null });
		s.draft = ready({ channel_swap: false });
		expect(await s.configure()).toBe(false);
		expect(s.run).toBeNull();
		expect(s.refusal?.reason).toBe('plan_refused');
		expect(s.refusal?.message).toMatch(/channel swap/);
		expect(s.busy).toBeNull();
	});

	it('keeps each point’s reading as the state events bring it, and starts over with a new run', () => {
		const f = fake();
		const s = new SensorCalibrateStore(f.client, { local: null });
		const progress = (step: number, hz: number) => ({ step, of: 7, hz, ratio: { magnitude: 1.01, phase_deg: 0.2 }, coherence: 0.9999 });
		f.emit('calibrate.sensor.state', sensorRun({ state: 'measuring', step: 3, progress: progress(3, 159.2) }));
		f.emit('calibrate.sensor.state', sensorRun({ state: 'measuring', step: 4, progress: progress(4, 100) }));
		expect(Object.keys(s.readings)).toEqual(['2', '3']);
		expect(s.readings[3].hz).toBe(100);
		expect(s.isLive).toBe(true);
		f.emit('calibrate.sensor.state', sensorRun({ run_id: 'calibrate-sensor-0002', state: 'configured', step: 0, progress: null }));
		expect(s.readings).toEqual({});
	});

	it('fills the readings already measured from the run’s data when it syncs', async () => {
		const run = sensorRun({ state: 'running', step: 4 });
		const point = (hz: number, m: number) => ({ point: { role: 'response', hz, level_g: 1, connection: 'direct', mount: 0 }, ratio: { magnitude: m, phase_deg: 0 }, coherence: 1, drive_v: 0.1, peak_v: 0.01 });
		const f = fake({ 'calibrate.sensor.state': run, 'calibrate.sensor.results': { run_id: run.run_id, state: 'running', results: null, run_data: { points: [point(159.2, 1), point(100, 1.02)] }, record: null, run_folder: null, log: [] } });
		const s = new SensorCalibrateStore(f.client, { local: null });
		await s.sync();
		expect(s.syncError).toBeNull();
		expect(Object.keys(s.readings)).toEqual(['2', '3']);
		expect(s.readings[3].ratio.magnitude).toBe(1.02);
	});

	it('puts an ended run aside for a new setup, but never a live one', () => {
		const f = fake();
		const s = new SensorCalibrateStore(f.client, { local: null });
		f.emit('calibrate.sensor.state', sensorRun({ state: 'running' }));
		s.dismiss();
		expect(s.run).not.toBeNull();
		f.emit('calibrate.sensor.state', sensorRun({ state: 'finished', waiting: null }));
		s.dismiss();
		expect(s.run).toBeNull();
		f.emit('calibrate.sensor.state', sensorRun({ run_id: 'calibrate-sensor-0002', state: 'configured' }));
		expect(s.run?.run_id).toBe('calibrate-sensor-0002');
	});
});
