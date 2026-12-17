/** Sensor calibration states and results for the tests: a comparison on the simulated stack. */
import type { FrequencyPoint, SensorResults, SensorRun, SensorStep } from '$lib/protocol/calibrateSensor';

const sim = { kind: 'sim' as const, devices: [], outputs: [], inputs: [], rate_hz: 51200 };
export const measure = (hz: number, role: 'reference' | 'response' = 'response', connection: 'direct' | 'swapped' = 'direct', mount = 0): SensorStep => ({ kind: 'measure', role, hz, level_g: 1, connection, mount });

export function sensorRun(over: Partial<SensorRun> = {}): SensorRun {
	return {
		run_id: 'calibrate-sensor-0001',
		mode: 'comparison',
		state: 'running',
		waiting: { kind: 'nothing' },
		acknowledged: true,
		step: 2,
		steps: 7,
		plan: {
			mode: 'comparison',
			steps: [{ kind: 'acknowledge' }, { kind: 'connect', text: 'Connect them.', reference_input: { device_id: 'SimStackIn', channel: 'ai0', direction: 'input' }, test_input: { device_id: 'SimStackIn', channel: 'ai1', direction: 'input' } }, measure(159.2, 'reference'), measure(100), measure(1000), { kind: 'swap_cables', text: 'Swap them.' }, { kind: 'review' }],
			swap_hz: [159.2],
			notes: []
		},
		progress: null,
		results: null,
		record: null,
		run_folder: null,
		station: sim,
		drive_limit_v: 2,
		message: '',
		log_last: 0,
		...over
	};
}

function fp(hz: number, dev: number, over: Partial<FrequencyPoint> = {}): FrequencyPoint {
	return {
		hz,
		level_g: 1,
		ratio: 1,
		ratio_phase_deg: -0.5,
		reference_mv_per_g: 10,
		sensitivity_mv_per_g: 10 * (1 + dev / 100),
		deviation_pct: dev,
		deviation_db: 0,
		result: { error_pct: dev, tolerance: { lower: -5, upper: 5, source: 'spec' }, terms: [], expanded_pct: 1.2, tur: 4.17, verdict: 'pass' },
		...over
	};
}

export function results(): SensorResults {
	return {
		nominal_mv_per_g: 10,
		reference_point: fp(159.2, 0, { result: { error_pct: 0.39, tolerance: { lower: -10, upper: 10, source: 'spec' }, terms: [], expanded_pct: 2.47, tur: 4.04, verdict: 'pass' } }),
		response: [fp(1000, 1.2, { result: { error_pct: 1.2, tolerance: { lower: -5, upper: 5, source: 'spec' }, terms: [], expanded_pct: 6.28, tur: 0.8, verdict: 'conditional_pass' } }), fp(100, -0.4)]
	};
}
