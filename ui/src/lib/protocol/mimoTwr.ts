/**
 * MIMO TWR on the wire (schema/PROTOCOL.md, "MIMO TWR"): time waveform replication at several
 * control channels with several drives, one whole record at a time, the loop closed between plays.
 * The run's law is chosen from the control-law catalog's `twr_mimo` world. Where a part of the wire
 * is TWR's or MIMO Shock's, the type is theirs. Draft: no `mimo_twr.*` method is served yet.
 */
import type { LevelsOff } from './levelsOff';
import type {
	ClockDomain,
	DataSource,
	LadderMode,
	LogEntry,
	ReportItem,
	RunRecordRef,
	StationRef,
	View
} from './types';
import type { LawEntry, MimoShape } from './mimo';
import type { ShockLawChoice } from './shock';
import type { TwrOutcome, TwrRefusalReason, TwrSubscribeResult } from './twr';

/** Event topics of MIMO TWR. */
export const MIMO_TWR_TOPICS = {
	state: 'mimo_twr.state',
	log: 'mimo_twr.log',
	live: 'mimo_twr.live',
	data: 'mimo_twr.data'
} as const;

/** The law world MIMO TWR's laws are listed under. */
export const MIMO_TWR_WORLD = 'twr_mimo';

/** The built-in laws, the default first. */
export const MIMO_TWR_BUILTIN_LAWS = ['matrix', 'gradient', 'paired'] as const;

/** The law check a law, a file or a built-in, must have passed, at this version, to drive hardware. */
export const MIMO_TWR_CHECK_VERSION = 'mimo-twr-check 8';

/** The built-in laws that run on the simulator only, whatever their check record. */
export const MIMO_TWR_SIMULATOR_ONLY = ['gradient', 'paired'] as const;

/** Refusals of the `mimo_twr.*` methods: TWR's, and the law's refusals of the run. */
export type MimoTwrRefusalReason =
	| TwrRefusalReason
	| 'law_shape_not_accepted'
	| 'law_record_too_long'
	| 'law_segmenting_not_accepted'
	| 'law_file_over_cap'
	| 'ceiling_missing'
	| 'unseen_guard_off'
	| 'choice_not_offered'
	| 'station_changed'
	| 'law_over_budget';

/**
 * A MIMO TWR law's catalog entry (PROTOCOL.md, "Control Laws"). The section names `shapes` only;
 * the rest are the facts the laws crate keeps for every entry (`changes_model`, `max_record_len`,
 * `segmented`, and a built-in law's stated `limits`). They are optional here until the section
 * names them: a screen shows them when an entry carries them.
 */
export type MimoTwrLawEntry = Omit<LawEntry, 'world' | 'shapes'> & {
	world: typeof MIMO_TWR_WORLD;
	shapes: MimoShape[];
	/** The law moves its own model from play to play, and is not held to its whole-record form. */
	changes_model?: boolean;
	/** The longest record, in frames, the law takes. */
	max_record_len?: number;
	/** The law accepts a record split into segments, one call each. */
	segmented?: boolean;
	/** A built-in law's stated limit, in plain words; null for a law file. */
	limits?: string | null;
};

// ---- References ----

/** Why a reference set was refused. */
export type MimoTwrReferenceRule =
	| 'sha256_invalid'
	| 'rate_invalid'
	| 'length_invalid'
	| 'columns_invalid'
	| 'wrong_length'
	| 'non_finite'
	| 'ends_not_at_rest';

export interface MimoTwrColumnAssignment {
	/** The column's name in the set. */
	column: string;
	/** The control or monitor channel it is the reference of; null for nothing. */
	channel: string | null;
}

export interface MimoTwrReferenceSelection {
	sha256: string;
	columns: MimoTwrColumnAssignment[];
}

/**
 * Not in PROTOCOL.md yet: the section says a set is "imported once" and stored under its SHA-256,
 * but names no method. The shell sends `mimo_twr.reference.import {"path"}` (a set's folder, or
 * its `reference_set.json`, as the analysis side's converter writes it; files reach the service
 * by path, as law files do) and reads back the set's facts below. Refusals are the reference
 * checks' (`MimoTwrReferenceRule`), with `column` when one column is at fault.
 */
export const MIMO_TWR_REFERENCE_IMPORT = 'mimo_twr.reference.import';

export interface MimoTwrReferenceImportParams {
	path: string;
}

export interface MimoTwrReferenceColumn {
	name: string;
	unit: string;
	/** Largest magnitude about the mean, in the column's unit. */
	peak: number;
	/** Rms about the mean, in the column's unit. */
	rms: number;
}

