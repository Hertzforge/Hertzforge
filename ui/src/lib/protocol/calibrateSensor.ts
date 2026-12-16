/**
 * Sensor calibration on the wire (schema/PROTOCOL.md, "Sensor Calibration"): the control service
 * compares an accelerometer with a reference gauge on the station's shaker. Configuring plans the
 * run and opens nothing; a person's acknowledgment comes before anything is driven, and nothing is
 * driven but on `calibrate.sensor.run`. The acknowledgment and the review of the sensitivity found
 * are a person's alone.
 */
import type { CalibrateStation, ChannelRef, Verdict } from './calibrate';

/** Event topics of sensor calibration. */
export const CALIBRATE_SENSOR_TOPICS = {
	state: 'calibrate.sensor.state'
} as const;

export type SensorMode = 'sensor_check' | 'comparison' | 'linearity';
export type SensorInterface = 'iepe' | 'voltage';
export type ReferenceClass = 'reference_standard' | 'calibrated_gauge' | 'working';
export type Arrangement = 'stacked_on_reference' | 'stacked_on_block' | 'side_by_side';

/** How a stated figure becomes a standard uncertainty. */
export type Distribution = { kind: 'rectangular' } | { kind: 'normal'; k: number } | { kind: 'standard' };

export interface StatedUncertainty {
	pct: number;
	distribution: Distribution;
}

/** The test sensor, as the record holds it. */
export interface SensorEntry {
	make?: string;
	model: string;
	serial: string;
	interface: SensorInterface;
	/** A built-in sensor specification's model, or a file of the data folder's `calibration/sensors/specs/`. */
	spec?: string;
}

export interface SensitivityPoint {
	hz: number;
	mv_per_g: number;
	phase_deg?: number;
}

/** The reference gauge, as the record holds it. */
export interface ReferenceEntry {
	make?: string;
	model: string;
	serial?: string;
	reference_class: ReferenceClass;
	certificate?: string;
	calibrated_on?: string;
	due_on?: string;
	/** One point (one value at the frequency it was calibrated at), or a table across frequency. */
	sensitivity: SensitivityPoint[];
	uncertainty?: StatedUncertainty;
	spec?: string;
	/** Its response away from a single value's frequency, ± percent, where no specification states it. */
	response_pct?: number;
	/** A working gauge: the record that set its sensitivity. */
	source_record?: string;
}

export interface MountingEntry {
	arrangement: Arrangement;
	torque_nm?: number;
	adapter?: string;
	relative_motion_pct?: number;
	relative_motion_statement?: string;
}

export interface SensorStationParams {
	reference_input?: string;
	test_input?: string;
	drive_output?: string;
	drive_limit_v: number;
	iepe?: boolean;
	station_record?: { record_id: string; gain_match_db: number } | null;
}

export interface SensorOptions {
	channel_swap?: boolean;
	remounts?: number;
	blocks?: number;
}

export interface SensorSettings {
	reference_hz?: number;
	level_g?: number;
	band_hz?: [number, number];
	linearity_levels_g?: number[];
	swap_at_band_ends?: boolean;
	swap_residual_pct?: number;
	side_motion_pct?: number;
	dut_transverse_pct?: number;
	reference_transverse_pct?: number;
	check_tolerance_pct?: number;
}

export interface SensorConfigureParams {
	mode: SensorMode;
	operator: string;
	ambient_c?: number;
	shaker?: string;
	sensor: SensorEntry;
	channel_mv_per_g?: number;
	reference: ReferenceEntry;
	mounting: MountingEntry;
	station: SensorStationParams;
	options?: SensorOptions;
	settings?: SensorSettings;
}

export type SensorConnection = 'direct' | 'swapped';
export type PointRole = 'reference' | 'response' | 'linearity' | 'remount';

export interface MeasurePoint {
	role: PointRole;
	hz: number;
	level_g: number;
	connection: SensorConnection;
	mount: number;
}

