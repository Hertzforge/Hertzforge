/**
 * MIMO Random and the control-law catalog on the wire (schema/PROTOCOL.md, "MIMO Random" and
 * "Control Laws"). Matrices travel packed: one Hermitian matrix per line as its upper triangle,
 * row by row, lines in order, real and imaginary parts as separate arrays.
 */
import type { LevelsOff } from './levelsOff';
import type {
	BandDb,
	StationKind,
	DataSource,
	Grid,
	LadderMode,
	RandomRunState,
	ReportItem,
	RunEnd,
	RunRecordRef,
	Schedule,
	StationRef,
	View,
	SpectrumView
} from './types';

/** Event topics of MIMO Random. */
export const MIMO_TOPICS = {
	status: 'mimo_random.status',
	validate: 'mimo_random.validate',
	data: 'mimo_random.data',
	report: 'mimo_random.report',
	model: 'mimo_random.model'
} as const;

// --- setup ---------------------------------------------------------------------------------

export interface MimoTransform {
	rows: number;
	cols: number;
	/** Row-major. */
	values: number[];
}

export interface MimoControlRow {
	channel: number;
	alarm_db?: BandDb;
	abort_db?: BandDb;
}

export interface MimoDriveRow {
	channel: number;
	ceiling_vrms: number;
	abort_vrms?: number | null;
	/** The output's peak, V; the stream is clipped here. Default 3 times the ceiling, at most 10 V. */
	peak_v?: number;
	/** The shaker record (the shaker database's form) for feasibility; null: not evaluated. */
	shaker?: Record<string, unknown> | null;
	/** This shaker's own moving mass (armature, adapter, fixturing), lb. */
	moving_mass_lb?: number;
}

/** A monitored response the core holds under a ceiling (an enabled monitor row). */
export interface MimoLimitRow {
	channel: number;
	/** The PSD ceiling at full level, units squared per hertz. */
	ceiling: number;
	/** Abort this many dB above the ceiling (default 3). */
	abort_margin_db?: number;
}

/** A controlled quantity's alarm and abort bands, `[below, above]` in positive dB. */
export interface MimoBands {
	alarm_db?: BandDb;
	abort_db?: BandDb;
}

export type MimoSpace =
	| { kind: 'physical' }
	| {
			kind: 'virtual';
			dofs: string[];
			response_transform: MimoTransform;
			drive_transform?: MimoTransform | null;
			/** One per degree of freedom, in their order: the tolerances live in the control space. */
			dof_bands?: MimoBands[];
	  };

/** Inline for small references; a native reference file, by path and SHA-256, for large ones. */
export type MimoReference =
	| { kind: 'inline'; freqs_hz: number[]; n: number; re: number[]; im: number[] }
	| { kind: 'file'; path: string; sha256: string };

export interface MimoLawChoice {
	id: string;
	params?: Record<string, unknown>;
}

export interface MimoEstimation {
	fs_hz?: number;
	n_pts?: number;
	frames_per_loop?: number;
	window?: 'hann' | 'rectangular';
	overlap?: number;
	memory_loops?: number;
}

export interface MimoIdentification {
	level_db?: number;
	frames?: number;
	noise_frames?: number;
	coherence_floor?: number;
	condition_limit?: number;
	review?: boolean;
}

export interface MimoControl {
	frf?: 'hold' | 'update';
	/** Under update, the weight of each loop's estimate (above 0, at most 1; default 0.5). */
	/** Per-loop rise and fall caps on each drive's PSD, dB (defaults 3.5 and 6). */
	cap_up_db?: number;
	cap_down_db?: number;
	/** The law call's time budget, a fraction of the loop (default 0.25), and the misses in a row that stop the run (default 3). */
	law_budget?: number;
	law_misses?: number;
	level_ramp_s?: number;
	shutdown_ramp_s?: number;
	max_loops_out?: number;
	/** Lines (or bands, on bands) outside one control's abort lines that abort the run, as a count. */
	max_lines_out?: number;
	/** The same as a percent of the lines (or bands) judged on the control; with neither given, 10. Not sent with a count. */
	max_lines_out_percent?: number;
	/** The envelope judged on each line (the default) or on fractional-octave bands. */
	abort_on?: 'lines' | 'bands';
	/** On bands: the bands to the octave (1 to 48); left out, the band average law's own, else 6. */
	abort_bands_per_octave?: number;
}

/** A ceiling on a linear combination of the controls. */
export interface MimoVirtualLimitRow {
	label: string;
	/** One per control, in their order. */
	weights: number[];
	weights_im?: number[];
	unit?: string;
	/** One density, or [frequency, density] points over the controlled band. */
	ceiling: number | [number, number][];
	abort_margin_db?: number;
}

/** A virtual limit as the run would hold it. */
export interface MimoVirtualLimitInForce {
	label: string;
	source: 'setup' | 'reference';
	unit: string;
	/** The name of the control each weight is for. */
	controls: string[];
	weights: number[];
	weights_im?: number[];
	ceiling_low: number;
	ceiling_high: number;
	abort_margin_db: number;
	/**
	 * The ceiling over the level the reference gives the combination at full level, the least and
	 * the greatest over the band; null when the reference does not say that level.
	 */
	headroom_low_db: number | null;
	headroom_high_db: number | null;
}

/** A limit channel as the run would hold it; the ceiling in the channel's unit squared per hertz. */
export interface MimoLimitInForce {
	channel: number;
	label: string;
	unit: string;
	ceiling: number;
	abort_margin_db: number;
}