export interface MimoTwrReferenceFacts {
	sha256: string;
	rate_hz: number;
	frames: number;
	columns: MimoTwrReferenceColumn[];
	/** Where it was imported from, as given. */
	path: string;
}

export interface MimoTwrReferenceImportResult {
	reference: MimoTwrReferenceFacts;
}

// ---- Configuration ----

export type MimoTwrChannelRole = 'control' | 'monitor' | 'limit' | 'drive';

export interface MimoTwrLimitBound {
	/** About the mean, in the channel's units; null for none. */
	peak: number | null;
	running_rms: number | null;
	rms_window_s: number;
}

export interface MimoTwrChannel {
	/** The channel table id. */
	channel: string;
	role: MimoTwrChannelRole;
	/** A control's weight, 0 or more (default 1). */
	weight?: number | null;
	/** A control's own gate, percent. */
	gate_pct?: number | null;
	/** A drive's ceiling at full level, V pk. */
	ceiling_vpk?: number | null;
	/** A limit channel's bounds. */
	limit?: MimoTwrLimitBound | null;
}

export interface MimoTwrConditioning {
	remove_mean: boolean;
	highpass_hz: number | null;
	fix_ends: boolean;
	lead_in_s: number;
	lead_out_s: number;
}

export interface MimoTwrIdentification {
	/** A power of two up to 16384; null for the smallest giving 1 Hz or finer. */
	grid_points: number | null;
	coherence_floor: number;
	level_db: number;
	max_drive_vrms: number;
}

export interface MimoTwrPredictionSettings {
	judge_reachable: boolean;
	peak_velocity: number | null;
	displacement_pkpk: number | null;
}

export type MimoTwrRepeats =
	| { kind: 'once' }
	| { kind: 'count'; count: number }
	| { kind: 'duration'; duration_s: number };

export interface MimoTwrLadder extends LevelsOff {
	rungs_db: number[];
	mode: LadderMode;
	max_plays_per_rung: number;
	repeats: MimoTwrRepeats;
	correct_between_repeats: boolean;
	end_on_repeat_miss: boolean;
}

export interface MimoTwrTolerances {
	gate_pct: number;
	envelope_alarm_frac: number;
	envelope_abort_frac: number;
	envelope_points_out: number;
}

export interface MimoTwrLimits {
	max_peak_rise_db: number;
	max_line_rise_db: number;
	first_drive_ratio: number;
	divergence_plays: number;
	law_misses: number;
	/** The unseen drive's alarm and stop on its share of the whole drive's energy, percent; null is off. Judged on every setup: drive outside the band, DC included, always; in-band drive the controls do not see with more drives than controls only. */
	unseen_share_alarm_pct: number | null;
	unseen_share_stop_pct: number | null;
	/** The unseen drive's alarm and stop on its peak on any drive, percent of that drive's ceiling; null is off. */
	unseen_peak_alarm_pct: number | null;
	unseen_peak_stop_pct: number | null;
}

/** The protocol's tolerances when a configuration leaves them out: 1 point out, the first sample over the abort band (A-20). */
export const MIMO_TWR_DEFAULT_TOLERANCES: MimoTwrTolerances = { gate_pct: 10, envelope_alarm_frac: 0.25, envelope_abort_frac: 0.5, envelope_points_out: 1 };

/** The protocol's guards when a configuration leaves them out: the first drive may predict twice the reference's peak. */
export const MIMO_TWR_DEFAULT_LIMITS: MimoTwrLimits = {
	max_peak_rise_db: 10,
	max_line_rise_db: 10,
	first_drive_ratio: 2,
	divergence_plays: 3,
	law_misses: 3,
	unseen_share_alarm_pct: 5,
	unseen_share_stop_pct: 20,
	unseen_peak_alarm_pct: 10,
	unseen_peak_stop_pct: 25
};

export interface MimoTwrConfig {
	title: string;
	fs_hz: number;
	channels: MimoTwrChannel[];
	reference: MimoTwrReferenceSelection;
	conditioning: MimoTwrConditioning;
	identification: MimoTwrIdentification;
	prediction: MimoTwrPredictionSettings;
	ladder: MimoTwrLadder;
	law: ShockLawChoice;
	tolerances: MimoTwrTolerances;
	limits: MimoTwrLimits;
	operator?: string;
	article?: unknown;
	notes?: string;
	specification?: unknown;
	record?: { streams: boolean };
	/** Key, label and value rows, as TWR's and MIMO Shock's are. */
	metadata?: { key: string; label: string; value: string }[];
	/** The band the errors and the identification are judged over, Hz; the reference's band when unset. */
	band_hz?: [number, number];
}

