/**
 * The Model Finder on the wire (schema/PROTOCOL.md, "Model Finder"): a noise floor, a low-level
 * survey twice, a climb of short random bursts shaped to the highest test of a series, and the
 * survey again, stored as an article model.
 *
 * The control service plans, plays, predicts, measures and judges; the shell sends the setup and a
 * person's word at a hold, and shows what comes back. Every level in dB is under the climb's
 * ceiling unless its name says otherwise, and every channel is its channel table `index`. The run
 * has no binary event: the running response is read with `model_finder.live`, the spectra of a
 * finished burst with `model_finder.burst`, the frequency responses with `model_finder.frf`
 * and, for every pair at once, `model_finder.frf_matrix`.
 */
import type { MimoDriveRow, MimoLawChoice, MimoModelIdentity, MimoReference } from './mimo';
import type { DataSource, ReportItem, StationClass } from './types';

/** Event topics of the Model Finder. */
export const MODEL_FINDER_TOPICS = { status: 'model_finder.status', log: 'model_finder.log' } as const;

// --- configuration -------------------------------------------------------------------------

export interface FinderSeriesTest {
	name: string;
	reference: MimoReference;
}

export interface FinderLevels {
	/** Percent of the highest test, in amplitude. Over 75 is a person's act on the applied setup. */
	ceiling_percent?: number;
	/** dB under the ceiling, rising. */
	ladder_db?: number[];
	burst_frames?: number;
	growth_cap_db?: number;
	/** How far under its prediction a gauge with a limit may read before the climb is held, dB. */
	gauge_drop_db?: number;
	/** The older name of `gauge_drop_db`. */
	limit_gauge_drop_db?: number;
	/** Seconds at the ceiling the whole run may put on the article; null for three times the plan's. */
	exposure_budget_s?: number | null;
}

export interface FinderConfig {
	title: string;
	operator?: string;
	article?: string;
	notes?: string;
	specification?: { document?: string; clause?: string } | null;
	record?: { streams?: boolean };
	channels: {
		controls: { channel: number }[];
		drives: MimoDriveRow[];
		limits?: { channel: number; ceiling: number }[];
		article_mass_lb?: number;
	};
	estimation: { fs_hz: number; n_pts: number };
	series: FinderSeriesTest[];
	law?: MimoLawChoice | null;
	levels?: FinderLevels;
	identity?: MimoModelIdentity;
	seed?: number;
}

export interface FinderConfigureParams {
	config: FinderConfig;
	dry_run?: boolean;
}

// --- the check and the plan ----------------------------------------------------------------

export type FinderRowPart = 'opening_survey_1' | 'opening_survey_2' | 'level' | 'closing_survey';
export type FinderSurveyPart = Exclude<FinderRowPart, 'level'>;
/** `survey_again` is a survey a person asked for after the run: the plan has no row for it. */
export type FinderPart = 'noise' | FinderSurveyPart | 'climb' | 'survey_again';

export interface FinderRms {
	channel: number;
	rms: number;
}

export interface FinderPlanRow {
	part: FinderRowPart;
	level_db: number | null;
	/** Against the highest test. */
	response_db: number;
	response_percent: number;
	control_rms: FinderRms[];
	start_s: number;
	time_s: number;
	full_level_s: number;
	/** The same time as seconds at the ceiling, by power: what a budget is stated in. */
	ceiling_s: number;
	/** What the level is expected to take, from the second opening survey on; null before, in a check and for a survey. A played level keeps its last. */
	predicted: FinderPrediction | null;
}

export interface FinderGauge {
	channel: number;
	label: string;
	unit: string;
	role: 'control' | 'limit' | 'monitor';
}

