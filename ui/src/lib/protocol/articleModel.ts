/**
 * The analysis service's article model messages (schema/PROTOCOL.md, `article_model.*`): what a
 * model's page asks for. Every request names the model by `object`, its name in the open project,
 * or by `path`, its folder, and answers nothing but the refusal for one that was altered.
 */

import type { View } from './types';

export type ArticleModelRef = { object: string } | { path: string };
export type ArticleModelVerdict = 'current' | 'drifted' | 'changed' | 'not_judged_setup' | 'not_judged_burst' | 'compared_only';

/** A row of the model's channel table; a drive has no quantity. */
export interface ArticleModelChannel {
	channel: number;
	label: string;
	role: string;
	units: string;
	node?: number;
	direction?: string;
}

export interface ArticleModelReached {
	statistic: string;
	/** Each gauge's response, in its own units, in the order of the channel table's gauges. */
	gauges: number[];
	/** Against the model's level reference; absent where the level has no overall response. */
	overall_db?: number;
}

/** `article_model.read`: what the model is of, and its levels in a line each. */
export interface ArticleModelSummary {
	path?: string;
	object?: string;
	content_hash: string;
	design: { name: string; part_number?: string; revision?: string };
	unit?: { serial: string };
	channels: ArticleModelChannel[];
	station: { kind: string; devices: { id: string; model: string; serial?: string }[]; calibration_record_sha256?: string };
	declared?: {
		fixture?: { name: string; part_number?: string; serial?: string };
		mounting?: { fasteners?: string; torque?: string; orientation?: string; notes?: string };
		amplifier_gains?: { channel: number; setting: string }[];
	};
	provenance: {
		source: 'SIM' | 'HARDWARE';
		made_by: string;
		run?: { run_uid: string; test: string; folder?: string };
		software: { version: string };
		parent_model?: string;
		seed_model?: string;
	};
	/** How the model was made, and when it was measured, in words. */
	made_words: string;
	measured_words: string;
	grid: { df_hz: number; lines: number; band: [number, number]; sample_rate_hz: number; frame_length: number };
	level_reference: { description: string; rms: number[] };
	levels: { level: number; kind: string; reached: ArticleModelReached }[];
	/** How the climb that made it went; absent for a model no climb made. */
	climb?: {
		ended: string;
		ended_words: string;
		/** The bursts whose response jumped from the level before. */
		abrupt: { asked_db: number; /** The same from the run's ceiling, as the run named it. */ from_ceiling_db?: number; level: number | null; reasons: string[] }[];
		abrupt_words: string | null;
		/** A sentence for each burst or survey the end of the run broke off: the model has no reading of it. */
		left_out: string[];
		notes: string[];
		/** The ceiling a person typed for the article and the highest level played; null when nobody typed one. */
		typed_words?: string | null;
		/** What the climb's levels do not certify. */
		means?: string;
		/** How the closing survey read when the model was stored; null when the model does not say. */
		closing: ArticleModelSurvey & { state: string } | null;
		/** The surveys a person took after the climb, from its run's log. */
		again: (ArticleModelSurvey & { when: string; by: string })[];
	};
}

/** One reading of the article against the opening survey. */
export interface ArticleModelSurvey {
	label: string;
	mark: 'pass' | 'returning' | 'warn' | 'fail' | 'unknown';
	message: string;
}

export interface ArticleModelLevelRow {
	level: number;
	name: string;
	reached_db: number;
	asked_db: number | null;
	lines: number;
	/** Lines where no matrix was formed, and where a direction was carried from another level. */
	not_formed: number;
	carried: number;
}

/** `article_model.levels`: every level's response of one gauge to one drive, a series a level in the order of `levels`. */
export interface ArticleModelLevels {
	gauge: number;
	drive: number;
	levels: ArticleModelLevelRow[];
	/** The levels with no response matrices to draw. */
	others: { level: number; kind: string }[];
	valid_hz: [number, number];
	views: View[];
}

export interface ArticleModelChange {
	f_hz: number;
	f_percent: number;
	/** The smallest change of frequency the two levels can tell; null when the model does not say. */
	told_percent: number | null;
	/** Whether this change is at least that; null when the model does not say. */
	changed: boolean | null;
	damping_ratio: number;
}

export interface ArticleModelTrackPoint {
	level: number;
	reached_db: number | null;
	f_hz: number;
	damping_ratio: number;
	/** From the point before; null for the first. */
	change: ArticleModelChange | null;
}

/** `article_model.resonances`: each resonance against level, the quietest level first. */
export interface ArticleModelResonances {
	/** Whether any level has a resonance table. */
	made: boolean;
	levels: { level: number; reached_db: number | null; state: 'found' | 'none_found' | 'not_made' }[];
	tracks: { mode: number; points: ArticleModelTrackPoint[]; /** The levels that were searched and did not have it. */ missing: number[]; whole: ArticleModelChange | null }[];
}

/** `article_model.exposure`: the time the article was driven to make the model. */
export interface ArticleModelExposure {
	rows: {
		what: 'level' | 'opening' | 'burst' | 'closing';
		level: number | null;
		time_at_level_s: number;
		lower_bound: boolean;
		kind?: string;
		asked_db?: number | null;
		reached_db?: number | null;
		gauges?: (number | null)[];
		drive_rms_v?: number[];
		/** There when the end of the run broke it off: it gave no reading. */
		left_out?: true;
	}[];
	total_s: number;
	lower_bound: boolean;
}

/** `article_model.directions`: which directions of the drives each level measured, and which it took from another. */
export interface ArticleModelDirections {
	levels: {
		level: number;
		reached_db: number;
		lines: number;
		/** The lines of each direction, the strongest first. */
		strengths: { measured: number; carried: { level: number; lines: number }[]; unknown: number }[];
		/** Runs of lines alike: the level each direction came from, the strongest first, -1 where it is unknown; null when there are too many runs to list. */
		spans: { low_hz: number; high_hz: number; sources: number[] }[] | null;
	}[];
}

export interface ArticleModelCheck {
	seq: number;
	when: string;
	kind_words: string;
	source: 'SIM' | 'HARDWARE';
	run: { run_uid: string; test: string };
	setup_words: string;
	unit_serial: string | null;
	verdict: ArticleModelVerdict;
	verdict_words: string;
	found: string[];
	action_words: string;
	child_model: string | null;
	person: string | null;
	note: string | null;
}

/** `article_model.timeline`: the check ledger, in words, the oldest first. */
export interface ArticleModelTimeline {
	/** The model's verdict: of its last check on its own unit and setup, whose `seq` is `own`. */
	verdict: ArticleModelVerdict | null;
	verdict_words: string | null;
	own: number | null;
	checks: ArticleModelCheck[];
	used: { seq: number; when: string; run: { run_uid: string; test: string }; source: 'SIM' | 'HARDWARE'; person: string | null }[];
	/** The other copies of the model in the data folder with checks this one's ledger has not: a series checks its own copy. */
	copies: { folder: string; checks: number; when: string; verdict_words: string; setup: string; setup_words: string }[];
}