export interface MimoTwrConfigureParams {
	config: MimoTwrConfig;
	dry_run?: boolean;
}

export type MimoTwrReportItem = Omit<ReportItem, 'reason'> & { reason: string };

export interface MimoTwrGrid {
	fs_hz: number;
	record_len: number;
	df_hz: number;
	record_s: number;
	section_start: number;
	section_len: number;
	/** The station's own rate rather than the asked one. */
	actual?: boolean;
}

export interface MimoTwrSegmenting {
	segment_len: number;
	overlap: number;
	count: number;
}

export interface MimoTwrDerived {
	grid: MimoTwrGrid;
	grid_points: number;
	grid_df_hz: number;
	/** The segments a law file would be called in; null when one call takes the record. */
	segmenting: MimoTwrSegmenting | null;
	identification_s: number;
}

export interface MimoTwrConfigureResult {
	state: MimoTwrState;
	derived: MimoTwrDerived;
	warnings: MimoTwrReportItem[];
	start_waits?: MimoTwrStartWait[];
}

/** One thing Start would refuse the run for as the station stands; the same words are among the warnings. */
export interface MimoTwrStartWait {
	reason: string;
	message: string;
}

export interface MimoTwrDryRunResult {
	errors: MimoTwrReportItem[];
	warnings: MimoTwrReportItem[];
	derived: MimoTwrDerived | null;
	/** All that holds Start on the station now; absent from an older service. */
	start_waits?: MimoTwrStartWait[];
	views: View[];
}

export interface MimoTwrConfigResult {
	run_id: string;
	config: MimoTwrConfig;
	derived: MimoTwrDerived;
	views: View[];
}

export interface MimoTwrArmParams {
	override_ack?: string;
}

export type MimoTwrLevelParams = { delta_db: number } | { rung: number };

export interface MimoTwrLevelResult {
	level_db: number;
}

// ---- The prediction and its hold ----

export type MimoTwrHoldAnswer =
	| { channel: string; choice: 'judge_reachable' }
	| { channel: string; choice: 'widen_tolerance'; gate_pct: number };

export interface MimoTwrResolveHoldParams {
	answers: MimoTwrHoldAnswer[];
}

export interface MimoTwrControlPrediction {
	channel: string;
	/** The part of the reference the drives cannot reach on the lines the model trusts for this control, percent of its rms. The hold and a widened gate are judged on it. */
	unreachable_pct: number;
	/** The part of the reference on lines the model does not trust for this control, percent of its rms: the reachable reference is zero there. */
	untrusted_pct: number;
	/** The two together, percent of the reference's rms (their squares add). */
	unreachable_total_pct: number;
	gate_pct: number;
	held: boolean;
	peak_velocity: number | null;
	displacement_pkpk: number | null;
	note: string | null;
	/** The hold's answer for this control, once given. */
	choice?: 'judge_reachable' | 'widen_tolerance';
}

export interface MimoTwrDrivePrediction {
	channel: string;
	peak_v: number;
	rms_v: number;
	ceiling_v: number;
	over_ceiling: boolean;
}

export interface MimoTwrPrediction {
	held: boolean;
	grid_df_hz: number;
	trusted_pct: number;
	condition_max: number;
	controls: MimoTwrControlPrediction[];
	drives: MimoTwrDrivePrediction[];
}

// ---- Run state ----

export type MimoTwrRunState =
	| 'unconfigured'
	| 'configured'
	| 'blocked'
	| 'armed'
	| 'running'
	| 'review'
	| 'held'
	| 'stopping'
	| 'finished';

export type MimoTwrPhase =
	| 'idle'
	| 'feasibility_blocked'
	| 'armed'
	| 'sysid'
	| 'predicting'
	| 'coherence_hold'
	| 'prediction_hold'
	| 'unseen_drive_hold'
	| 'awaiting_review'
	| 'iterating'
	| 'playing'
	| 'waiting'
	| 'holding'
	| 'stopping'
	| 'stopped'
	| 'aborted';

export type MimoTwrOutcome = TwrOutcome;

export type MimoTwrTripKind =
	| 'envelope'
	| 'limit_peak'
	| 'limit_rms'
	| 'drive_vpk'
	| 'input_overload'
	| 'response_lost'
	| 'alignment'
	| 'divergence'
	| 'not_converged'
	| 'law_fault'
	| 'operator'
	| 'station'
	| 'unseen_share'
	| 'unseen_peak';