export interface MimoSetup {
	title?: string;
	channels: {
		controls: MimoControlRow[];
		drives: MimoDriveRow[];
		limits?: MimoLimitRow[];
		virtual_limits?: MimoVirtualLimitRow[];
		/** Hold the limited motions a reference folder carries beside its reference, by that file's hash. */
		reference_limits?: { sha256: string; abort_margin_db?: number } | null;
		article_mass_lb?: number;
	};
	space?: MimoSpace;
	reference: MimoReference;
	law?: MimoLawChoice;
	estimation?: MimoEstimation;
	identification?: MimoIdentification;
	control?: MimoControl;
	schedule: Schedule;
	backend?: { kind: StationKind } | null;
	/** The operator's words for the run's record (its run folder). */
	operator?: string;
	article?: string;
	notes?: string;
	specification?: { document: string; clause: string } | null;
	/** `streams` false: the run's record keeps no time histories. */
	record?: { streams: boolean } | null;
}

export interface MimoSetupParams {
	setup: MimoSetup;
	dry_run?: boolean;
}

// --- validation ----------------------------------------------------------------------------

export type MimoShape = 'square' | 'more_controls_than_drives' | 'fewer_controls_than_drives';

export interface MimoTransformCheck {
	rows: number;
	cols: number;
	rank: number;
	/** Null when the matrix is rank-deficient. */
	condition: number | null;
}

export interface MimoValidation {
	ok: boolean;
	errors: ReportItem[];
	warnings: ReportItem[];
	shape: { controls: number; drives: number; space: 'physical' | 'virtual'; dofs: number | null; shape: MimoShape };
	transforms: { response: MimoTransformCheck | null; drive: MimoTransformCheck | null };
	reference: {
		source: 'inline' | 'file';
		lines: number;
		n: number;
		band_hz: [number, number] | null;
		min_eigenvalue_ratio: number | null;
		rank_min: number | null;
		rank_max: number | null;
		repaired_lines: number | null;
	} | null;
	feasibility: {
		channel: number;
		ceiling_vrms: number;
		verdict: 'pass' | 'advisory' | 'exceeded' | 'not_evaluated';
		predicted_vrms: number | null;
		message: string;
	}[];
	law: { id: string; name: string; version: string; sha256: string | null; admitted: boolean } | null;
	/** The limit channels, present when the setup has any and no error. */
	limits?: MimoLimitInForce[];
	/** Present when the setup has any. */
	virtual_limits?: MimoVirtualLimitInForce[];
	/** The limited motions in the file beside the reference, when it carries any. */
	reference_motions?: { sha256: string; motions: string[]; held: boolean };
}

export interface MimoSetupResult {
	state: MimoStatus;
	validation: MimoValidation;
}

/** What a dry run answers: the verdict, and the views of a reference the setup holds as its matrices, as the run would take it. */
export interface MimoSetupDryRunResult {
	validation: MimoValidation;
	reference: { views: SpectrumView[] };
}

export interface MimoValidateResult {
	validation: MimoValidation | null;
}

// --- running -------------------------------------------------------------------------------

export interface MimoOverrideParams {
	/** The operator's own words; kept with the run. */
	ack: string;
	/** What the words acknowledge; absent: whatever holds the run now. */
	reason?: MimoOverrideReason | null;
}

export interface MimoIterateParams {
	law?: MimoLawChoice | null;
}

export interface MimoLawRef {
	id: string;
	name: string;
	version: string;
	sha256: string | null;
}

export interface MimoPrediction {
	iteration: number;
	law: MimoLawRef;
	drive_rms_v: number[];
	ceiling_vrms: number[];
	error_db: number[];
	drives_pass: boolean;
	/** More controls than drives: only part of the reference is reachable (`pred_sdm`). */
	has_achievable?: boolean;
	/** Per controlled quantity: the achievable reference's rms against the reference's, dB. */
	unreachable_db?: number[];
	/** Per drive: predicted rms acceleration at its shaker at full level, in the controls' unit. */
	drive_accel?: number[];
	/** Per drive: the control position that acceleration is read at. */
	accel_control?: number[];
	/** Per drive: the shaker against that acceleration. */
	feasibility?: { verdict: 'pass' | 'advisory' | 'exceeded' | 'not_evaluated'; message: string }[];
	/** Each limited channel and whether its limit will be active; absent from a service before it said so. */
	limits?: import('./types').LimitRow[];
}

/** What an override acknowledges. */
export type MimoOverrideReason = 'gate_failed' | 'prediction_exceeded';

export interface MimoOverride {
	by: string;
	text: string;
	reason?: MimoOverrideReason;
}

export type MimoPhase =
	| 'idle'
	| 'starting'
	| 'armed'
	| 'sysid_noise'
	| 'sysid'
	| 'awaiting_review'
	/** A stored model is loaded and the run holds for its check, or for a person after it. */
	| 'model_check'
	/** The check's low-level burst is playing. */
	| 'check_burst'
	/** A saved identification set is loaded while a hold is open on the setup: a person goes on. */
	| 'earlier_hold'
	| 'gate_failed'
	| 'prediction_exceeded'
	| 'engaged'
	| 'full_level'
	| 'ramping_down'
	| 'stopped'
	| 'aborted';

export interface MimoGates {
	coherence_min: number;
	coherence_floor: number;
	condition_max: number;
	condition_limit: number;
	passed: boolean;
	/** Each controlled quantity's multiple coherence over the band; null for one excluded. */
	coherence?: (number | null)[];
}

export interface MimoShapeInfo {
	controls: number;
	drives: number;
	space: 'physical' | 'virtual';
	dofs: string[] | null;
	shape: MimoShape;
	/** The controlled quantities' names, in order: what a selector's index counts. */
	labels: string[];
	drive_labels: string[];
	/** Each controlled quantity's bands: its control row's, or its degree of freedom's. */
	bands?: { alarm_db: BandDb; abort_db: BandDb }[];
}

