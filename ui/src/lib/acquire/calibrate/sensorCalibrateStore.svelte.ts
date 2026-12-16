/**
 * Sensor calibration's working state, against the control service's `calibrate.sensor.*` methods
 * (schema/PROTOCOL.md, "Sensor Calibration").
 *
 * The station and the seat are the service's and shared with every test type; this store keeps the
 * operator's setup as typed (the sensor, the reference, the mounting, the station's side, the
 * options and settings), the run's state as the service sends it, each point's reading as it comes
 * in, and the verbs. The service holds every protection: it plans without opening anything, drives
 * nothing before a person's acknowledgment and nothing but on `calibrate.sensor.run`, and refuses
 * the acknowledgment and the review to an agent.
 */
import type { ServiceClient } from '$lib/protocol/client.svelte';
import {
	CALIBRATE_SENSOR_TOPICS,
	isSensorRun,
	type Arrangement,
	type ReferenceClass,
	type SensitivityPoint,
	type SensorConfigureParams,
	type SensorInterface,
	type SensorMode,
	type SensorProgress,
	type SensorResultsResult,
	type SensorRun,
	type SensorState
} from '$lib/protocol/calibrateSensor';
import { toRefusal, type Refusal } from '../words';
import { parseSensitivityTable } from './sensorCalibrateWords';

const SETUP_KEY = 'hertzforge.acquire.calibrate.sensor.setup.v1';

/** The operator's setup, as typed. */
export interface SensorDraft {
	mode: SensorMode;
	operator: string;
	ambient_c: string;
	shaker: string;
	sensor_make: string;
	sensor_model: string;
	sensor_serial: string;
	sensor_interface: SensorInterface;
	sensor_spec: string;
	/** The sensitivity the test sensor's channel row holds, mV/g. */
	channel_mv_per_g: string;
	ref_make: string;
	ref_model: string;
	ref_serial: string;
	ref_class: ReferenceClass;
	ref_certificate: string;
	ref_calibrated_on: string;
	ref_due_on: string;
	/** One sensitivity at one frequency, or a table across frequency. */
	ref_form: 'single' | 'table';
	ref_mv_per_g: string;
	ref_hz: string;
	ref_table: string;
	ref_uncertainty_pct: string;
	/** A tolerance with no confidence level (rectangular), or an expanded uncertainty at k. */
	ref_distribution: 'rectangular' | 'normal';
	ref_k: string;
	ref_spec: string;
	ref_response_pct: string;
	ref_source_record: string;
	arrangement: Arrangement;
	torque_nm: string;
	adapter: string;
	relative_motion_pct: string;
	relative_motion_statement: string;
	reference_input: string;
	test_input: string;
	drive_output: string;
	drive_limit_v: string;
	/** The station calibration in force, by record id; blank for none. */
	station_record: string;
	gain_match_db: string;
	channel_swap: boolean;
	remounts: string;
	blocks: string;
	reference_hz: string;
	level_g: string;
	band_lo_hz: string;
	band_hi_hz: string;
	linearity_levels_g: string;
	swap_at_band_ends: boolean;
	swap_residual_pct: string;
	side_motion_pct: string;
	dut_transverse_pct: string;
	reference_transverse_pct: string;
	check_tolerance_pct: string;
}

export function defaultSensorDraft(): SensorDraft {
	return {
		mode: 'comparison',
		operator: '',
		ambient_c: '',
		shaker: '',
		sensor_make: '',
		sensor_model: '',
		sensor_serial: '',
		sensor_interface: 'iepe',
		sensor_spec: '',
		channel_mv_per_g: '',
		ref_make: '',
		ref_model: '',
		ref_serial: '',
		ref_class: 'calibrated_gauge',
		ref_certificate: '',
		ref_calibrated_on: '',
		ref_due_on: '',
		ref_form: 'single',
		ref_mv_per_g: '',
		ref_hz: '100',
		ref_table: '',
		ref_uncertainty_pct: '',
		ref_distribution: 'rectangular',
		ref_k: '2',
		ref_spec: '',
		ref_response_pct: '',
		ref_source_record: '',
		arrangement: 'stacked_on_reference',
		torque_nm: '',
		adapter: '',
		relative_motion_pct: '',
		relative_motion_statement: '',
		reference_input: '',
		test_input: '',
		drive_output: '',
		drive_limit_v: '',
		station_record: '',
		gain_match_db: '',
		channel_swap: true,
		remounts: '0',
		blocks: '4',
		reference_hz: '',
		level_g: '',
		band_lo_hz: '',
		band_hi_hz: '',
		linearity_levels_g: '',
		swap_at_band_ends: true,
		swap_residual_pct: '',
		side_motion_pct: '',
		dut_transverse_pct: '',
		reference_transverse_pct: '',
		check_tolerance_pct: ''
	};
}