/** One sample's excursion against its abort band. */
export interface MimoTwrExcursion {
	/** The control's channel table id. */
	channel: string;
	/** The error about the mean and the band it was judged against, in the control's units. */
	value: number;
	bound: number;
	at_frame: number;
}

export interface MimoTwrTrip {
	kind: MimoTwrTripKind;
	/** The channel table id at fault; null for a trip of the whole run. */
	channel: string | null;
	value: number;
	bound: number;
	at_frame: number | null;
	/** On an envelope trip, the play's worst excursion against the band from the play's start; `value` and `bound` are the sample that tripped. */
	worst?: MimoTwrExcursion;
}

export interface MimoTwrEnd {
	outcome: MimoTwrOutcome;
	/** The end's reason, a word for each way a run ends. */
	reason: string;
	message: string;
	trip: MimoTwrTrip | null;
	/** Station time at the end, s; null when the run ended before it started. */
	at_s: number | null;
}

export interface MimoTwrPlaysCount {
	done: number;
	at_rung: number;
	of_rung: number;
	repeats: number;
	of_repeats: number | null;
}

export interface MimoTwrIdentificationFacts {
	grid_points: number;
	grid_df_hz: number;
	/** dB against full level; null when it could not be measured. */
	level_db: number | null;
	level_rule: string;
	passed: boolean;
	/** Per control, in control order. */
	coherence_mean: number[];
	trusted_frac: number[];
	condition_max: number;
	/** The station's output lag the identification measured, frames. */
	lag_frames: number | null;
}

/** The run's law: its id and parameters as configured; its name, version and file from arm on. */
export interface MimoTwrLawRef {
	id: string;
	name?: string;
	version?: string;
	/** The law file's SHA-256; null for a built-in. */
	sha256?: string | null;
	params: Record<string, unknown>;
}

export interface MimoTwrState extends LevelsOff {
	run_id: string | null;
	state: MimoTwrRunState;
	phase: MimoTwrPhase;
	title: string;
	/** Null before a run is configured. */
	source: DataSource | null;
	station: StationRef | null;
	/** The simulator structure the run is on; null on hardware. */
	structure: string | null;
	grid: MimoTwrGrid | null;
	clock: ClockDomain;
	shape: MimoShape | null;
	controls: number;
	drives: number;
	limits: number;
	monitors: number;
	mode: LadderMode;
	levels_db: number[];
	level_db: number | null;
	rung: number | null;
	plays: MimoTwrPlaysCount;
	/** Frames the station has delivered of the play in flight; null between plays. */
	progress: { frames: number; of: number } | null;
	t_s: number | null;
	alarm: boolean;
	identification: MimoTwrIdentificationFacts | null;
	prediction: MimoTwrPrediction | null;
	segmenting: MimoTwrSegmenting | null;
	last_play: MimoTwrPlayRow | null;
	law: MimoTwrLawRef | null;
	/** Unusable law calls in a row. */
	misses: number;
	/** The run's folder, from arm on. */
	record: RunRecordRef | null;
	end: MimoTwrEnd | null;
	/** The unseen drive's hold in force; null except in `unseen_drive_hold`. */
	unseen_hold: MimoTwrUnseenHold | null;
}

/** An answer to the unseen drive's hold. */
export type MimoTwrUnseenHoldChoice = 'replay_last' | 'rung_down' | 'end';

/** The unseen drive's hold: the play its stop refused, why, and the choices it offers. */
export interface MimoTwrUnseenHold {
	/** The index the refused play would have had, from 1. */
	play: number;
	level_db: number;
	trip: MimoTwrTrip;
	/** The refused drive's reading; null when it could not be read (counted as 100 percent unseen). */
	reading: MimoTwrUnseenDrive | null;
	message: string;
	choices: MimoTwrUnseenHoldChoice[];
}

// ---- Plays ----

export type MimoTwrPlayKind = 'play' | 'repeat';

export interface MimoTwrChannelVerdict {
	channel: string;
	passed: boolean;
	rms_error_pct: number;
	peak_error_pct: number;
	spectral_error_db: number;
	short_time_rms_db: number;
	correlation: number;
}

export interface MimoTwrPlayVerdict {
	passed: boolean;
	global_rms_error_pct: number | null;
	controls: MimoTwrChannelVerdict[];
}