export interface FinderPlan {
	grid: { fs_hz: number; n_pts: number; df_hz: number; band_hz: [number, number]; frame_s: number };
	gauges: FinderGauge[];
	drives: { channel: number; label: string; ceiling_vrms: number; peak_v: number | null }[];
	series: { name: string; below_highest_db: number; control_rms: FinderRms[]; shaped_to: boolean }[];
	ceiling_percent: number;
	ceiling_db: number;
	burst: { frames: number; time_s: number; entry_db: number[] };
	growth_cap_db: number;
	gauge_drop_db: number;
	/** The same value, by its older name. */
	limit_gauge_drop_db: number;
	/** Null when it is not a number, as in every member the service works out. */
	budget_s: number | null;
	/** Whether a person set the budget or the service took three times the plan's exposure. */
	budget_from: 'configuration' | 'plan';
	rows: FinderPlanRow[];
	time_s: number;
	/** `time_s` with the longest wait for the article after the climb. */
	longest_s: number;
	full_level_s: number;
	ceiling_s: number;
	monitors_without_limit: number[];
}

export interface FinderCheck {
	ok: boolean;
	errors: ReportItem[];
	warnings: ReportItem[];
	/** Whether the selected station may run it; not an error of the setup. */
	runs_here: { allowed: boolean; reason: string | null; message: string | null };
	plan: FinderPlan | null;
}

// --- the run -------------------------------------------------------------------------------

export type FinderRunState = 'configured' | 'starting' | 'armed' | 'running' | 'held' | 'stopping' | 'finished';

/** Who changed a setting only a person may, why and when. */
export interface FinderChanged {
	by: string;
	reason: string;
	at_unix: number;
}

export type FinderProtectionId = 'measured_limit' | 'widened_dips' | 'neighbor_bound';
export const FINDER_PROTECTIONS: readonly FinderProtectionId[] = ['measured_limit', 'widened_dips', 'neighbor_bound'];

export interface FinderProtection {
	on: boolean;
	label: string;
	settings: Record<string, number>;
	changed: FinderChanged | null;
}

export type FinderVerdictWhat = 'as_predicted' | 'level_dependent' | 'abrupt' | 'not_judged';

export interface FinderVerdict {
	what: FinderVerdictWhat;
	label: string;
	message: string;
	reasons: string[];
	error_rms_db: number[];
	away_rms_db: number[];
	/** The largest change as a share of its bound; over 1 is abrupt. */
	share_of_bound: number;
	half_step: boolean;
}

export interface FinderWorst {
	over_db: number;
	channel: number;
	hz: number;
	frames?: number;
	stage_db?: number;
}

export type FinderBurstKind = 'ladder' | 'half_step' | 'retry';

/** What lowered the drive, by lines. */
export type FinderLowered = Record<'neighbor_bound' | 'widened_dips' | 'growth_cap' | 'response_limits', number>;

/** A place where the drive is lowered, in the order of frequency. */
export interface FinderNotch {
	from_hz: number;
	to_hz: number;
	/** Its deepest line. */
	hz: number;
	depth_db: number;
	by: keyof FinderLowered;
	/** The gauge whose limit it is for. */
	channel: number | null;
}

/** A burst at the level it asks for, as the model it is shaped from predicts it. */
export interface FinderPrediction {
	asked_db: number;
	response_db: number;
	kind: FinderBurstKind;
	gauges: FinderRms[];
	drives: { channel: number; rms_v: number; ceiling_percent: number }[];
	/** Shaker ratings that can be checked, each against what the burst asks of it. */
	ratings: { channel: number; label: string; unit: string; predicted: number; rating: number; percent: number }[];
	lowered_lines: FinderLowered;
	notches: FinderNotch[];
	/** Why it would not be played, in words. */
	refused: string[];
}

/** The burst the drives are playing now. */
export interface FinderPlaying {
	asked_db: number;
	response_db: number;
	kind: FinderBurstKind;
	/** The levels it steps up through, and the one it is at, from 0. */
	stages_db: number[];
	stage: number;
	level_db: number;
	settling: boolean;
	frames: number;
	frames_planned: number;
	burst_frames: number;
	burst_frames_planned: number;
	/** Set when it is kept at a lower level than it asked for. */
	held: FinderWorst | null;
	time_s: number;
	ceiling_s: number;
	highest: FinderWorst | null;
	predicted: FinderPrediction;
}

export type FinderBurstOutcome = 'completed' | 'held' | 'cut' | 'refused' | 'overloaded' | 'stopped' | 'lowered';

