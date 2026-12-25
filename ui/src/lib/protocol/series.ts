/**
 * A test series run by rules, on the wire (schema/PROTOCOL.md, "Series Run by Rules"; the rules are
 * in docs/series.md). The control service decides and carries out; a client shows, and sends what a
 * person does. Loading, signing, starting and releasing are a person's: an agent is refused each by
 * name (`person_only`). An agent may read, ask for a stop, and propose a release to the person.
 */

/** Carries a `SeriesStatus` at each change. */
export const SERIES_TOPIC = 'series.changed';

export const SERIES_RULES = [
	'model_current', 'model_other_unit', 'model_closing', 'model_abrupt', 'model_not_the_one', 'model_ended',
	'tailored_inside', 'tailored_for_person', 'tailored_refused', 'not_tailored', 'revision_as_signed', 'revision_changed',
	'before_current', 'before_drifted_step', 'before_drifted', 'before_compared_step', 'before_compared', 'before_alarm',
	'before_changed', 'before_setup_fault', 'before_burst_again', 'before_burst', 'before_not_this', 'before_failed', 'run_completed',
	'run_recipe', 'run_not_judged', 'run_not_started', 'run_held', 'run_ended', 'run_above', 'after_current', 'after_drifted_step',
	'after_drifted', 'after_compared_step', 'after_compared', 'after_alarm', 'after_changed', 'after_changed_during', 'after_setup_fault',
	'after_burst_again', 'after_burst', 'after_not_this', 'step_failed', 'person_stopped',
	'seat_lost', 'revision_declined', 'signing_declined'
] as const;
export type SeriesRule = (typeof SERIES_RULES)[number];

/** What a person may release a stop with, the most cautious first; a stop lists those it takes, in this order. */
export const SERIES_CHOICES = ['end', 'leave_out', 'tailor_again', 'again', 'resume', 'go_on'] as const;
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
	/** The most cautious first. */
	choices: SeriesChoice[];
	/** What agents propose, the last of each. None of it is a release. */
	proposals: SeriesProposal[];
	/** Who asked for the stop that ended the step; null when nobody did. */
	asked_by: SeriesActor | null;
}

export type SeriesTestEnd =
	| 'not_run' | 'completed' | 'not_passed' | 'not_judged' | 'started_above' | 'stopped_by_person'
	| 'stopped_by_agent' | 'ended_by_protection' | 'ended_early' | 'end_not_known' | 'did_not_leave_check' | 'left_out';

export interface SeriesProposal {
	/** Its entry in the record. */
	seq: number;
	/** The agent. */
	by: string;
	at_unix: number;
	choice: SeriesChoice;
	reason: string;
}

/** `by` is the person's own name, and `seat` the station's name for the seat they held. */
export interface SeriesSignature {
	phase: SeriesPhase;
	by: string;
	seat: string | null;
	at_unix: number;
	/** The channel table was changed since: it stands for nothing. */
	void: boolean;
	digest: string;
}

/** One thing being signed: `words` is shown as it is, and a client writes none of its own. */
export interface SeriesTerm {
	term: 'on_drifted' | 'on_compared' | 'start_mode' | 'record_inputs' | 'two_people';
	value: 'person' | 'compare' | 'step' | 'at_level' | 'on' | 'required' | 'not_required';
	/** null: of the whole series. */
	test: string | null;
	words: string;
}

export interface SeriesWouldStop {
	/** null: of the whole series. */
	test: string | null;
	reason: string;
	message: string;
}

export interface SeriesToSign {
	phase: SeriesPhase;
	/** What `series.sign` sends back. */
	digest: string;
	shown: Record<string, unknown>;
	terms: SeriesTerm[];
	/** What is known before anything is measured that would stop the series: while there is any, it cannot be signed. */
	would_stop: SeriesWouldStop[];
	/** What a person reads of it, made by the service from the values it enforces; null while it cannot be shown, and then nothing can be signed. */
	sheet: SeriesSheet | null;
	/** Why it cannot be shown. */
	not_shown: string | null;
}

export interface SeriesWords {
	name: string;
	words: string[];
}

/** An author's own text. No rule reads it and it is not part of what is signed. */
export interface SeriesNote {
	name: string;
	text: string;
}