export interface MimoTwrReadings {
	opposition_ratio: number;
	max_drive_share_pct: number;
	condition_max: number;
}

export interface MimoTwrLawCall {
	used: boolean;
	miss: string | null;
	/** The segment a segmented call missed in. */
	miss_segment: number | null;
	call: string;
	segments: number;
	call_ms: number;
	values: Record<string, number>;
	model_changed_lines: number | null;
	law_flagged: boolean;
}

/** The part of a play's drive the controls do not see, by the identified model. */
export interface MimoTwrUnseenDrive {
	/** Its energy over the drive's in the band, percent. */
	share_pct: number;
	/** Each drive's peak of it, V, in drive order. */
	peak_v: number[];
	/** That peak over the drive's ceiling, percent, in drive order. */
	peak_pct: number[];
}

export interface MimoTwrPlayRow {
	index: number;
	kind: MimoTwrPlayKind;
	/** The first play, from the identification's model before any correction. */
	seed: boolean;
	rung_db: number;
	rung: number | null;
	plays_at_rung: number;
	verdict: MimoTwrPlayVerdict;
	monitors: MimoTwrChannelVerdict[];
	readings: MimoTwrReadings;
	limited: boolean;
	/** Each drive's peak, V, in drive order; empty when the play's drive is not known. */
	drive_vpk: number[];
	/** Each limit channel's peak, in limit order; null until the station reports it. */
	limit_peak: (number | null)[];
	/** The rms over every drive and frame of the play's drive at full level (before the rung's scale), V; null when not known. */
	full_level_drive_rms: number | null;
	/** The part of the drive the controls do not see, read before the play; null when not known. */
	unseen_drive: MimoTwrUnseenDrive | null;
	law_misses: number;
	law_fault: string | null;
	law: MimoTwrLawCall | null;
	trip: MimoTwrTrip | null;
	alarms: MimoTwrTrip[];
	lag_frames: number | null;
	start_frame: number | null;
	frames: number;
	at_s: number | null;
}

export interface MimoTwrPlaysParams {
	since?: number;
}

export interface MimoTwrPlaysResult {
	plays: MimoTwrPlayRow[];
	next: number;
}

export interface MimoTwrRecordParams {
	index: number;
	points?: number;
}

export interface MimoTwrRecordResult {
	play: MimoTwrPlayRow;
	views: View[];
}

export interface MimoTwrLogResult {
	entries: LogEntry[];
	next: number;
}

// ---- Display ----

export type MimoTwrQuantity =
	| 'reference'
	| 'response'
	| 'control_error'
	| 'error'
	| 'envelope'
	| 'drive'
	| 'limit'
	| 'frf'
	| 'coherence'
	| 'condition'
	| 'prediction'
	| 'error_by_play'
	| 'law'
	| 'scope'
	| 'readings'
	| 'plays';

/** The quantities drawn for one channel, which a plot names with `channel`. */
export const MIMO_TWR_CHANNEL_QUANTITIES: readonly MimoTwrQuantity[] = [
	'reference',
	'response',
	'control_error',
	'error',
	'envelope',
	'drive',
	'limit',
	'frf',
	'coherence',
	'scope'
];

export interface MimoTwrSubscribePlot {
	id: string;
	quantity: MimoTwrQuantity;
	/** A channel table id, for a per-channel quantity. */
	channel?: string;
	points?: number;
}

export type MimoTwrSubscribeParams = { rate_hz?: number; plots: MimoTwrSubscribePlot[] } | { default: true };

export type MimoTwrSubscribeResult = Omit<TwrSubscribeResult, 'plots' | 'quantities'> & {
	plots: MimoTwrSubscribePlot[] | null;
	quantities: MimoTwrQuantity[];
};

export interface MimoTwrPlayInFlight {
	index: number;
	kind: MimoTwrPlayKind;
	frames_done: number;
	frames: number;
}

export interface MimoTwrLive {
	run_id: string | null;
	source: DataSource;
	state: MimoTwrRunState;
	phase: MimoTwrPhase;
	mode: LadderMode;
	t_s: number | null;
	level_db: number | null;
	rung: number | null;
	plays: MimoTwrPlaysCount;
	play: MimoTwrPlayInFlight | null;
	last: MimoTwrPlayVerdict | null;
	views: View[];
}

export interface MimoTwrDataPlot {
	id: string;
	quantity: MimoTwrQuantity;
	channel?: string;
	views: View[];
}

export type MimoTwrData = Omit<MimoTwrLive, 'views'> & { plots: MimoTwrDataPlot[] };
