/**
 * A test series run by rules, on the wire (schema/PROTOCOL.md, "Series Run by Rules"; the rules are
 * in docs/series.md). The control service decides and carries out; a client shows, and sends what a
 * person does. Loading, signing, starting and releasing are a person's: an agent is refused each by
 * name (`person_only`).
 */

/** Carries a `SeriesStatus` at each change. */
export const SERIES_TOPIC = 'series.changed';

export const SERIES_RULES = [
	'model_current', 'model_other_unit', 'model_closing', 'model_abrupt', 'model_not_the_one', 'model_ended',
	'tailored_inside', 'tailored_for_person', 'tailored_refused', 'not_tailored', 'revision_as_signed', 'revision_changed',
	'before_current', 'before_drifted_step', 'before_drifted', 'before_compared_step', 'before_compared', 'before_alarm',
	'before_changed', 'before_setup_fault', 'before_burst_again', 'before_burst', 'before_not_this', 'run_completed',
	'run_recipe', 'run_not_started', 'run_held', 'run_ended', 'run_above', 'after_current', 'after_drifted_step',
	'after_drifted', 'after_compared_step', 'after_compared', 'after_alarm', 'after_changed', 'after_setup_fault',
	'after_burst_again', 'after_burst', 'after_not_this', 'step_failed', 'person_stopped'
] as const;
export type SeriesRule = (typeof SERIES_RULES)[number];

/** What a person may release a stop with; a stop lists those it takes. */
export const SERIES_CHOICES = ['again', 'go_on', 'tailor_again', 'leave_out', 'resume', 'end'] as const;
export type SeriesChoice = (typeof SERIES_CHOICES)[number];

export type SeriesState = 'none' | 'unsigned' | 'ready' | 'running' | 'waiting_for_signature' | 'stopped' | 'completed' | 'ended';
/** The signature before the article is measured, or the one on the exact tailored setups. */
export type SeriesPhase = 'series' | 'setups';
export type SeriesStepKind = 'model' | 'tailor' | 'sign' | 'check_before' | 'run' | 'check_after';
/** Who acted, by the seat: the runner's own rules, or a person or an agent by name. */
export type SeriesActor = 'rules' | { person: string } | { agent: string };

export interface SeriesStep {
	index: number;
	step: SeriesStepKind;
	by: 'person' | 'run' | 'rule' | 'code';
	state: 'pending' | 'running' | 'done' | 'stopped' | 'left_out';
	/** The test's name; null for a step of the whole series. */
	test: string | null;
	/** What it came to, in words. */
	detail: string;
}

export interface SeriesStop {
	rule: SeriesRule;
	step: number;
	test: string | null;
	why: string[];
	/** The step's answer, whole, its kind in `outcome`; null when nothing answered. */
	saw: ({ outcome?: string } & Record<string, unknown>) | null;
	choices: SeriesChoice[];
}

/** One thing being signed: `words` is shown as it is, and a client writes none of its own. */
export interface SeriesTerm {
	term: 'on_drifted' | 'on_compared' | 'start_mode';
	value: 'person' | 'compare' | 'step' | 'at_level';
	/** null: of the whole series. */
	test: string | null;
	words: string;
}

export interface SeriesToSign {
	phase: SeriesPhase;
	/** What `series.sign` sends back. */
	digest: string;
	shown: Record<string, unknown>;
	terms: SeriesTerm[];
}

/** `series.status`, the answer of every method but `series.record`, and the event's data. */
export interface SeriesStatus {
	state: SeriesState;
	name: string | null;
	digest: string | null;
	step: number | null;
	steps: SeriesStep[];
	runs: { done: number; of: number };
	/** How many times it has stopped for a person. */
	stops: number;
	/** The content hash of the article model in use. */
	model: string | null;
	/** A person's word that nobody has touched the setup since the model was measured. */
	untouched: { by: string; reason: string } | null;
	stop: SeriesStop | null;
	to_sign: SeriesToSign | null;
	/** What the first signature covers, in short; null while none is loaded. */
	given: { design: string; unit: string; policy: Record<string, unknown>; terms: SeriesTerm[] } | null;
	started_unix: number | null;
	started_by: SeriesActor | null;
	signatures: { phase: SeriesPhase; by: string; at_unix: number; digest: string }[];
	/** Its own folder, in `series/` of the service's data folder. */
	folder: string | null;
	/** While none is loaded, the saved ones `series.load` may resume, the latest first. */
	saved: string[];
}

/** The folder a series was prepared in, or a saved series' folder name. */
export type SeriesLoadParams = { path: string } | { resume: string };

export interface SeriesSignParams {
	digest: string;
	untouched?: { reason: string };
}

export interface SeriesReleaseParams {
	choice: SeriesChoice;
	/** Needed for every choice but `resume`. */
	reason?: string;
	untouched?: { reason: string };
}

export interface SeriesRecordParams {
	/** Only entries after this number. */
	after?: number;
}

/** One entry of the record; the names beside the rules are a person's or an agent's acts. */
export interface SeriesDecision {
	seq: number;
	at_unix: number;
	step: number | null;
	kind: string | null;
	test: string | null;
	rule: SeriesRule | 'signed_series' | 'signed_setups' | 'started' | 'stop_asked' | 'released' | 'declared_untouched' | 'series_completed';
	by: SeriesActor;
	saw: Record<string, unknown> | null;
	did: string;
	reason: string | null;
}

export interface SeriesRecord {
	entries: SeriesDecision[];
	last: number;
}