/** What the policy lets tailoring change, and the limits that hold for every tailored test whatever may be changed. */
export interface SeriesPolicyWords {
	changes: { name: string; allowed: 'not_allowed' | 'with_person' | 'without_person'; who: string; within: string[] }[];
	always: string[];
}

export interface SeriesSheet {
	article: string[];
	model: string[];
	/** The channel table signed on, one line for each channel. */
	table: string[];
	tests: { test: string; rows: SeriesWords[]; notes: SeriesNote[] }[];
	policy: SeriesPolicyWords;
	gates: string[];
	/** What always stops the series, whatever the terms say. */
	stops: string[];
	/** What only a measurement can tell. */
	later: string[];
	/** What an agent may do, and what it may not. */
	agent: string[];
	/** Terms the file did not state, with what is taken in their place. */
	unsaid: string[];
	/** What the notes are, in words. */
	notes_are: string;
	notes: SeriesNote[];
}

/** An act of a person's on a series, by its method's name after `series.`. */
export type SeriesVerb = 'build' | 'load' | 'unload' | 'sign' | 'decline' | 'start' | 'stop' | 'release' | 'put_aside';

/** `series.status`, the answer of every method but `series.record`, and the event's data. */
export interface SeriesStatus {
	state: SeriesState;
	name: string | null;
	digest: string | null;
	step: number | null;
	steps: SeriesStep[];
	/** `done` counts the tests that ran to their own end and were judged passed. */
	runs: { done: number; of: number };
	/** Each test with how it ended, in the service's words. */
	tests: { test: string; end: SeriesTestEnd; words: string; levels: SeriesLevel[] | null }[];
	/** About how long a low-level check plays. */
	check_s: number;
	/** The run on the station the series made last, for a test or its checks. */
	run_id: string | null;
	/** What the service would take now from the person in control; it refuses the rest. */
	takes: SeriesVerb[];
	/** What the series came to, in the words of its record; null while it goes on. */
	outcome: string | null;
	/** How many times it has stopped for a person. */
	stops: number;
	/** The content hash of the article model in use. */
	model: string | null;
	/** A person's word that nobody has touched the setup since the model was measured. */
	untouched: { by: string; reason: string } | null;
	/** That both signatures are by one person, in the record's words; null when they are not. */
	same_person: string | null;
	stop: SeriesStop | null;
	to_sign: SeriesToSign | null;
	/** What the first signature covers, in short; null while none is loaded. */
	given: { design: string; unit: string; policy: SeriesPolicyWords; terms: SeriesTerm[] } | null;
	started_unix: number | null;
	started_by: SeriesActor | null;
	signatures: SeriesSignature[];
	/** Its own folder, in `series/` of the service's data folder. */
	folder: string | null;
}

/** dB from full level, and the seconds at it; null where a person steps it. */
export type SeriesLevel = [number, number | null];

/** A series prepared in the service's data folder. `path` is what `series.load` takes. */
export interface SeriesPrepared {
	path: string;
	at_unix: number | null;
	name: string | null;
	design: string | null;
	unit: string | null;
	tests: string[];
	/** Why it cannot be read as a series. */
	problem: string | null;
}

/** A series loaded before. */
export interface SeriesSaved {
	/** What `series.load` takes as `resume`. */
	folder: string;
	name: string | null;
	design: string | null;
	unit: string | null;
	/** Where it stood when it was last written: `running` is one that was interrupted. */
	state: Exclude<SeriesState, 'none'> | null;
	/** A person put it down there. */
	put_down: boolean;
	outcome: string | null;
	at_unix: number | null;
}

/** `series.list`. */
export interface SeriesList {
	prepared: SeriesPrepared[];
	saved: SeriesSaved[];
	/** The article models a series can be built on. */
	models: SeriesModelEntry[];
	/** The service's data folder, on its own computer. */
	data_folder: string;
}

/** An article model in the service's data folder. */
export interface SeriesModelEntry {
	path: string;
	content_hash: string;
	design: string | null;
	unit: string | null;
	/** `HARDWARE` or `SIM`. */
	source: string | null;
	/** The highest level it was measured at. */
	highest_db: number | null;
	at_unix: number | null;
}

