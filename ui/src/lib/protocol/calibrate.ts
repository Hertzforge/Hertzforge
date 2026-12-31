/**
 * Station calibration on the wire (schema/PROTOCOL.md, "Station Calibration"): the control service
 * runs the calibration procedure on the selected station against a reference meter. The drive
 * outputs are calibrated against the meter, and a calibrated output then calibrates the inputs. A
 * run waits on a person for the acknowledgment, each connection, a device's limits and the review
 * of corrections; the acknowledgment and the review are a person's alone.
 */

/** Event topics of station calibration. */
export const CALIBRATE_TOPICS = {
	state: 'calibrate.state'
} as const;

export type CalibrateMode = 'calibrate' | 'verify' | 'quick_check';

export interface CalibrateSetup {
	mode: CalibrateMode;
	/** The reference meter: an instrument of the station's list. Left out on the simulator for the bench's own. */
	meter?: string | null;
	/** The output that feeds the inputs, `device/channel`; the first output when left out. */
	source?: string | null;
	operator?: string | null;
	ambient_c?: number | null;
	warm_up_min?: number | null;
}

/** What a calibration can name, from a scan that opens nothing (`calibrate.choices`). */
export interface CalibrateChoices {
	/** The reference meters of the station's instrument list. `connected` is null for one not on USB. */
	meters: { name: string; title: string | null; connected: boolean | null }[];
	/** Instruments found on USB that the instrument list does not have. */
	not_listed: { title: string; usb: string }[];
	/** The selected station's outputs, `device/channel`. */
	outputs: string[];
	/** The simulator's own meter answers when none is named. */
	bench_meter: boolean;
}

export interface ChannelRef {
	device_id: string;
	channel: string;
	direction: 'input' | 'output';
}

export interface CalibrateStationChannel {
	channel: string;
	product: string;
	range_v: number;
	coupling: 'dc' | 'ac' | null;
}

export interface CalibrateStation {
	kind: 'sim' | 'ni' | 'dt9837';
	devices: { device_id: string; product: string; serial: string }[];
	outputs: CalibrateStationChannel[];
	inputs: CalibrateStationChannel[];
	rate_hz: number;
}

export interface Correction {
	gain: number;
	offset_v: number;
}

export interface Proposal {
	channel: ChannelRef;
	range_v: number;
	coupling: 'dc' | 'ac' | null;
	/** Null when the channel is not corrected; `reason` says why. */
	correction: Correction | null;
	replaces: Correction | null;
	reason: string;
}

export type CalibrateWaiting =
	| { kind: 'acknowledgment'; statements: string[] }
	| { kind: 'limits'; product: string }
	| { kind: 'connection'; text: string; outputs: ChannelRef[]; inputs: ChannelRef[] }
	| { kind: 'review'; proposals: Proposal[] }
	| { kind: 'nothing' }
	| { kind: 'finished' };

export type Verdict = 'pass' | 'conditional_pass' | 'conditional_fail' | 'fail' | 'indication';

export interface Measurement {
	reference?: number | null;
	station: number;
	error: number;
	expanded: number;
	tur?: number | null;
	verdict: Verdict;
}

export interface Point {
	channel: ChannelRef;
	quantity: 'dc_voltage' | 'ac_voltage';
	range_v: number;
	coupling?: 'dc' | 'ac';
	hz?: number;
	nominal: number;
	tolerance?: { lower: number; upper: number; source: string } | null;
	as_found: Measurement;
	as_left?: Measurement | null;
}

export type CalibrateRunState = 'configured' | 'running' | 'measuring' | 'finished' | 'stopped' | 'aborted' | 'failed';

export interface CalibrateRecordRef {
	record_id: string;
	path: string;
	sha256: string;
	passed: boolean;
	due_on: string | null;
}

export interface CalibrateRun {
	run_id: string;
	mode: CalibrateMode;
	state: CalibrateRunState;
	waiting: CalibrateWaiting | null;
	meter_waiting: boolean;
	acknowledged: boolean;
	step: number;
	steps: number;
	plan: { steps: number; missing_specs: string[]; notes: string[] } | null;
	points: Point[] | null;
	proposals: Proposal[] | null;
	record: CalibrateRecordRef | null;
	station: CalibrateStation;
	message: string;
	log_last: number;
	decided?: Proposal[];
	version?: number;
}

/** No calibration is configured. */
export interface CalibrateNone {
	run_id: null;
	state: 'none';
}

export type CalibrateState = CalibrateRun | CalibrateNone;

export function isCalibrateRun(s: CalibrateState | null): s is CalibrateRun {
	return s !== null && s.run_id !== null;
}

export interface CalibratePlanResult {
	mode: CalibrateMode;
	plan: { steps: ({ kind: string } & Record<string, unknown>)[]; missing_specs: string[]; notes: string[] };
	station: CalibrateStation;
	meter: { identity: string; reference: Record<string, unknown> | null };
	corrections_in_force: unknown[];
	notes: string[];
}

export interface CalibrateRecordRow {
	record_id: string;
	kind: 'calibration' | 'verification';
	date: string;
	due_on: string | null;
	passed: boolean;
	operator: string;
	sha256: string;
	path: string;
	simulated: boolean;
}

export interface CalibrateRecords {
	records: CalibrateRecordRow[];
	simulated: CalibrateRecordRow[];
	unusable: { path: string; why: string }[];
}