/** The `mimo_random.status` result and event. */
export interface MimoStatus extends LevelsOff {
	run_id: string | null;
	state: RandomRunState;
	phase: MimoPhase;
	title: string | null;
	source: DataSource | null;
	station: StationRef | null;
	grid: Grid | null;
	clock: 'shared' | 'independent' | 'unknown' | null;
	shape: MimoShapeInfo | null;
	mode: LadderMode | null;
	levels_db: number[] | null;
	level_db: number | null;
	elapsed_s: number | null;
	at_level_s: number | null;
	remaining_at_level_s: number | null;
	loop: number;
	alarm: boolean;
	control_error_db: number[];
	gates: MimoGates | null;
	caps: number[];
	drive_rms_v: number[];
	law: MimoLawRef | null;
	faults: { kind: string; message: string }[];
	override: MimoOverride | null;
	/** Every acknowledgement, in order. */
	overrides?: MimoOverride[];
	prediction: MimoPrediction | null;
	/** Control positions taken out of control at the gate (kept as monitors). */
	excluded?: number[];
	end: RunEnd | null;
	/** The run's record from arm on: its folder, whether it keeps the streams, a problem writing it. */
	record?: RunRecordRef | null;
	/** The stored model, present only when one is loaded. */
	model?: MimoModelStatus;
	/** A hold open on the setup of a run that uses no stored model, present only when there is one. */
	setup_hold?: MimoSetupHold;
}

/** A hold that no person has answered on the run's setup. The run waits for it only when it was given a saved identification set. */
export interface MimoSetupHold {
	open_hold: ModelOpenHold | null;
	/** Every one of them, the oldest first; `open_hold` is the newest. */
	open_holds: ModelOpenHold[];
	because: ('earlier_hold' | 'ledger_unusable')[];
	message: string;
	waiting: boolean;
	acknowledged: ModelAcknowledged | null;
}

export interface MimoReport {
	run_id: string;
	title: string;
	source: DataSource;
	grid: Grid;
	shape: MimoShapeInfo;
	law: MimoLawRef;
	loops: number;
	controls: { label: string; rms: number | null; reference_rms: number | null; error_db: number | null }[];
	drives: { channel: number; label: string; rms_v: number | null; ceiling_vrms: number; min_cap: number | null }[];
	gates: MimoGates | null;
	override: MimoOverride | null;
	overrides?: MimoOverride[];
	end: RunEnd | null;
}

export interface MimoReportResult {
	report: MimoReport | null;
}

// --- stored models (PROTOCOL.md, "MIMO Random Stored Models") -------------------------------

export type MimoModelMode = 'compare' | 'step' | 'start_at_level';

export interface MimoModelDesign {
	name?: string;
	part_number?: string;
	revision?: string;
}

/** What the service cannot know of the test article and its mounting; every member is optional. */
export interface MimoModelIdentity {
	/** The design's name is the setup's `article` when it is not given. */
	design?: MimoModelDesign;
	unit?: { serial?: string };
	fixture?: { name?: string; part_number?: string; serial?: string };
	mounting?: { fasteners?: string; torque?: string; orientation?: string; notes?: string };
	amplifier_gains?: { channel: number; setting: string }[];
}

export interface MimoModelStoreParams {
	/** The new folder's full path on the computer that runs the test. */
	path: string;
	identity?: MimoModelIdentity;
}

/** The model `mimo_random.model.store` wrote. */
export interface MimoModelStored {
	path: string;
	content_hash: string;
	ledger: string;
	/** The folders this identification was stored in before: they have their holds in common. */
	already_stored_at: string[];
	design: MimoModelDesign;
	unit: { serial?: string } | null;
	source: DataSource;
	overall_db: number;
	band_hz: [number, number];
	df_hz: number;
}

export interface MimoModelStoreResult {
	model: MimoModelStored;
}

export interface MimoModelLoadParams {
	path: string;
	/** The hash of the model that is meant; another model in the folder is refused. */
	content_hash: string;
	mode: MimoModelMode;
	/** The level nearest to this response; absent: the highest. */
	level?: { overall_db: number };
	identity?: MimoModelIdentity;
	/** A person's word that the unit and the setup were not touched since the model was measured. */
	untouched?: { reason: string };
	/** The name of the person who says so, typed for it. Needed with `untouched`. */
	operator?: string;
	/** Play the check once more after a run that completed. */
	check_after?: boolean;
}

export interface MimoModelLoadResult {
	model: MimoModelStatus;
}

/** `random.model.load`: as MIMO Random's, and the test chooses a `mode` and a `check_after` left out. */
export type RandomModelLoadParams = Omit<MimoModelLoadParams, 'mode'> & Partial<Pick<MimoModelLoadParams, 'mode'>>;

/** `random.model.check`. */
export interface RandomModelCheckParams {
	/** Take the check made a moment ago in place of a burst, or refuse. */
	recent?: boolean;
}

/** What a check costs a single-shaker test, about: seconds the drive plays. */
export interface ModelTimes {
	identification_s: number;
	check_burst_s: number;
	/** The mode a load that names none takes. */
	default_mode: MimoModelMode;
	message: string;
}

export interface ModelLoudness {
	rms: number;
	peak: number;
}

/** What set how loud a check burst is: the drive the model was measured with, the test's own
 * identification, a limit on the drive, or the test itself. */
export type ModelBurstCap = 'model' | 'identification' | 'drive_limit' | 'test';