/** What passes a run: the parameters of `run.judge`. */
export interface SeriesPlanConditions {
	lines_percent?: number;
	time_percent?: number;
	full_level_s?: number;
	limit_over_db?: number;
	alarms?: 'none' | 'recorded';
}

export interface SeriesPlanTest {
	name: string;
	module: string;
	specification: { name: string; revision: string; sha256: string | null };
	setup: Record<string, unknown>;
	start_mode: 'compare' | 'step' | 'at_level';
	conditions: SeriesPlanConditions;
	note: string;
}

/** What a person chose for a series: what `series.build` takes, and the file the builder saves. */
export interface SeriesPlan {
	format: string;
	name: string;
	notes: string;
	model: { path: string; content_hash: string };
	unit: string | null;
	policy: { by: string; basis: string; two_people: 'required' | 'not_required'; response_percent: number | null; drive_percent: number | null };
	on_drifted: 'person' | 'step';
	on_compared: 'person' | 'step';
	tests: SeriesPlanTest[];
}

/** The folder a series was prepared in, or a saved series' folder name. */
export type SeriesLoadParams = { path: string } | { resume: string };

export interface SeriesSignParams {
	digest: string;
	/** The person's own name. */
	operator: string;
	untouched?: { reason: string };
}

export interface SeriesReleaseParams {
	choice: SeriesChoice;
	/** Needed for every choice but `resume`. */
	reason?: string;
	/** The person's own name; needed as the reason is. */
	operator?: string;
	/** The agent's proposal taken, by its entry. */
	proposal?: number;
	untouched?: { reason: string };
}

/** A person does not sign: the whole, or the one test named. */
export interface SeriesDeclineParams {
	operator: string;
	test?: string;
	reason?: string;
}

/** A person puts the loaded series down. It stays saved. */
export interface SeriesUnloadParams {
	operator: string;
	reason?: string;
}

/** An agent's. The shell never sends it. */
export interface SeriesProposeParams {
	choice: SeriesChoice;
	reason: string;
}

export interface SeriesPutAsideParams {
	proposal: number;
	operator: string;
	reason?: string;
}

/** Without `test` the answer is the series whole, with it that test's curves. */
export interface SeriesReadParams {
	test?: string;
}

/** A tailoring's change, as the revision declares it. */
export type SeriesChange = Record<string, unknown>;

export interface SeriesPastStop {
	seq: number;
	at_unix: number;
	rule: SeriesRule;
	step: number | null;
	kind: string | null;
	test: string | null;
	did: string;
	saw: Record<string, unknown> | null;
	choices: SeriesChoice[];
	proposals: (SeriesProposal & { put_aside_by: string | null })[];
	release: { seq: number; at_unix: number; choice: SeriesChoice; by: string; seat: string | null; reason: string | null; proposal: number | null } | null;
}

export interface SeriesWhole {
	digest: string;
	given: Record<string, unknown>;
	terms: SeriesTerm[];
	signatures: SeriesSignature[];
	model: Record<string, unknown> | null;
	tests: {
		name: string;
		module: string;
		start_mode: 'compare' | 'step' | 'at_level';
		/** From here on null until the test is tailored. */
		revision: string | null;
		model: string | null;
		level: number | null;
		changes: SeriesChange[] | null;
		outside: string[] | null;
		accepted_by: string | null;
	}[];
	stops: SeriesPastStop[];
	folder: string;
	/** The whole path of it, on the control service's machine. */
	path: string;
}

/** A test's reference at full level, gauge by gauge: spectral densities on `frequency_hz`. */
export interface SeriesCurves {
	test: string;
	revision: string | null;
	changes: SeriesChange[] | null;
	gauges: { gauge: string; frequency_hz: number[]; issued: number[]; tailored: number[] | null }[];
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
	rule: SeriesRule | 'signed_series' | 'signed_setups' | 'started' | 'stop_asked' | 'released' | 'release_given' | 'release_not_done' | 'table_changed' | 'declared_untouched' | 'proposed' | 'put_aside' | 'declined' | 'put_down' | 'series_completed' | 'series_ended';
	by: SeriesActor;
	/** The seat a person who signed or released held. */
	seat: string | null;
	saw: Record<string, unknown> | null;
	did: string;
	reason: string | null;
}

export interface SeriesRecord {
	entries: SeriesDecision[];
	last: number;
}