export interface FinderBurst {
	n: number;
	asked_db: number;
	response_db: number;
	kind: FinderBurstKind;
	outcome: { what: FinderBurstOutcome; message: string; worst: FinderWorst | null };
	reached_db: number | null;
	/** The level of the model it left, 0 the survey, and what the controls measured there against the highest test; null when it left none. Absent from a service that does not say. */
	level?: number | null;
	measured_db?: number | null;
	stages_db: number[];
	time_s: number;
	ceiling_s: number;
	controls: {
		channel: number;
		asked_rms: number | null;
		predicted_rms: number | null;
		measured_rms: number | null;
		error_rms_db: number | null;
		largest_error_db: number | null;
		largest_error_hz: number | null;
	}[];
	drives: { channel: number; rms_v: number; ceiling_percent: number }[];
	headroom: { channel: number; headroom_db: number; hz: number }[];
	worst_measured: FinderWorst | null;
	worst_expected: FinderWorst | null;
	/** The reading that came nearest to a cut, stages included: fewer frames are allowed more. */
	highest: FinderWorst | null;
	/** How long the running response was over a limit, and the time at the limit it equals. */
	over_limit: { time_s: number; equivalents: { exponent: number; seconds: number }[] } | null;
	lowered_lines: FinderLowered;
	/** Null when the burst left none: the screen says Not Judged. */
	verdict: FinderVerdict | null;
}

export interface FinderResonance {
	mode: number;
	survey_hz: number;
	hz: number;
	level_db: number | null;
	change_percent: number;
	/** The smallest change the two readings can tell; null when no level but the survey has it. */
	told_percent: number | null;
	survey_damping_percent: number;
	damping_percent: number;
	/** Only the levels it was found at. */
	by_level: { level_db: number | null; hz: number; damping_percent: number }[];
}

export type FinderHoldWhat = 'abrupt' | 'not_judged' | 'far_over' | 'not_repeatable' | 'not_reached' | 'overloaded' | 'survey_over_limit' | 'limit_gauge' | 'control_gauge' | 'earlier_hold';
/** What an end can leave open: a cut burst is a hold only once the run has ended, so nobody waits at it. */
export type FinderOpenHoldWhat = FinderHoldWhat | 'burst_over_limit';
export type FinderReleaseAction = 'continue' | 'end_climb';

export interface FinderHold {
	what: FinderHoldWhat;
	message: string;
	reasons: string[];
	part: FinderPart;
	since_unix: number;
	/** What a person may do now; nothing else is offered. */
	actions: FinderReleaseAction[];
}

export interface FinderRelease {
	hold: FinderHoldWhat;
	/** The level of the burst before the hold; null at a survey. */
	asked_db: number | null;
	action: FinderReleaseAction;
	reason: string;
	/** The name the person typed. */
	by: string;
	/** The seat they gave it from. */
	seat: string;
	at_unix: number;
}

export type FinderClosingVerdict = 'current' | 'coming_back' | 'different' | 'came_back' | 'not_judged_setup' | 'not_judged_burst' | 'compared_only';

/** A gauge that fell quiet in a survey, which the comparison leaves out. */
export interface FinderSetAside {
	channel: number;
	/** How far it fell, and how far the other gauges did. */
	under_db: number;
	others_db: number;
	/** It reads only its noise floor. */
	silent: boolean;
}

/** What one comparison with the opening survey came to. */
export interface FinderReading {
	verdict: FinderClosingVerdict | 'not_measured';
	/** For an article that differs: how large that is against the two gates. */
	size: 'drifted' | 'changed' | null;
	label: string;
	message: string;
	reading: number | null;
	/** The level it was taken at under the opening survey's, dB: 0, or -6 or -12 when the next would have passed a limit. */
	stage_db: number;
	set_aside?: FinderSetAside[];
}

/** A survey a person asked for after the run. */
export interface FinderSurveyAgain extends FinderReading {
	started_unix: number;
	since_run_s: number;
	time_s: number;
	ceiling_s: number;
	/** The name the person typed who asked for it. */
	by: string;
	/** The seat they asked from. */
	seat: string;
}