/** A check burst before it is played, beside the test at full level. */
export interface ModelBurst {
	/** How long it drives, and how much of that at its own level, about. */
	seconds: number;
	at_level_s: number;
	/** The loudest drive. */
	drive_v: ModelLoudness;
	/** Each drive of the test, V. */
	drives: (ModelLoudness & { channel: number })[];
	capped_by: ModelBurstCap;
	/** What the model predicts at each gauge, and what the test asks there. */
	channels: { channel: number; label: string; unit: string; burst: ModelLoudness; test: ModelLoudness; rms_db: number | null; peak_db: number | null }[];
	/** How many plays of the test it is in rms squared times seconds; null for a test that dwells. */
	plays: number | null;
	/** Its rms is above the test's at some gauge. */
	above_test: boolean;
	/** By the model, how loud the test's own identification is against the test at full level,
	 * where its level is not set against the test. */
	identification?: { drive_v: ModelLoudness; rms_db: number | null; peak_db: number | null; above_test: boolean; message: string } | null;
	message: string;
}

/** A check burst while it plays: which part of how many, and the gauges as last read. */
export interface ModelPlaying {
	/** It is the check after the run. */
	after: boolean;
	part: number;
	parts: number;
	/** The part's level against the burst's own. */
	level_db: number;
	seconds: number;
	seconds_left: number;
	gauges: { channel: number; label: string; unit: string; rms: number }[];
}

export interface MimoModelAcknowledgeParams {
	reason: string;
	/** The person's own name, typed for this word. */
	operator: string;
}

export type RandomModelAcknowledgeParams = MimoModelAcknowledgeParams;

/** A load's members that say which model and what is on the station; nothing is loaded. */
export type MimoModelPreviewParams = Pick<MimoModelLoadParams, 'path' | 'level' | 'identity' | 'untouched'>;

/** One check in a model's ledger. */
export interface MimoModelLedgerEntry {
	seq: number;
	at_unix: number;
	kind: string;
	verdict: MimoModelVerdict;
	setup: MimoModelSetupState;
	source: DataSource;
	unit_serial: string | null;
	worst_third_octave: { center_hz: number; value: number } | null;
	decided?: ModelDecided | null;
}

/** A third-octave band a check could not judge. */
export interface ModelBandNotJudged {
	center_hz: number;
	/** What it read, and what noise alone reads there. */
	value: number;
	noise: number;
	/** Of every gauge together; not, only of the `gauges` named, by the model's channels. */
	whole: boolean;
	gauges?: number[];
	/** The model's resonances in it, where the whole check is not judged for them. */
	modes?: number[];
}

/** The number a verdict was decided on, the one to show beside it: the larger of the worst
 * third-octave band of the whole (`channel` null) and the worst gauge's. By `resonance`, one came or
 * went, which reads changed at any value; by `gauge_not_judged`, a value under the lower gate reads
 * drifted; by `resonance_moved`, one moved (`resonance`), so such a value reads drifted too. Null when nothing was read. */
export interface ModelDecided {
	by: 'value' | 'resonance' | 'gauge_not_judged' | 'resonance_moved';
	value: number;
	center_hz: number;
	channel: number | null;
	/** The resonance that moved the most, when that decided. */
	resonance?: { mode: number; f_before_hz: number; f_after_hz: number; shift_percent: number } | null;
	/** The bands that were set aside, as the reading names them. */
	bands_not_judged?: ModelBandNotJudged[];
}

/** A hold no person has answered: why that check held, the run it held and the folder that run had
 * the model from. `seq` is null when that folder's ledger does not have it. */
export type ModelOpenHold = Omit<MimoModelLedgerEntry, 'seq'> & { seq: number | null; why: string | null; run_uid: string; test: string; folder: string };

/** A hold that a person's word closed; `seq` is null for one that is in no ledger. */
export interface ModelClosedHold {
	seq: number | null;
	run_uid: string;
	folder: string;
}

/** A person's word: the name typed, the seat it was given at, and what it did. */
export interface ModelAcknowledged {
	by: string;
	seat: string;
	at_unix: number;
	reason: string;
	/** Every hold it closed, the oldest first. */
	closes: ModelClosedHold[];
	/** The files that have it: the model's ledger, when it could be written, and the service's
	 * register of holds. None when a person let the run identify in its own way. */
	recorded_in: string[];
}

/** What the ledger beside a model says of it. */
export interface MimoModelLedger {
	path: string;
	checks: number;
	last: MimoModelLedgerEntry | null;
	/** The last check on the model's own unit and setup: its verdict is the model's. */
	last_own: MimoModelLedgerEntry | null;
	/** The hold no person has answered, on any unit: it holds the next run too. */
	open_hold: ModelOpenHold | null;
	/** Every hold no person has answered, the oldest first; `open_hold` is the newest. */
	open_holds: ModelOpenHold[];
	/** Why the ledger, the folder's mark or the service's register of holds cannot be used: the
	 * next run holds for a person. */
	problem: string | null;
	/** Why the service cannot keep a hold now: nothing starts from any stored model until it can. */
	not_recorded: string | null;
}

/** What a load in one mode would answer now. */
export interface MimoModelModeAnswer {
	allowed: boolean;
	refusal: { reason: string | null; message: string } | null;
}

/** The levels where the response jumped in the climb that made a model, and how its closing survey read. */
export interface ModelClimb {
	abrupt: { level: number | null; asked_db: number; from_ceiling_db: number; reasons: string[] }[];
	closing: { state: 'unchanged' | 'not_back' | 'different' | 'not_judged'; /** Over the upper gate by its size. */ changed: boolean } | null;
}

