// @vitest-environment node
/**
 * Calibrate's Accelerometer tab, rendered: the setup with the reference's class in words, a
 * refused plan in plain words, each step a person takes with its diagram, the points as they come
 * in, the review, and the results in words and shapes. Rendered on the server build: the markup
 * is what is checked, not the plots' drawing.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import type { SensorRun } from '$lib/protocol/calibrateSensor';
import type { ChannelRow } from '$lib/protocol/types';
import { toRefusal } from '../words';
import CalibrateScreen from './CalibrateScreen.svelte';
import SensorCalibrate from './SensorCalibrate.svelte';
import { SensorCalibrateStore, defaultSensorDraft, type SensorCalibrateClient, type SensorDraft } from './sensorCalibrateStore.svelte';
import { results, sensorRun } from './sensorCalibrateFixtures';
import { defaultDraft } from './calibrateStore.svelte';

const client = { request: async () => ({ run_id: null, state: 'none' }), on: () => () => {} } as unknown as SensorCalibrateClient;

function draft(over: Partial<SensorDraft> = {}): SensorDraft {
	return { ...defaultSensorDraft(), operator: 'K', sensor_model: 'Generic 10 mV/g IEPE', sensor_serial: 'T-1', ref_model: 'Generic 100 mV/g IEPE', ref_mv_per_g: '10', ref_hz: '100', drive_limit_v: '2', ...over };
}

function app(o: { run?: SensorRun | null; draft?: Partial<SensorDraft>; controller?: boolean; agentHolds?: boolean; rows?: Partial<ChannelRow>[]; readings?: SensorCalibrateStore['readings'] } = {}) {
	const sc = new SensorCalibrateStore(client, { local: null });
	sc.draft = draft(o.draft);
	sc.status = o.run ?? { run_id: null, state: 'none' };
	if (o.readings) sc.readings = o.readings;
	sc.tab = 'accelerometer';
	return {
		calibrateSensor: sc,
		calibrate: { records: { records: [], simulated: [], unusable: [] }, isLive: false, run: null, draft: defaultDraft(), plan: null, refusal: null, syncError: null, busy: null },
		acquire: { connected: true, isController: o.controller ?? true, answersBench: (o.controller ?? true) || (o.agentHolds ?? false), locked: false, session: null, rows: o.rows ?? [], busy: null, claim: () => {} },
		tests: { takeFocus: () => false, fromCalibrate: () => {} }
	};
}

/** The page's text without tags and Svelte's markers, spaces collapsed. */
function text(html: string): string {
	return html.replace(/<!--[^]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
}

function shown(a: ReturnType<typeof app>): string {
	return render(SensorCalibrate, { props: { app: a as never } }).body;
}

/** Whether the element with this test id is disabled. */
function disabled(html: string, id: string): boolean {
	const tag = html.match(new RegExp(`<button[^>]*data-testid="${id}"[^>]*>`))?.[0];
	if (!tag) throw new Error(`no ${id}`);
	return /\sdisabled(=|\s|>)/.test(tag);
}

const ackRun = sensorRun({ state: 'configured', step: 0, acknowledged: false, waiting: { kind: 'acknowledgment', statements: ['The reference and the test sensor are mounted and torqued.', 'The shaker and its amplifier are ready.', 'The drive level is limited for this shaker and both sensors.'] } });

describe('the Accelerometer tab', () => {
	it('sits beside the station tab on the Calibrate screen', () => {
		const a = app();
		const html = render(CalibrateScreen, { props: { app: a as never } }).body;
		expect(html).toMatch(/data-testid="calibrate-tab-station"[^>]*aria-selected="false"|aria-selected="false"[^>]*data-testid="calibrate-tab-station"/);
		expect(html).toContain('data-testid="sensor-calibrate"');
		expect(html).not.toContain('data-testid="calibrate-setup"');
		a.calibrateSensor.tab = 'station';
		const station = render(CalibrateScreen, { props: { app: a as never } }).body;
		expect(station).toContain('data-testid="calibrate-setup"');
		expect(station).not.toContain('data-testid="sensor-calibrate"');
	});

	it('says what each class of reference makes the result', () => {
		expect(text(shown(app({ draft: { ref_class: 'reference_standard' } })))).toContain('The result is a calibration.');
		expect(text(shown(app({ draft: { ref_class: 'calibrated_gauge' } })))).toContain('The result is a check, not a calibration.');
		expect(text(shown(app({ draft: { ref_class: 'working' } })))).toContain('names the chain back');
	});

	it('plans nothing until the drive limit is entered, and draws the mounting chosen', () => {
		const html = shown(app({ draft: { drive_limit_v: '', arrangement: 'side_by_side' } }));
		expect(text(html)).toContain('Enter the drive limit');
		expect(disabled(html, 'sensor-configure')).toBe(true);
		expect(html).toMatch(/data-testid="sensor-diagram-mounting"[^>]*data-arrangement="side_by_side"/);
		expect(disabled(shown(app()), 'sensor-configure')).toBe(false);
	});

	it('offers the channel table’s sensitivity for a row bound to the serial', () => {
		const html = shown(app({ rows: [{ index: 2, description: 'Table X', serial_number: 'T-1', units: 'g', sensitivity_mv_per_eu: 10.12 }] }));
		expect(text(html)).toContain('The channel table has this serial on row 3 (Table X).');
		expect(text(html)).toContain('Use Its 10.120 mV/g');
		expect(shown(app({ rows: [{ index: 2, serial_number: 'T-2', units: 'g', sensitivity_mv_per_eu: 10 }] }))).not.toContain('sensor-use-table');
	});

	it('shows a refused plan in plain words', () => {
		const a = app();
		a.calibrateSensor.refusal = toRefusal('Plan the Run', new RequestError('refused', 'no station calibration is in force and the channel swap is not used', 'calibrate.sensor.configure', 'plan_refused' as never));
		expect(text(shown(a))).toContain('The service will not plan this calibration. No station calibration is in force and the channel swap is not used.');
	});

	it('holds the acknowledgment for a person, with each statement to tick', () => {
		const html = shown(app({ run: ackRun }));
		const t = text(html);
		expect(t).toContain('Acknowledge Before Anything Is Driven');
		expect(t).toContain('A person’s step');
		expect(t).toContain('The drive level is limited for this shaker and both sensors.');
		expect(t).toMatch(/This run makes a check ?, not a calibration/);
		expect(disabled(html, 'sensor-acknowledge')).toBe(true);
		const away = shown(app({ run: ackRun, controller: false }));
		expect(text(away)).toContain('Waiting for a person at the station.');
		expect(disabled(away, 'sensor-acknowledge')).toBe(true);
		const box = (h: string) => h.match(/<input[^>]*data-testid="sensor-ack-0"[^>]*>/)?.[0] ?? '';
		expect(box(html)).not.toMatch(/\sdisabled/);
		expect(box(away)).toMatch(/\sdisabled/);
		// Beside an agent's run the person answers without the seat.
		expect(box(shown(app({ run: ackRun, controller: false, agentHolds: true })))).not.toMatch(/\sdisabled/);
	});

	it('draws the connection, and the cables crossed for the swap', () => {
		const connect = shown(app({ run: sensorRun({ step: 1, waiting: { kind: 'connection', text: 'Mount them and connect them.', reference_input: { device_id: 'SimStackIn', channel: 'ai0', direction: 'input' }, test_input: { device_id: 'SimStackIn', channel: 'ai1', direction: 'input' } } }) }));
		expect(connect).toContain('data-testid="sensor-diagram-connect"');
		expect(text(connect)).toContain('SimStackIn/ai0');
		expect(text(connect)).toContain('Connected');
		const swap = shown(app({ run: sensorRun({ step: 5, waiting: { kind: 'swap', text: 'Exchange the two cables at the chassis.' } }) }));
		expect(swap).toContain('data-testid="sensor-diagram-swap"');
		expect(text(swap)).toContain('now the test sensor');
		expect(text(swap)).toContain('Swapped');
		const remount = shown(app({ run: sensorRun({ step: 5, waiting: { kind: 'remount', text: 'Remount it.', mount: 1 } }) }));
		expect(remount).toContain('data-testid="sensor-diagram-remount"');
		expect(text(remount)).toContain('Unscrew, turn, retorque');
	});

	it('shows each point as it comes in while measuring, with Interrupt and Abort', () => {
		const at = (step: number, hz: number, m: number) => ({ step, of: 7, hz, ratio: { magnitude: m, phase_deg: -0.25 }, coherence: 0.99998 });
		const html = shown(app({ run: sensorRun({ state: 'measuring', step: 4, waiting: { kind: 'nothing' } }), readings: { 2: at(3, 159.2, 1), 3: at(4, 100, 1.01) } }));
		const t = text(html);
		expect(html).toContain('data-testid="sensor-interrupt"');
		expect(html).toContain('data-testid="sensor-abort"');
		expect(t).toContain('2 of 3 points measured');
		expect(html.match(/data-status="measured"/g)).toHaveLength(2);
		expect(html.match(/data-status="measuring"/g)).toHaveLength(1);
		expect(t).toContain('1.010000');
		expect(t).toContain('10.1000');
		expect(html).toMatch(/data-testid="sensor-response"[^>]*data-from="as_read"/);
	});

	it('asks a person to accept the sensitivity found, with the result in words and a shape', () => {
		const run = sensorRun({ step: 6, waiting: { kind: 'review', sensitivity_mv_per_g: 10.0388, as_found_mv_per_g: 10.12, expanded_pct: 2.47, verdict: 'conditional_pass' }, results: results() });
		const html = shown(app({ run }));
		const t = text(html);
		expect(t).toContain('Review the Sensitivity Found');
		expect(t).toContain('A person’s step');
		expect(t).toContain('10.0388 mV/g');
		expect(t).toContain('◐ Pass (in guard band)');
		expect(disabled(html, 'sensor-accept')).toBe(false);
		expect(disabled(shown(app({ run, controller: false })), 'sensor-accept')).toBe(true);
	});

	it('shows the results table, the record’s kind and the response with its tolerance band', () => {
		const run = sensorRun({
			state: 'finished',
			waiting: null,
			step: 7,
			results: results(),
			record: { record_id: '2026-12-15_sensor_T-1', path: 'p', sha256: 's', kind: 'calibration', passed: true, sensitivity_mv_per_g: 10.0388, accepted: false }
		});
		const html = shown(app({ run }));
		const t = text(html);
		expect(html.match(/data-testid="sensor-result"/g)).toHaveLength(3);
		expect(t).toContain('✓ Pass');
		expect(t).toContain('◐ Pass (in guard band)');
		expect(t).toContain('4.0:1');
		expect(t).toContain('Calibration record 2026-12-15_sensor_T-1 written: 10.0388 mV/g; it passed, and no new sensitivity was accepted.');
		expect(t).toContain('This run makes a calibration against a reference standard');
		expect(html).toMatch(/data-testid="sensor-response"[^>]*data-from="results"/);
		expect(html).toContain('data-testid="sensor-new"');
		expect(html).not.toContain('data-testid="sensor-abort"');
	});
});