export interface FinderClosing extends FinderReading {
	verdict: FinderClosingVerdict;
	current_below: number | null;
	changed_above: number | null;
	/** How many were taken, and the seconds driven after the climb when the last began. */
	surveys: number;
	after_s: number;
	set_aside: FinderSetAside[];
	/** What the run ended with, once a later survey changed the reading above. */
	original: FinderReading | null;
	again: FinderSurveyAgain[];
	/** Whether a person may ask for one more now. */
	may_survey_again: boolean;
}

export interface FinderModel {
	folder: string;
	content_hash: string;
	made_by: string;
	design: { name: string; part_number?: string | null; revision?: string | null };
	unit: { serial?: string | null } | null;
	levels: number;
	/** Its highest level as asked, and the highest response measured, both dB against the highest test. */
	highest_db: number | null;
	reached_db: number;
	band_hz: [number, number];
	df_hz: number;
	stored_unix: number;
}

export type FinderOutcome = 'completed' | 'budget' | 'refused_level' | 'climb_ended' | 'operator_stop' | 'safe_stop' | 'aborted' | 'tripped' | 'failed';

/** What ended the run, by name. */
export const FINDER_END_REASONS = ['not_reached', 'exposure_budget', 'most_bursts', 'drive_ceiling', 'response_limit', 'shaker_rating', 'ended_at_hold', 'ceiling_lowered', 'far_over', 'limit_gauge', 'poor_coherence', 'limit_in_noise', 'control_gauge', 'survey_line_over', 'survey_too_low', 'law_failed', 'not_worked_out', 'station_failed', 'record_incomplete'] as const;
export type FinderEndReason = (typeof FINDER_END_REASONS)[number];

export interface FinderEnd {
	outcome: FinderOutcome;
	/** Null when every level was measured, and after a stop, an abort or a trip. */
	reason: FinderEndReason | null;
	message: string;
	emergency_stop: boolean;
	by: string | null;
	at_unix: number;
	/** How far into the frame in hand the drives stopped; equal numbers are between frames. */
	stopped_at: { samples: number; of: number } | null;
	/** The part the run was in when it ended; null before the first. */
	part: FinderPart | null;
	/** The hold it leaves open on its channels; null when it leaves none. */
	hold: { what: FinderOpenHoldWhat; part: FinderPart; recorded: boolean } | null;
	/** The burst or the survey the end broke off, which gave no reading; null when it broke off none. */
	left_out: FinderLeftOut | null;
}

/** What the end of a run broke off. It is left out: never a reading that is missing or zero. */
export interface FinderLeftOut {
	part: 'opening_survey_1' | 'opening_survey_2' | 'climb' | 'closing_survey';
	/** The burst's number and level; null for a survey. */
	burst: number | null;
	asked_db: number | null;
	/** As long as it was driven. */
	time_s: number;
	/** A burst's reading nearest to a cut, up to the last sample there was. */
	highest: FinderWorst | null;
	ended_by: 'abort' | 'stop' | 'protection' | 'record' | 'fault';
	by: string | null;
	message: string;
}

export interface FinderIdentity {
	design: { name: string; part_number?: string | null; revision?: string | null };
	unit: { serial?: string | null } | null;
}

/** A ceiling a person typed for this article, unit and setup, in this run. */
export interface FinderTypedCeiling {
	for: { design: string; part_number: string | null; unit: string | null; setup_sha256: string };
	/** Each time it was typed; the last is in force. */
	given: { percent: number; by: string; seat: string; reason: string; at_unix: number }[];
	/** The highest level the climb played, in percent of the highest test; null before the first. */
	highest_percent: number | null;
}

export interface FinderCeiling {
	percent: number;
	changed: FinderChanged | null;
	/** This station is not armed without a typed ceiling. */
	needed?: true;
	typed?: FinderTypedCeiling;
}

