/**
 * The Model Finder on the wire (schema/PROTOCOL.md, "Model Finder"): a noise floor, a low-level
 * survey twice, a climb of short random bursts shaped to the highest test of a series, and the
 * survey again, stored as an article model.
 *
 * The control service plans, plays, predicts, measures and judges; the shell sends the setup and a
 * person's word at a hold, and shows what comes back. Every level in dB is under the climb's
 * ceiling unless its name says otherwise, and every channel is its channel table `index`. The run
 * has no binary event: the spectra of a finished burst are read with `model_finder.burst`, the
 * frequency responses with `model_finder.frf`.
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
	/** Seconds at the ceiling the whole run may put on the article; null for no budget. */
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
export type FinderPart = 'noise' | FinderSurveyPart | 'climb';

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
	budget_s: number | null;
	rows: FinderPlanRow[];
	time_s: number;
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

export type FinderVerdictWhat = 'as_predicted' | 'level_dependent' | 'abrupt';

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

export type FinderBurstOutcome = 'completed' | 'held' | 'cut' | 'refused' | 'overloaded' | 'stopped';

export interface FinderBurst {
	n: number;
	asked_db: number;
	response_db: number;
	kind: 'ladder' | 'half_step' | 'retry';
	outcome: { what: FinderBurstOutcome; message: string; worst: FinderWorst | null };
	reached_db: number | null;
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
	lowered_lines: { neighbor_bound: number; widened_dips: number; growth_cap: number; response_limits: number };
	/** Null when the burst left none: the screen says Not Judged. */
	verdict: FinderVerdict | null;
}

export interface FinderResonance {
	mode: number;
	survey_hz: number;
	hz: number;
	level_db: number | null;
	change_percent: number;
	survey_damping_percent: number;
	damping_percent: number;
	by_level: { level_db: number | null; hz: number; damping_percent: number }[];
}

export type FinderHoldWhat = 'abrupt' | 'not_repeatable' | 'not_reached' | 'overloaded' | 'survey_over_limit';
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

export type FinderClosingVerdict = 'current' | 'drifted' | 'changed' | 'not_judged_setup' | 'not_judged_burst' | 'compared_only';

export interface FinderModel {
	folder: string;
	content_hash: string;
	made_by: string;
	design: { name: string; part_number?: string | null; revision?: string | null };
	unit: { serial?: string | null } | null;
	levels: number;
	highest_db: number | null;
	band_hz: [number, number];
	df_hz: number;
	stored_unix: number;
}

export type FinderOutcome = 'completed' | 'budget' | 'refused_level' | 'climb_ended' | 'operator_stop' | 'safe_stop' | 'aborted' | 'tripped' | 'failed';

export interface FinderRun {
	run_id: string;
	title: string;
	source: DataSource;
	station_class: StationClass;
	state: FinderRunState;
	part: FinderPart | null;
	plan: FinderPlan;
	ceiling: { percent: number; changed: FinderChanged | null };
	protections: Record<FinderProtectionId, FinderProtection>;
	progress: { next_db: number | null; levels_done: number; levels_planned: number; driven_s: number; left_s: number };
	surveys: { part: FinderSurveyPart; started_unix: number; time_s: number; ceiling_s: number }[];
	repeat: { reading: number; noise: number; current_below: number; changed_above: number } | null;
	bursts: FinderBurst[];
	resonances: FinderResonance[];
	exposure: { driven_s: number; ceiling_s: number; budget_s: number | null; left_s: number | null; highest: FinderRms[] };
	hold: FinderHold | null;
	closing: { verdict: FinderClosingVerdict; label: string; message: string; reading: number | null; current_below: number | null; changed_above: number | null } | null;
	model: FinderModel | null;
	model_problem: string | null;
	record: { folder: string; streams: boolean; problem: string | null } | null;
	end: { outcome: FinderOutcome; message: string; emergency_stop: boolean; by: string | null; at_unix: number } | null;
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