const CHOICES: Partial<Record<keyof SensorDraft, readonly string[]>> = {
	mode: ['sensor_check', 'comparison', 'linearity'],
	sensor_interface: ['iepe', 'voltage'],
	ref_class: ['reference_standard', 'calibrated_gauge', 'working'],
	ref_form: ['single', 'table'],
	ref_distribution: ['rectangular', 'normal'],
	arrangement: ['stacked_on_reference', 'stacked_on_block', 'side_by_side']
};

/** A draft from what was kept, with anything missing or wrong at its default. */
export function loadSensorDraft(raw: string | null): SensorDraft {
	const d = defaultSensorDraft();
	if (!raw) return d;
	try {
		const o = JSON.parse(raw) as Record<string, unknown>;
		if (!o || typeof o !== 'object') return d;
		const out = d as unknown as Record<string, unknown>;
		for (const k of Object.keys(d) as (keyof SensorDraft)[]) {
			const v = o[k];
			if (typeof v !== typeof d[k]) continue;
			const allowed = CHOICES[k];
			if (allowed && !allowed.includes(v as string)) continue;
			out[k] = v;
		}
		return d;
	} catch {
		return d;
	}
}

function number(text: string): number | null {
	const t = text.trim();
	if (t === '') return null;
	const v = Number(t);
	return Number.isFinite(v) ? v : null;
}

/** Whether the text is a number above zero. */
function positive(text: string): boolean {
	const v = number(text);
	return v !== null && v > 0;
}