export interface FinderRun {
	run_id: string;
	title: string;
	source: DataSource;
	station_class: StationClass;
	state: FinderRunState;
	part: FinderPart | null;
	plan: FinderPlan;
	identity: FinderIdentity;
	ceiling: FinderCeiling;
	/** The run's clock at the last status; `started_unix` lets a screen count on between two. */
	clock: { started_unix: number | null; elapsed_s: number; driven_s: number; left_s: number };
	playing: FinderPlaying | null;
	/** The burst about to play; only between two bursts. */
	next: FinderPrediction | null;
	/** The bursts to come, the one about to play among them. */
	upcoming: { asked_db: number; response_db: number; kind: FinderBurstKind }[];
	protections: Record<FinderProtectionId, FinderProtection>;
	progress: { next_db: number | null; levels_done: number; levels_planned: number; driven_s: number; left_s: number };
	surveys: { part: FinderSurveyPart | 'survey_again'; started_unix: number; time_s: number; ceiling_s: number; stage_db: number }[];
	repeat: { reading: number; noise: number; current_below: number; changed_above: number } | null;
	bursts: FinderBurst[];
	resonances: FinderResonance[];
	exposure: { driven_s: number; ceiling_s: number; budget_s: number | null; left_s: number | null; highest: FinderRms[] };
	hold: FinderHold | null;
	/** Each hold a person released, in order. */
	released: FinderRelease[];
	closing: FinderClosing | null;
	model: FinderModel | null;
	model_problem: string | null;
	record: { folder: string; streams: boolean; problem: string | null } | null;
	end: FinderEnd | null;
}

export type FinderState = FinderRun | { run_id: null; state: 'none' };

export const isFinderRun = (s: FinderState | null | undefined): s is FinderRun => !!s && s.state !== 'none';

// --- answers -------------------------------------------------------------------------------

export interface FinderCheckResult {
	check: FinderCheck;
}

export interface FinderConfigureResult extends FinderCheckResult {
	state: FinderRun;
}

export interface FinderConfigResult {
	run_id: string | null;
	config: FinderConfig | null;
	check: FinderCheck | null;
}

export interface FinderLogEntry {
	seq: number;
	at_unix: number;
	frame: number;
	kind: string;
	text: string;
	data?: Record<string, unknown>;
}

export interface FinderLogResult {
	entries: FinderLogEntry[];
	next: number;
}

export interface FinderFrf {
	run_id: string;
	gauge: number;
	drive: number;
	unit: string;
	frequency_hz: number[];
	/** Level 0 is the survey, whose `level_db` is null. */
	levels: { level: number; level_db: number | null; magnitude: number[]; phase_deg: number[]; coherence: number[]; singular_values: number[][] }[];
	/** The surveys after the first, which is level 0. */
	surveys: { part: 'opening_survey_2' | 'closing_survey'; magnitude: number[]; phase_deg: number[]; coherence: number[]; singular_values: number[][] }[];
}

/** Every gauge and drive pair at once: each point is the largest of the lines it stands for. */
export interface FinderMatrix {
	run_id: string;
	gauges: { channel: number; unit: string }[];
	drives: number[];
	frequency_hz: number[];
	lines_per_point: number;
	/** `magnitude[gauge][drive][point]`. */
	levels: { level: number; level_db: number | null; magnitude: number[][][] }[];
}

/** The running response at one gauge, as of the last status. */
export interface FinderLive {
	run_id: string;
	gauge: number;
	unit: string;
	what: 'survey' | 'burst' | 'next_burst' | 'nothing';
	part: FinderPart | null;
	asked_db: number | null;
	kind: FinderBurstKind | null;
	/** The stage now playing, dB under the burst's own level. */
	stage_db: number | null;
	/** Frames averaged in what is measured. */
	frames: number;
	frequency_hz: number[];
	asked: number[] | null;
	predicted: number[] | null;
	measured: number[] | null;
	limit: number[] | null;
	worst: { over_db: number; channel: number; hz: number } | null;
}

export interface FinderBurstSpectra {
	run_id: string;
	burst: number;
	gauge: number;
	unit: string;
	frequency_hz: number[];
	asked: number[] | null;
	predicted: number[];
	measured: number[] | null;
	limit: number[] | null;
	drives: { channel: number; psd: number[] }[];
}