/** What a stored model is, and what a load of it would answer now. */
export interface MimoModelPreview {
	path: string;
	/** Verified against the folder's files; a load names it. */
	content_hash: string;
	design: MimoModelDesign;
	unit: { serial?: string } | null;
	setup: { station: { kind: string; devices: { id: string; model: string; serial?: string }[] }; controls: number; limits: number; drives: number; declared: Pick<MimoModelIdentity, 'fixture' | 'mounting' | 'amplifier_gains'> | null };
	made: { source: DataSource; by: 'model_finder' | 'stored_from_test' | 'refreshed' | 'converted' | 'computed'; at_unix: number; utc_offset_s: number | null; run: { run_uid: string; test: string; folder?: string } | null; software: string };
	band_hz: [number, number];
	df_hz: number;
	levels: { overall_db: number | null; seconds: number }[];
	level: MimoModelStatus['level'];
	climb?: ModelClimb | null;
	ledger: MimoModelLedger;
	/** Against the setup the service holds; null when there is none, or it could not be compared. */
	comparison: Pick<MimoModelStatus, 'identity' | 'outside'> & { run_id: string; cannot_stand_in_because: string[]; /** The channel table is not the one the run was configured on any more. */ table_changed?: true; lines: MimoModelStatus['lines'] | null } | null;
	/** Null when the test cannot be compared. */
	time?: ModelTimes | null;
	burst?: ModelBurst | null;
	modes: Record<MimoModelMode, MimoModelModeAnswer>;
}

export interface MimoModelPreviewResult {
	preview: MimoModelPreview;
}

/** How the test's setup stands against the model's. */
export type MimoModelSetupState = 'same' | 'remounted' | 'other_unit' | 'partial';
export type MimoModelOutcome = 'same' | 'differs' | 'only_in_model' | 'only_in_test' | 'not_stated';

export interface MimoModelIdentityItem {
	part: string;
	name: string;
	outcome: MimoModelOutcome;
	model: string | null;
	test: string | null;
	/** The test's channel, for a row of the channel table. */
	channel?: number;
}

export interface MimoModelRow {
	channel: number;
	label: string;
	/** It states a whole place (a node, a direction, and a gauge its channel type). One that does not matches nothing. */
	has_place?: boolean;
}

export type MimoModelVerdict = 'current' | 'drifted' | 'changed' | 'not_judged_setup' | 'not_judged_burst' | 'compared_only';

export interface MimoModelGates {
	current_below: number;
	changed_above: number;
	/** `repeat`: from the model's own repeated survey; `floor`: it has none. */
	basis: 'repeat' | 'floor';
}

export interface MimoModelReading {
	method: string;
	whole_band_median: number;
	/** Over every gauge together; the gates judge the larger of this and the worst gauge's. */
	worst_third_octave: { center_hz: number; value: number };
	/** By the model's channel. */
	worst_gauge?: { channel: number; center_hz: number; value: number };
	/** Gauges judged on under half of the lines, by the model's channels. */
	gauges_not_judged?: number[];
	/** Bands over the lower gate that noise alone could make so: set aside, and the verdict is of the others. */
	bands_not_judged?: ModelBandNotJudged[];
	resonance_shifts: {
		mode: number;
		f_before_hz: number;
		f_after_hz: number;
		shift_percent: number;
		shift_bandwidths: number;
		peak_change_db?: number;
		damping_before?: number;
		damping_after?: number;
		/** Whether the shift is more than the fit's own scatter. */
		moved?: boolean;
	}[];
	resonances_appeared: { f_hz: number; damping_ratio?: number }[];
	/** Without a mode when the model has no table that names it. */
	resonances_gone: { mode?: number; f_hz: number }[];
	/** The fraction of the lines whose change is more than noise. */
	significant_line_fraction: number;
}

export type MimoModelPattern =
	| 'resonance_moved'
	| 'resonance_appeared'
	| 'resonance_gone'
	| 'damping_changed'
	| 'common_gain'
	| 'one_gauge'
	| 'low_frequency_disagreement'
	| 'delay_changed'
	| 'gauge_missing'
	| 'gauge_saturated'
	| 'coherence_lost'
	| 'gauge_not_judged'
	| 'over_prediction'
	| 'limit_reached'
	| 'unsorted';

export interface MimoModelGauge {
	channel: number;
	node?: number;
	direction?: string;
}

export interface MimoModelSorting {
	pattern: MimoModelPattern;
	gauges?: MimoModelGauge[];
	modes?: number[];
	gain_change_db?: number;
	delay_change_s?: number;
	note?: string;
}

export interface MimoModelExtent {
	kind: 'nowhere' | 'one_gauge' | 'one_drive' | 'one_band' | 'everywhere';
	gauge?: MimoModelGauge;
	/** Its channel in the model. */
	drive?: number;
	first_center_hz?: number;
	last_center_hz?: number;
}

/** What a person looks at before a run goes on, whatever the setup and the verdict are. */
export interface MimoModelAlarms {
	over_upper_gate: boolean;
	common_gain: boolean;
	one_gauge: boolean;
	resonance: boolean;
}

/** One gauge of the test by itself. */
export interface MimoModelGaugeReading {
	channel: number;
	label: string;
	/** The share of the band's lines it could be judged on; under half, it was not judged. */
	judged: number;
	changed: boolean;
	worst: { center_hz: number; value: number } | null;
}

