/**
 * The Model Finder's words: its states, parts, outcomes and verdicts, each verdict with a mark of
 * its own shape. Display only; the service's own messages are shown as they come.
 */
import type { FinderBurst, FinderClosingVerdict, FinderHoldWhat, FinderPart, FinderProtectionId, FinderRowPart, FinderRun, FinderRunState } from '$lib/protocol/modelFinder';
import { timeWords } from '$lib/model/modelWords';
import type { Mark } from '../mimo/mimoModel';
import type { RunHead } from '../actions';
import { db } from '../words';

export const FINDER_CHIP_WORDS: Record<string, string> = {
	unconfigured: 'Setup Not Applied',
	configured: 'Ready to Arm',
	starting: 'Starting',
	armed: 'Armed',
	running: 'Running',
	review: 'Held',
	stopping: 'Stopping',
	finished: 'Finished'
};

/** The run's state as the shared chip and run bar read it; a hold has the shape of one. */
export const chipState = (s: FinderRunState | 'none'): RunHead['state'] => (s === 'none' ? 'unconfigured' : s === 'held' ? 'review' : s) as RunHead['state'];

export const FINDER_PART_WORDS: Record<FinderPart | FinderRowPart, string> = {
	noise: 'Noise Floor',
	opening_survey_1: 'Opening Survey',
	opening_survey_2: 'Opening Survey, Repeated',
	climb: 'Climb',
	level: 'Level',
	closing_survey: 'Closing Survey'
};

export const FINDER_PHASE_WORDS: Record<string, string> = {
	...FINDER_PART_WORDS,
	configured: 'Nothing driven',
	starting: 'Station opening',
	armed: 'Station open, nothing driven',
	held: 'Drives at zero, waiting for a person',
	stopping: 'Ramping down',
	finished: 'Drives at zero'
};

export const FINDER_OUTCOME_WORDS: Record<string, string> = {
	completed: 'Completed',
	budget: 'Ended: Exposure Budget Spent',
	refused_level: 'Ended: Next Level Refused',
	climb_ended: 'Climb Ended by a Person',
	operator_stop: 'Stopped on Command',
	safe_stop: 'Stopped: Nobody Held Control',
	aborted: 'Aborted on Command',
	tripped: 'Aborted by a Protection',
	failed: 'Failed'
};

export const HOLD_WORDS: Record<FinderHoldWhat, string> = {
	abrupt: 'Held: The Last Step Was Abrupt',
	not_repeatable: 'Held: The Opening Surveys Differ',
	not_reached: 'Held: A Level Was Not Reached',
	overloaded: 'Held: An Input Overloaded',
	survey_over_limit: 'Held: The Survey Went Over a Limit'
};

/** What Continue does after each hold, as the service takes it. */
export const CONTINUE_WORDS: Record<FinderHoldWhat, string> = {
	abrupt: 'goes on with the climb.',
	not_repeatable: 'accepts the two surveys as they are and climbs.',
	not_reached: 'goes to the closing survey.',
	overloaded: 'plays the part again.',
	survey_over_limit: 'plays the part again.'
};
export const END_CLIMB_WORDS = 'goes straight to the closing survey and stores the model.';

export interface MarkWords {
	mark: Mark;
	word: string;
}

/** A burst's verdict on its step. A burst that left none is not judged. */
export function verdictMark(b: Pick<FinderBurst, 'verdict'>): MarkWords {
	const v = b.verdict;
	if (!v) return { mark: 'unknown', word: 'Not Judged' };
	return { mark: v.what === 'as_predicted' ? 'pass' : v.what === 'level_dependent' ? 'warn' : v.what === 'abrupt' ? 'fail' : 'unknown', word: v.label };
}

/** How a burst ended, when it did not play to its level. */
export const BURST_OUTCOME_WORDS: Record<FinderBurst['outcome']['what'], string> = {
	completed: 'Played to Its Level',
	held: 'Kept at a Lower Level',
	cut: 'Cut',
	refused: 'Not Played',
	overloaded: 'Input Overloaded',
	stopped: 'Stopped'
};

export const BURST_KIND_WORDS: Record<FinderBurst['kind'], string> = { ladder: '', half_step: 'Half Step', retry: 'Tried Again' };

const CLOSING_MARKS: Record<FinderClosingVerdict, Mark> = { current: 'pass', drifted: 'warn', changed: 'fail', not_judged_setup: 'unknown', not_judged_burst: 'unknown', compared_only: 'compared' };
export const closingMark = (v: FinderClosingVerdict): Mark => CLOSING_MARKS[v] ?? 'unknown';

/** What each protection does, in one line. */
export const PROTECTION_HELP: Record<FinderProtectionId, string> = {
	measured_limit: 'Watches the running response of every limited gauge and cuts the burst when it passes the full-level limit.',
	widened_dips: 'Widens each dip the drive has at a resonance, so a resonance that moves stays in it.',
	neighbor_bound: 'Bounds each line of the drive against its neighbors, so a deep anti-resonance calls for no spike.'
};

/** A protection's settings as it runs with them. */
export function protectionSettings(id: FinderProtectionId, s: Record<string, number>): string {
	const n = (v: number | undefined) => (v === undefined ? '-' : String(Number(v.toPrecision(3))));
	if (id === 'measured_limit') return `Cuts ${n(s.cut_db)} dB over the limit; holds a level predicted ${n(s.hold_db)} dB over it.`;
	if (id === 'widened_dips') return `Follows a resonance that moves by up to ${n(s.shift_percent)}%.`;
	return `Within ${n(s.octaves)} octave, no line more than ${n(s.over_db)} dB over its neighbors.`;
}

/** A level by its place under the ceiling. */
export const levelWords = (v: number | null | undefined): string => (v === null || v === undefined ? 'Survey' : v === 0 ? 'Ceiling' : `${db(v)} from ceiling`);
export const shortLevel = (v: number | null | undefined): string => (v === null || v === undefined ? 'Survey' : v === 0 ? '0 dB (ceiling)' : db(v, Number.isInteger(v) ? 0 : 1));

export interface Playing {
	title: string;
	/** What is said of it while it plays; its numbers come when it ends. */
	line: string;
}

/**
 * What the drives are playing now, or null when they play nothing. The service sends nothing of a
 * burst until it ends, so the level is the next one planned.
 */
export function playingNow(r: Pick<FinderRun, 'state' | 'part' | 'progress' | 'bursts'>): Playing | null {
	if (r.state !== 'running' || !r.part) return null;
	if (r.part === 'noise') return { title: FINDER_PART_WORDS.noise, line: 'Measuring with the drives at zero.' };
	if (r.part !== 'climb') return { title: FINDER_PART_WORDS[r.part], line: 'Playing. Its response is shown when it ends.' };
	const next = r.progress.next_db;
	const half = r.bursts.at(-1)?.verdict?.half_step === true;
	return { title: `Burst ${r.bursts.length + 1}`, line: `Playing${next === null ? '' : half ? `: a half step before ${shortLevel(next)}` : `: ${shortLevel(next)}`}. Its spectrum and verdict are shown when it ends.` };
}

/** What the exposure stands at against its budget. */
export function budgetWords(e: { ceiling_s: number; budget_s: number | null }): string {
	return e.budget_s === null ? `${timeWords(e.ceiling_s)}, no budget set` : `${timeWords(e.ceiling_s)} of ${timeWords(e.budget_s)}`;
}

export const dateWords = (unix: number): string => new Date(unix * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