/** A list of numbers typed with commas or spaces, or null when one is not a number. */
function numbers(text: string): number[] | null {
	const cells = text.split(/[\s,;]+/).filter((c) => c !== '');
	const v = cells.map(Number);
	return v.some((x) => !Number.isFinite(x)) ? null : v;
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** The reference's sensitivity as the draft gives it: one point or the table's. */
export function draftReferencePoints(d: SensorDraft): SensitivityPoint[] {
	if (d.ref_form === 'table') return parseSensitivityTable(d.ref_table).points;
	const s = number(d.ref_mv_per_g);
	const hz = number(d.ref_hz);
	return s !== null && hz !== null && s > 0 && hz > 0 ? [{ hz, mv_per_g: s }] : [];
}

/** Why the draft cannot be sent as it is, or null. The service checks the plan itself. */
export function sensorDraftProblem(d: SensorDraft): string | null {
	if (!d.operator.trim()) return 'A sensor calibration names its operator, for the record.';
	if (!d.sensor_model.trim() || !d.sensor_serial.trim()) return 'Enter the test sensor’s model and serial.';
	if (!d.ref_model.trim()) return 'Enter the reference gauge’s model.';
	if (d.ref_form === 'single') {
		if (!positive(d.ref_mv_per_g)) return 'Enter the reference’s sensitivity, mV/g, from its certificate or card.';
		if (!positive(d.ref_hz)) return 'Enter the frequency the reference’s sensitivity was calibrated at, Hz.';
	} else {
		const t = parseSensitivityTable(d.ref_table);
		if (t.problem) return t.problem;
	}
	if (d.ref_class === 'working' && !d.ref_source_record.trim()) return 'A working gauge names the record that set its sensitivity.';
	for (const [v, what] of [
		[d.ref_calibrated_on, 'The reference’s calibration date'],
		[d.ref_due_on, 'The reference’s due date']
	] as const) {
		if (v.trim() && !DATE.test(v.trim())) return `${what} is written YYYY-MM-DD.`;
	}
	if (d.ref_uncertainty_pct.trim() && !positive(d.ref_uncertainty_pct)) return 'The reference’s uncertainty is a positive percentage.';
	if (d.ref_distribution === 'normal' && d.ref_uncertainty_pct.trim() && !positive(d.ref_k)) return 'An expanded uncertainty gives its coverage factor k.';
	if (!d.drive_limit_v.trim()) return 'Enter the drive limit: the largest drive the shaker may take, volts peak.';
	if (!positive(d.drive_limit_v)) return 'The drive limit is a positive number of volts peak.';
	const gain = number(d.gain_match_db);
	if (d.station_record && (gain === null || gain < 0)) return 'Enter the two inputs’ gain match from the station record, ± dB.';
	const nums: [string, string][] = [
		[d.ambient_c, 'The ambient temperature'],
		[d.channel_mv_per_g, 'The channel table’s sensitivity'],
		[d.ref_response_pct, 'The reference’s response figure'],
		[d.torque_nm, 'The torque'],
		[d.relative_motion_pct, 'The relative motion'],
		[d.remounts, 'The number of remounts'],
		[d.blocks, 'The number of blocks'],
		[d.reference_hz, 'The reference frequency'],
		[d.level_g, 'The level'],
		[d.band_lo_hz, 'The band’s low end'],
		[d.band_hi_hz, 'The band’s high end'],
		[d.swap_residual_pct, 'The swap’s residual'],
		[d.side_motion_pct, 'The shaker’s side motion'],
		[d.dut_transverse_pct, 'The test sensor’s transverse sensitivity'],
		[d.reference_transverse_pct, 'The reference’s transverse sensitivity'],
		[d.check_tolerance_pct, 'The check’s tolerance']
	];
	for (const [v, what] of nums) if (v.trim() && number(v) === null) return `${what} is a number.`;
	const whole = (v: string, least: number) => {
		const n = number(v);
		return v.trim() === '' || (n !== null && Number.isInteger(n) && n >= least);
	};
	if (!whole(d.remounts, 0)) return 'The number of remounts is a whole number, 0 or more.';
	if (!whole(d.blocks, 2)) return 'Each point averages 2 blocks or more.';
	if ((d.band_lo_hz.trim() === '') !== (d.band_hi_hz.trim() === '')) return 'Enter both ends of the band, or neither.';
	if (d.band_lo_hz.trim() && !((number(d.band_lo_hz) ?? 0) < (number(d.band_hi_hz) ?? 0))) return 'The band’s low end is below its high end.';
	if (d.linearity_levels_g.trim() && numbers(d.linearity_levels_g) === null) return 'The linearity levels are numbers of g, separated by commas.';
	return null;
}

/** The setup as the service takes it: blanks left out, so the procedure's defaults stand. */
export function toSensorConfigure(d: SensorDraft): SensorConfigureParams {
	const put = <T extends object>(o: T, k: keyof T & string, text: string) => {
		const v = number(text);
		if (v !== null) (o as Record<string, unknown>)[k] = v;
	};
	const txt = (s: string) => s.trim();
	const sensor: SensorConfigureParams['sensor'] = { model: txt(d.sensor_model), serial: txt(d.sensor_serial), interface: d.sensor_interface };
	if (txt(d.sensor_make)) sensor.make = txt(d.sensor_make);
	if (txt(d.sensor_spec)) sensor.spec = txt(d.sensor_spec);

	const reference: SensorConfigureParams['reference'] = { model: txt(d.ref_model), reference_class: d.ref_class, sensitivity: draftReferencePoints(d) };
	if (txt(d.ref_make)) reference.make = txt(d.ref_make);
	if (txt(d.ref_serial)) reference.serial = txt(d.ref_serial);
	if (txt(d.ref_certificate)) reference.certificate = txt(d.ref_certificate);
	if (txt(d.ref_calibrated_on)) reference.calibrated_on = txt(d.ref_calibrated_on);
	if (txt(d.ref_due_on)) reference.due_on = txt(d.ref_due_on);
	const u = number(d.ref_uncertainty_pct);
	if (u !== null) reference.uncertainty = { pct: u, distribution: d.ref_distribution === 'normal' ? { kind: 'normal', k: number(d.ref_k) ?? 2 } : { kind: 'rectangular' } };
	if (txt(d.ref_spec)) reference.spec = txt(d.ref_spec);
	put(reference, 'response_pct', d.ref_response_pct);
	if (d.ref_class === 'working' && txt(d.ref_source_record)) reference.source_record = txt(d.ref_source_record);

	const mounting: SensorConfigureParams['mounting'] = { arrangement: d.arrangement };
	put(mounting, 'torque_nm', d.torque_nm);
	if (txt(d.adapter)) mounting.adapter = txt(d.adapter);
	put(mounting, 'relative_motion_pct', d.relative_motion_pct);
	if (txt(d.relative_motion_statement)) mounting.relative_motion_statement = txt(d.relative_motion_statement);

	const station: SensorConfigureParams['station'] = { drive_limit_v: number(d.drive_limit_v) ?? 0 };
	if (txt(d.reference_input)) station.reference_input = txt(d.reference_input);
	if (txt(d.test_input)) station.test_input = txt(d.test_input);
	if (txt(d.drive_output)) station.drive_output = txt(d.drive_output);
	if (d.station_record) station.station_record = { record_id: d.station_record, gain_match_db: number(d.gain_match_db) ?? 0 };

	const options: NonNullable<SensorConfigureParams['options']> = { channel_swap: d.channel_swap };
	put(options, 'remounts', d.remounts);
	put(options, 'blocks', d.blocks);

	const settings: NonNullable<SensorConfigureParams['settings']> = {};
	put(settings, 'reference_hz', d.reference_hz);
	put(settings, 'level_g', d.level_g);
	const lo = number(d.band_lo_hz);
	const hi = number(d.band_hi_hz);
	if (lo !== null && hi !== null) settings.band_hz = [lo, hi];
	const levels = d.linearity_levels_g.trim() ? numbers(d.linearity_levels_g) : null;
	if (levels && levels.length) settings.linearity_levels_g = levels;
	if (d.channel_swap && d.mode === 'comparison') settings.swap_at_band_ends = d.swap_at_band_ends;
	put(settings, 'swap_residual_pct', d.swap_residual_pct);
	put(settings, 'side_motion_pct', d.side_motion_pct);
	put(settings, 'dut_transverse_pct', d.dut_transverse_pct);
	put(settings, 'reference_transverse_pct', d.reference_transverse_pct);
	put(settings, 'check_tolerance_pct', d.check_tolerance_pct);

	const out: SensorConfigureParams = { mode: d.mode, operator: txt(d.operator), sensor, reference, mounting, station, options, settings };
	put(out, 'ambient_c', d.ambient_c);
	if (txt(d.shaker)) out.shaker = txt(d.shaker);
	put(out, 'channel_mv_per_g', d.channel_mv_per_g);
	return out;
}

function storage(): Storage | null {
	try {
		return typeof window === 'undefined' ? null : window.localStorage;
	} catch {
		return null;
	}
}

/** The part of the service client the store uses. */
export type SensorCalibrateClient = Pick<ServiceClient, 'request' | 'on'>;

export class SensorCalibrateStore {
	/** Which of the Calibrate screen's tabs is shown: the station's, or this one. */
	tab = $state<'station' | 'accelerometer'>('station');
	draft = $state<SensorDraft>(defaultSensorDraft());
	status = $state.raw<SensorState | null>(null);
	/** Each measuring step's reading as it came in, by the plan step's index. */
	readings = $state.raw<Record<number, SensorProgress>>({});
	busy = $state<string | null>(null);
	refusal = $state.raw<Refusal | null>(null);
	syncError = $state<string | null>(null);
	/** A run put aside for a new setup: the service keeps it until the next is configured. */
	dismissed = $state<string | null>(null);
	/** The setup the run was configured with, for the readings' reference sensitivity. */
	sent = $state.raw<SensorConfigureParams | null>(null);

	private readonly local: Storage | null;

	constructor(
		readonly control: SensorCalibrateClient,
		options: { local?: Storage | null } = {}
	) {
		this.local = options.local === undefined ? storage() : options.local;
		try {
			this.draft = loadSensorDraft(this.local?.getItem(SETUP_KEY) ?? null);
		} catch {
			this.draft = defaultSensorDraft();
		}
		this.control.on(CALIBRATE_SENSOR_TOPICS.state, (d) => this.follow(d as unknown as SensorState));
	}

	/** The run the service holds and this screen shows, or null. */
	get run(): SensorRun | null {
		const s = this.status;
		return isSensorRun(s) && s.run_id !== this.dismissed ? s : null;
	}

	get isLive(): boolean {
		const s = isSensorRun(this.status) ? this.status.state : null;
		return s === 'running' || s === 'measuring';
	}

	/** The reference's sensitivity points the readings are shown against. */
	get referencePoints(): SensitivityPoint[] {
		return this.sent?.reference.sensitivity ?? draftReferencePoints(this.draft);
	}

	/** Take a state the service sent: a new run starts with no readings; a reading is kept by its step. */
	private follow(s: SensorState): void {
		const was = isSensorRun(this.status) ? this.status.run_id : null;
		if (!isSensorRun(s) || s.run_id !== was) this.readings = {};
		this.status = s;
		if (isSensorRun(s) && s.progress && s.progress.step > 0) {
			const at = s.progress.step - 1;
			const had = this.readings[at];
			if (!had || had.hz !== s.progress.hz || had.ratio.magnitude !== s.progress.ratio.magnitude) this.readings = { ...this.readings, [at]: s.progress };
		}
	}

	/** Keep the draft for the next session. */
	keep(): void {
		try {
			this.local?.setItem(SETUP_KEY, JSON.stringify(this.draft));
		} catch {
			/* storage refused; the draft just does not persist */
		}
	}

	async sync(): Promise<void> {
		try {
			const s = await this.control.request<SensorState>('calibrate.sensor.state');
			this.follow(s);
			this.syncError = null;
			if (isSensorRun(s)) await this.loadReadings();
		} catch (err) {
			this.syncError = toRefusal('Read the control service', err).message;
		}
	}

	/** The readings already measured, from the run's data: the k-th point read is the k-th measuring step. */
	async loadReadings(): Promise<void> {
		const run = this.run;
		if (!run?.plan) return;
		let r: SensorResultsResult;
		try {
			r = await this.control.request<SensorResultsResult>('calibrate.sensor.results');
		} catch {
			return;
		}
		const points = r.run_data?.points ?? [];
		const steps = run.plan.steps.map((s, i) => (s.kind === 'measure' ? i : -1)).filter((i) => i >= 0);
		const out: Record<number, SensorProgress> = { ...this.readings };
		points.forEach((p, k) => {
			const at = steps[k];
			if (at === undefined || out[at]) return;
			out[at] = { step: at + 1, of: run.steps, hz: p.point.hz, ratio: p.ratio, coherence: p.coherence };
		});
		this.readings = out;
	}

	private async act<T>(verb: string, method: string, params: Record<string, unknown> = {}): Promise<T | null> {
		this.busy = verb;
		this.refusal = null;
		try {
			return await this.control.request<T>(method, params);
		} catch (err) {
			this.refusal = toRefusal(verb, err);
			return null;
		} finally {
			this.busy = null;
		}
	}

	private take(s: SensorState | null): boolean {
		if (s === null) return false;
		this.follow(s);
		return true;
	}

	/** Plan the run from the setup: nothing is opened or driven. A refusal says why in words. */
	async configure(): Promise<boolean> {
		this.keep();
		const params = toSensorConfigure(this.draft);
		const s = await this.act<SensorState>('Plan the Run', 'calibrate.sensor.configure', { ...params });
		if (s === null) return false;
		this.sent = params;
		this.dismissed = null;
		this.readings = {};
		return this.take(s);
	}

	async acknowledge(statements: string[]): Promise<boolean> {
		return this.take(await this.act<SensorState>('Acknowledge', 'calibrate.sensor.acknowledge', { statements }));
	}

	/** The connection, the swap or the remount waited on is made. */
	async confirm(verb = 'Confirm'): Promise<boolean> {
		return this.take(await this.act<SensorState>(verb, 'calibrate.sensor.confirm'));
	}

	/** Measure every step up to the next a person takes. */
	async measure(): Promise<boolean> {
		return this.take(await this.act<SensorState>('Measure', 'calibrate.sensor.run', { all: true }));
	}

	async review(accept: boolean): Promise<boolean> {
		return this.take(await this.act<SensorState>(accept ? 'Accept the Sensitivity' : 'Keep the Sensitivity in Use', 'calibrate.sensor.review', { accept }));
	}

	/** The measurement under way ramps to zero; the acknowledgment is asked again. */
	async interrupt(): Promise<boolean> {
		return this.take(await this.act<SensorState>('Interrupt', 'calibrate.sensor.interrupt'));
	}

	/** The station's emergency stop, and the run ends. */
	async abort(): Promise<boolean> {
		return this.take(await this.act<SensorState>('Abort', 'calibrate.sensor.abort'));
	}

	/** Put the run shown aside and go back to the setup. Only a run that is not live. */
	dismiss(): void {
		if (this.isLive) return;
		const r = this.run;
		if (r) this.dismissed = r.run_id;
		this.refusal = null;
	}
}