export interface MimoModelCheck {
	kind: 'before_test' | 'after_test';
	at_unix: number;
	verdict: MimoModelVerdict;
	/** What a reading that was only compared would have read on the model's own setup. */
	would_read: Exclude<MimoModelVerdict, 'compared_only'> | null;
	message: string;
	/** A check after the run: the same burst compared with the check before it. */
	against_before?: { verdict: MimoModelVerdict; reading: MimoModelReading | null; decided?: ModelDecided | null; alarms: MimoModelAlarms };
	/** The same burst compared with the model's refresh, when the model has one. */
	against_refresh?: {
		seq: number;
		content_hash: string;
		verdict: MimoModelVerdict;
		would_read: Exclude<MimoModelVerdict, 'compared_only'> | null;
		reading: MimoModelReading | null;
		decided?: ModelDecided | null;
		alarms: MimoModelAlarms;
		/** The run goes by this reading, not by the one against the model as it was measured. */
		decides?: boolean;
	};
	/** The refresh kept beside the model from a check after the run, when it had drifted a little. */
	renewed?: { path: string; content_hash: string };
	/** The check made a moment before this run that stood for its own, by its ledger entry. */
	relied_on?: { seq: number; run_uid: string; at_unix: number };
	alarms: MimoModelAlarms;
	/** In the test's order; empty when nothing could be read. */
	gauges: MimoModelGaugeReading[];
	setup: MimoModelSetupState;
	/** Null when nothing could be read. */
	reading: MimoModelReading | null;
	decided?: ModelDecided | null;
	gates: MimoModelGates;
	sorting: MimoModelSorting[];
	extent: MimoModelExtent | null;
	/** How much of the worst band noise alone could make. */
	worst_band_noise: number | null;
	lines: { compared: number; band: number };
	/** Whether the burst was played a second time by itself. */
	repeat: boolean;
	overall_db: number | null;
	exposure: {
		seconds: number;
		response_rms: { channel: number; label: string; unit: string; rms: number | null; peak?: number | null }[];
		drive_rms_v: number[] | null;
		drive_peak_v?: number[];
	};
	action: { kind: string; person?: string; note?: string; child_model?: string };
	/** Null when the ledger could not be written. */
	ledger_seq: number | null;
	/** In an acknowledgment, the holds it closes, the oldest first. */
	closes?: ModelClosedHold[];
}

export type MimoModelHoldReason = keyof MimoModelAlarms | 'polarity' | 'over_prediction' | 'limit_reached' | 'setup_fault' | 'burst_not_judged' | 'earlier_hold' | 'ledger_unusable' | 'changed_in_run' | 'added_up';

/** The `model` of a Random, Mixed Mode or TWR state is MIMO Random's. */
export type RandomModelStatus = MimoModelStatus;

/** The status's `model`, and the `mimo_random.model` event's. */
export interface MimoModelStatus {
	path: string;
	content_hash: string;
	ledger: string;
	/** What the ledger said when the model was loaded. */
	history: MimoModelLedger;
	source: DataSource;
	design: MimoModelDesign;
	unit: { serial?: string } | null;
	level: { index: number; of: number; overall_db: number; chosen: 'highest' | 'nearest'; asked_db: number | null; /** The level a check compares with; absent from a service that does not say. */ checked?: number };
	/** What the climb that made it met; null for a model no climb made. */
	climb?: ModelClimb | null;
	/** Where this test asks for more than the model was measured at. */
	outside: {
		band_hz: { asked: [number, number]; measured: [number, number] } | null;
		overall_db: { asked: number; measured: number } | null;
		gauges: { model_channel: number; asked: number; highest: number }[];
		message: string;
	} | null;
	lines: { known: number; band: number };
	gates: MimoModelGates;
	mode: MimoModelMode;
	mode_in_force: MimoModelMode;
	mode_reason: string | null;
	held: boolean;
	check_after: boolean;
	/** The newest refresh that covers this test, which the run starts from, and why a newer one is not used. */
	refresh: {
		used: { seq: number; run_uid: string; at_unix: number; content_hash: string; path: string } | null;
		problem: string | null;
	};
	/** The test's gauges that no check reads, since the model does not hold them. */
	not_checked: { channel: number; label: string }[];
	time: ModelTimes | null;
	/** How loud the check burst is; null when none can be made from the model. */
	burst: ModelBurst | null;
	/** The check burst that is playing. */
	playing: ModelPlaying | null;
	declared_by: { by: string; reason: string } | null;
	identity: {
		setup: MimoModelSetupState;
		unit: MimoModelIdentityItem;
		differences: MimoModelIdentityItem[];
		only_in_model: MimoModelRow[];
		only_in_test: MimoModelRow[];
		not_same_because: string[];
	};
	/** `identify` once the bursts are spent and none could be judged. */
	waiting: 'check' | 'acknowledge' | 'identify' | null;
	/** Why the last check left the run holding, and whether the model's ledger or the service's
	 * register has it. */
	hold: { because: MimoModelHoldReason[]; message: string; recorded: boolean } | null;
	/** Check bursts this run has played, and may still play. */
	bursts: { played: number; left: number };
	checks: MimoModelCheck[];
	check_seconds: number;
	acknowledged: ModelAcknowledged | null;
	start_checks: { level_db: number; lines_out: number; passed: boolean }[];
}

/** The `mimo_random.model` event, sent at the load and at each change of the model's status. */
export interface MimoModelEvent {
	run_id: string;
	model: MimoModelStatus;
}

// --- the law catalog -----------------------------------------------------------------------

/** Which test a law is for: single-output Random, MIMO Random, classical shock, SRS shock, Sine, TWR, MIMO Shock or MIMO Sine. */
export type LawWorld = 'single' | 'mimo' | 'shock_classical' | 'shock_srs' | 'sine' | 'twr' | 'shock_mimo' | 'sine_mimo' | 'twr_mimo';

/**
 * `applies_with`: the parameter does something only with that choice of the test's own
 * (`frf_update`: the FRF is updated during the run); absent, it always applies.
 */