/** A step of the plan. */
export type SensorStep =
	| { kind: 'acknowledge' }
	| { kind: 'connect'; text: string; reference_input: ChannelRef; test_input: ChannelRef }
	| ({ kind: 'measure' } & MeasurePoint)
	| { kind: 'swap_cables'; text: string }
	| { kind: 'remount'; text: string; mount: number }
	| { kind: 'review' };

export interface SensorPlan {
	mode: SensorMode;
	steps: SensorStep[];
	swap_hz: number[];
	notes: string[];
}

export type SensorWaiting =
	| { kind: 'acknowledgment'; statements: string[] }
	| { kind: 'connection'; text: string; reference_input: ChannelRef; test_input: ChannelRef }
	| { kind: 'swap'; text: string }
	| { kind: 'remount'; text: string; mount: number }
	| { kind: 'review'; sensitivity_mv_per_g: number; as_found_mv_per_g: number | null; expanded_pct: number; verdict: Verdict }
	| { kind: 'nothing' }
	| { kind: 'finished' };

export interface Ratio {
	magnitude: number;
	phase_deg: number;
}

/** What the last measuring step did: `step` is one past the plan step measured. */
export interface SensorProgress {
	step: number;
	of: number;
	hz: number;
	/** The point's ratio as read, before the channel mismatch is taken out. */
	ratio: Ratio;
	coherence: number;
}

export interface Judged {
	error_pct: number;
	tolerance?: { lower: number; upper: number; source: string };
	terms: { name: string; value: number; distribution: Distribution }[];
	expanded_pct: number;
	tur?: number;
	verdict: Verdict;
}

export interface FrequencyPoint {
	hz: number;
	level_g: number;
	ratio: number;
	ratio_phase_deg: number;
	reference_mv_per_g: number;
	sensitivity_mv_per_g: number;
	/** The test sensor's phase to the motion, where the reference states its own. */
	phase_deg?: number;
	deviation_pct: number;
	deviation_db: number;
	coherence?: number;
	distortion_pct?: number;
	result: Judged;
}

export interface SensorResults {
	nominal_mv_per_g?: number;
	reference_point: FrequencyPoint;
	response: FrequencyPoint[];
	linearity?: {
		hz: number;
		levels: { level_g: number; sensitivity_mv_per_g: number }[];
		mean_mv_per_g: number;
		max_deviation_pct: number;
	};
}

export interface SensorRecordRef {
	record_id: string;
	path: string;
	sha256: string;
	/** `calibration` or `check`, set by the reference's class. */
	kind: string;
	passed: boolean;
	sensitivity_mv_per_g: number;
	accepted: boolean;
}

export type SensorRunState = 'configured' | 'running' | 'measuring' | 'finished' | 'aborted' | 'failed';

export interface SensorRun {
	run_id: string;
	mode: SensorMode;
	state: SensorRunState;
	waiting: SensorWaiting | null;
	acknowledged: boolean;
	step: number;
	steps: number;
	plan: SensorPlan | null;
	progress: SensorProgress | null;
	results: SensorResults | null;
	record: SensorRecordRef | null;
	run_folder: string | null;
	station: CalibrateStation;
	drive_limit_v: number;
	message: string;
	log_last: number;
}

/** No sensor calibration is configured. */
export interface SensorNone {
	run_id: null;
	state: 'none';
}

export type SensorState = SensorRun | SensorNone;

export function isSensorRun(s: SensorState | null): s is SensorRun {
	return s !== null && s.run_id !== null;
}

/** A raw point of the run's data: the plan's point and its ratio as read. */
export interface SensorRawPoint {
	point: MeasurePoint;
	ratio: Ratio;
	coherence: number;
	drive_v: number;
	peak_v: number;
}

export interface SensorResultsResult {
	run_id: string;
	state: SensorRunState;
	results: SensorResults | null;
	run_data: { points?: SensorRawPoint[] } | null;
	record: SensorRecordRef | null;
	run_folder: string | null;
	log: { seq: number; at: string; kind: string; text: string }[];
}