export type LawParam = { key: string; label: string; help: string; applies_with?: 'frf_update' } & (
	| { kind: 'number' | 'per_channel'; unit: string; min: number; max: number; step: number; default: number }
	| { kind: 'integer'; unit: string; min: number; max: number; step: number; default: number }
	| { kind: 'toggle'; default: boolean }
	| { kind: 'choice'; options: string[]; default: string }
	| { kind: 'curve'; unit: string; min: number; max: number; default: [number, number][] }
);

export type LawDiagnosticLayout = 'scalar' | 'per_line' | 'per_control_line' | 'per_drive_line';

export interface LawEntry {
	id: string;
	world: LawWorld;
	builtin: boolean;
	name: string;
	version: string;
	author: string;
	summary: string;
	sha256: string | null;
	check: {
		status: 'built_in' | 'unchecked' | 'passed' | 'failed' | 'unreadable';
		date: string | null;
		tool_version: string | null;
		cases: { name: string; passed: boolean; detail: string }[];
		/** Whether the law may drive hardware; any law runs on the simulator. */
		hardware: boolean;
		message: string;
	};
	params: LawParam[];
	diagnostics: { key: string; label: string; unit: string; help: string; layout: LawDiagnosticLayout | null }[];
	shapes: MimoShape[] | null;
	needs: ('last_drive' | 'response_drive_csd' | 'loop_spectra' | 'sysid_response' | 'sysid_drive' | 'sysid_noise')[] | null;
	/** A Sine law's live parameters (the keys `sine.adjust` takes); only a Sine law's entry has it. */
	live?: string[];
}

export interface LawsListParams {
	world?: LawWorld | null;
}

export interface LawsListResult {
	laws: LawEntry[];
	problems: { file: string; reason: string }[];
}

export interface LawsImportParams {
	/** The law file's full path on the computer that runs the test; files are never uploaded. */
	path: string;
}

export interface LawsImportResult {
	law: LawEntry;
}

/** What a law check asks of a case (PROTOCOL.md, "Control Laws", `laws.check`). */
export type LawCheckRequirement = 'converge' | 'settle' | 'survive';

export interface LawsCheckParams {
	/** A catalog id; give this or `path`, not both. */
	id?: string;
	/** A law file's full path on the computer that runs the test; it is imported first. */
	path?: string;
	/** Parameter values by key; the law's defaults fill the rest. */
	params?: Record<string, unknown> | null;
}

/** One simulated test article's result. */
export interface LawCheckCase {
	name: string;
	plant: string;
	requirement: LawCheckRequirement;
	passed: boolean;
	detail: string;
	loops_to_converge: number | null;
	loops_at_full: number;
	final_error_db: number | null;
	worst_line_db: number | null;
	settle_db: number | null;
	trip: string | null;
	misses: number;
	rejected: number;
	repaired_lines: number;
	capped_lines: number;
	calls: number;
	worst_call_ms: number | null;
	budget_ms: number | null;
	gate_passed: boolean;
}

export interface LawsCheckResult {
	/** The law's entry after the check: a law file's `check` now holds the record. */
	law: LawEntry;
	report: { passed: boolean; recorded: boolean; tool_version: string; cases: LawCheckCase[] };
}

/** A `laws.check` event: one as each case starts (`result` null) and one as it ends. */
export interface LawsCheckEvent {
	law_id: string;
	index: number;
	of: number;
	case: string;
	state: 'running' | 'done';
	result: LawCheckCase | null;
}

// --- the display (PROTOCOL.md, "MIMO Random Display") ---------------------------------------

/** What a MIMO plot can show. */
export type MimoQuantity =
	| 'psd'
	| 'control_error'
	| 'coh'
	| 'phase'
	| 'csd_mag'
	| 'error_db'
	| 'coh_error'
	| 'drive_psd'
	| 'drive_coh'
	| 'frf'
	| 'sv'
	| 'cond'
	| 'mcoh'
	| 'cap'
	| 'dof_rms'
	| 'trace'
	| 'pred_drive_rms'
	| 'pred_error_db'
	| 'law_diag'
	| 'sdm'
	| 'readings'
	| 'pred_sdm'
	| 'pred_drive_accel'
	| 'error_spread'
	| 'out_of_tolerance';

/**
 * Which part of a quantity a plot shows. Positions count the setup's controlled quantities (or
 * drives) from 0, in order; the status's `shape.labels` and `shape.drive_labels` name them.
 */
export type MimoSelector =
	| Record<string, never>
	| { index: number }
	| { pair: [number, number] }
	| { rows: 'all' | number[] }
	| { diagonal: true }
	| { block: number[] }
	| { key: string; index?: number };

export type MimoSubscribePlot = { id: string; quantity: MimoQuantity; points?: number } & MimoSelector;

export type MimoSubscribeParams = { rate_hz?: number; plots: MimoSubscribePlot[] } | { default: true };

export interface MimoSubscribeResult {
	default: boolean;
	rate_hz: number;
	plots: (MimoSubscribePlot & { points: number })[] | null;
	quantities: MimoQuantity[];
}

/** One plot's data in a `mimo_random.data` frame. */
export interface MimoDataPlot {
	id: string;
	quantity: MimoQuantity;
	selector: MimoSelector;
	/** What the selector resolved to: the two channels of a pair, the rows of a heatmap. */
	labels: string[];
	views: View[];
}

/** The `mimo_random.data` event: a subscribed connection's own frame. */
export interface MimoData {
	run_id: string;
	source: DataSource;
	state: 'running' | 'review' | 'stopping' | 'finished';
	phase: MimoPhase;
	loop: number;
	elapsed_s: number | null;
	level_db: number | null;
	plots: MimoDataPlot[];
}

/** Where element (r, c) of an n by n Hermitian matrix sits in one packed line (r <= c). */
export function packedIndex(n: number, r: number, c: number): number {
	if (r > c) [r, c] = [c, r];
	return (r * (2 * n - r + 1)) / 2 + (c - r);
}

/**
 * Element (r, c) of line `line` of a packed block, as [re, im]. Below the diagonal it is the
 * conjugate of its mirror.
 */
export function packedElement(re: ArrayLike<number>, im: ArrayLike<number>, n: number, line: number, r: number, c: number): [number, number] {
	const per = (n * (n + 1)) / 2;
	const k = line * per + packedIndex(n, r, c);
	return [re[k], r <= c ? im[k] : -im[k]];
}

/**
 * Coherence of channels r and c on one line of a packed block, `|G_rc|² / (G_rr G_cc)`, by the
 * core's rule (`data.ordinary_coherence`): held to 1 where arithmetic carries it over, and not a
 * number where it is undefined (an autospectrum not above zero, or any of the three not finite),
 * since a line no one drove is not a coherence of zero. The control service sends the block, not
 * the coherence, so the matrix grid works it out here.
 */
export function packedCoherence(re: ArrayLike<number>, im: ArrayLike<number>, n: number, line: number, r: number, c: number): number {
	const [a, b] = packedElement(re, im, n, line, r, c);
	const grr = packedElement(re, im, n, line, r, r)[0];
	const gcc = packedElement(re, im, n, line, c, c)[0];
	if (!(grr > 0 && gcc > 0 && Number.isFinite(grr) && Number.isFinite(gcc) && Number.isFinite(a) && Number.isFinite(b))) return NaN;
	return Math.min(1, Math.max(0, (a * a + b * b) / (grr * gcc)));
}

// --- the reference sub-family (PROTOCOL.md, "MIMO Random Reference") ------------------------

/** The test's frame, which sets the reference's line spacing and lines. */
export interface MimoGridParams {
	fs_hz: number;
	n_pts: number;
}

/** A breakpoint row as single-output Random's profile carries it. */
export interface MimoBreakpoint {
	freq_hz: number;
	psd_g2_hz?: number;
	slope_db_oct?: number;
	alarm_db?: BandDb;
	abort_db?: BandDb;
}

/** A pair value: a constant, or `[frequency, value]` points joined by straight lines. */
export type MimoPairValue = number | [number, number][];

export interface MimoPairSpec {
	row: number;
	col: number;
	/** Squared coherence, 0 to 1. */
	coherence: MimoPairValue;
	/** Phase of `G_row,col`, degrees. */
	phase_deg: MimoPairValue;
}

export interface MimoBuildBreakpointsParams {
	grid: MimoGridParams;
	unit?: string;
	tables: { label: string; rows: MimoBreakpoint[] }[];
	pairs?: MimoPairSpec[];
	unspecified?: 'independent' | 'fully_coherent';
	alarm_db?: BandDb;
	abort_db?: BandDb;
	/** Accept the repair the result describes. */
	repair?: boolean;
	preview_pair?: [number, number];
}

export interface MimoImportParams {
	/** A reference folder, an `.npz` specification or a CSV table, by full path. */
	path: string;
	/** A CSV import's pair table, by full path. */
	pair_path?: string | null;
	grid?: MimoGridParams;
	labels?: string[];
	unit?: string;
	repair?: boolean;
	preview_pair?: [number, number];
}

export interface MimoValidateReferenceParams {
	reference: MimoReference;
	labels?: string[];
	unit?: string;
	preview_pair?: [number, number];
}

export interface MimoTransformOut {
	rows: number;
	cols: number;
	values: number[];
	row_labels: string[];
	col_labels: string[];
	condition: number | null;
}

/** What a reference request made: the reference (for the setup), its checks and its preview. */
export interface MimoReferenceResult {
	ok: boolean;
	/** Null when the reference was not accepted. */
	reference: MimoReference | null;
	labels: string[];
	unit: string;
	df_hz: number;
	band_hz: [number, number] | null;
	lines: number;
	errors: ReportItem[];
	warnings: ReportItem[];
	psd: {
		violations: number;
		/** The most negative eigenvalue relative to its line's largest, as entered (0 when none is). */
		min_eigenvalue_ratio: number | null;
		worst_hz: number | null;
		lines_hz: number[];
		repair: {
			lines: number;
			clamped: number;
			max_change: number;
			pairs: { row: number; col: number; labels: [string, string]; before: number; after: number; freq_hz: number }[];
		} | null;
		repair_accepted: boolean;
	};
	transforms: { response: MimoTransformOut | null; drive: MimoTransformOut | null };
	provenance: {
		method: string;
		source: string;
		tool: string;
		created_unix_secs: number;
		conjugated_on_import: boolean | null;
		assumptions: string[];
	} | null;
	/** Every PSD, the smallest eigenvalue per line, a pair's coherence and its phase. */
	views: View[];
}

export interface MimoRigidSensor {
	label: string;
	position: [number, number, number];
	direction: [number, number, number];
}

export interface MimoRigidParams {
	sensors: MimoRigidSensor[];
	reference_point?: [number, number, number];
	unit?: string;
	length_unit?: string;
}

export interface MimoRigidResult {
	ok: boolean;
	errors: ReportItem[];
	warnings?: ReportItem[];
	dofs: string[];
	dof_units: string[] | null;
	transform: MimoTransformOut | null;
	condition: number | null;
	singular_values: number[];
	/** How much of each sensor's reading the others can check, 0 to 1. */
	sensors: { label: string; check_share: number }[];
}
