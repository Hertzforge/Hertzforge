/**
 * The Model Finder's words: its states, parts, outcomes and verdicts, each verdict with a mark of
 * its own shape. Display only; the service's own messages are shown as they come.
 */
import type { FinderBurst, FinderClosingVerdict, FinderEndReason, FinderLowered, FinderHoldWhat, FinderOutcome, FinderPlan, FinderPart, FinderProtectionId, FinderRowPart, FinderRun, FinderRunState, FinderWorst } from '$lib/protocol/modelFinder';
import { timeWords } from '$lib/model/modelWords';
import type { Mark as SharedMark } from '../mimo/mimoModel';
import type { RunHead } from '../actions';
import { db } from '../words';

/** The shared marks, and one of its own for an article on its way back. */
export type Mark = SharedMark | 'returning';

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
	not_judged: 'Held: The Last Step Could Not Be Judged',
	far_over: 'Held: A Burst Read Far Over a Limit',
	not_repeatable: 'Held: The Opening Surveys Differ',
	not_reached: 'Held: A Level Was Not Reached',
	overloaded: 'Held: An Input Overloaded',
	survey_over_limit: 'Held: The Survey Went Over a Limit'
};

/** What Continue does after each hold, as the service takes it. */
export const CONTINUE_WORDS: Record<FinderHoldWhat, string> = {
	abrupt: 'goes on with the climb.',
	not_judged: 'goes on to the next level without a verdict on this one.',
	far_over: 'goes to the closing survey. No higher level is played.',
	not_repeatable: 'accepts the two surveys as they are and climbs.',
	not_reached: 'goes to the closing survey.',
	overloaded: 'plays the part again.',
	survey_over_limit: 'plays the part again.'
};
export const END_CLIMB_WORDS = 'goes straight to the closing survey and stores the model.';

/** The holds a person should read as gone wrong, not as a question of judgement. */
export const FAULT_HOLDS: readonly FinderHoldWhat[] = ['abrupt', 'far_over', 'survey_over_limit'];

/** What ended the run, by its name, and what to do about it. */
export const END_REASON_WORDS: Record<FinderEndReason, { title: string; next: string }> = {
	poor_coherence: { title: 'Failed: The Gauges Did Not Follow the Drives', next: "Check that every drive reaches its shaker and every gauge its channel, and each channel's sensitivity. If they are right, the survey is too near the noise: lower the noise, or shape to a higher test." },
	limit_in_noise: { title: 'Failed: A Limit Is Too Near the Noise', next: "Lower that gauge's noise, or raise its limit (a control's comes from the tests) if the article allows it. Then apply the setup and start again." },
	control_gauge: { title: 'Failed: A Control Gauge Does Not Answer', next: "Check that gauge, its cable and its channel's sensitivity. Then start again." },
	survey_too_low: { title: 'Failed: The Survey Did Not Reach Its Level', next: 'Check the amplifier gains, the wiring and the sensitivities. If a gauge was near its limit, check that limit.' },
	not_reached: { title: 'Completed: One Level Was Not Reached', next: 'The model holds the levels that were reached. Read on that burst what kept it down: a limit, a drive ceiling or an overload. Climb again only if you need the level.' },
	exposure_budget: { title: 'Ended: Exposure Budget Spent', next: 'The model holds the levels measured before the budget ran out. To climb further, raise the budget or shorten the bursts, and start a new run.' },
	most_bursts: { title: 'Ended: As Many Bursts as a Run May Play', next: 'The model holds the levels measured so far. Look for the levels that took several tries, and ask for fewer levels in a new run.' },
	drive_ceiling: { title: 'Ended: The Next Level Needs More Drive Than Its Ceiling', next: "The model holds the levels below it. Check that drive's ceiling and gain. Raise the ceiling only if the amplifier and shaker allow it, or lower the climb." },
	response_limit: { title: 'Ended: The Next Level Would Pass a Response Limit', next: 'The model holds the levels below it. Check that the limit is the one the article needs. If it is, this is as high as the climb may go.' },
	shaker_rating: { title: "Ended: The Next Level Is Over the Shaker's Rating", next: 'The model holds the levels below it. Check the shaker record. If it is right, lower the climb or use a larger shaker.' },
	ended_at_hold: { title: 'Climb Ended by a Person at a Hold', next: 'The model holds the levels measured so far. Look at the step the run held at before you climb again.' },
	far_over: { title: 'Climb Ended: A Burst Read Far Over a Limit', next: 'Look at the article and at that gauge before anything else is played. The model holds the levels measured. Find out why the response was so far from its prediction before you climb again.' },
	law_failed: { title: 'Failed: A Drive Could Not Be Worked Out', next: 'Check that every drive moves the control gauges. If two drives do the same, take one out. Then start again.' },
	not_worked_out: { title: 'Failed: A Result Could Not Be Worked Out', next: 'Read the message above. Check that no gauge is dead or overloaded and start again. If it happens again, keep the run folder and report it.' },
	station_failed: { title: 'Failed: The Station Did Not Answer', next: "Check the station's connection and that nothing else uses it. Then start again." }
};

/** What a person does next, after each other way a run ends. */
export const NEXT_WORDS: Record<FinderOutcome, string> = {
	completed: 'Open the model, or start a new run.',
	budget: 'The model holds the levels measured before the budget ran out. To climb further, raise the budget or shorten the bursts, and start a new run.',
	refused_level: 'The model holds the levels below it. Read why the level was refused before you change a limit or a drive ceiling.',
	climb_ended: 'The model holds the levels measured so far. Look at the step the run held at before you climb again.',
	operator_stop: 'Start a new run when you are ready. The closing survey was not played, so nothing says whether the article changed.',
	safe_stop: 'Take control again before you start a new run, and keep this screen connected while it runs.',
	aborted: 'Find out why it was aborted before you start a new run.',
	tripped: 'Read which protection tripped and look at the article and its gauges before you start a new run.',
	failed: 'Read the message above, put right what it names, and start a new run.'
};

/** How a run ended and what to do next, in plain words. */
export function endWords(end: Pick<NonNullable<FinderRun['end']>, 'outcome' | 'reason'>): { title: string; next: string } {
	const named = end.reason ? END_REASON_WORDS[end.reason] : undefined;
	return named ?? { title: FINDER_OUTCOME_WORDS[end.outcome] ?? end.outcome, next: NEXT_WORDS[end.outcome] ?? '' };
}

/** Where in its frame the drives stopped, or null when the run does not say. */
export function stoppedWords(at: NonNullable<FinderRun['end']>['stopped_at']): string | null {
	if (!at) return null;
	return at.samples >= at.of ? 'The drives stopped between two frames.' : `The drives stopped ${at.samples} samples into a frame of ${at.of}.`;
}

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

const CLOSING_MARKS: Record<FinderClosingVerdict, Mark> = { current: 'pass', coming_back: 'returning', drifted: 'warn', changed: 'fail', not_judged_setup: 'unknown', not_judged_burst: 'unknown', compared_only: 'compared' };
export const closingMark = (v: FinderClosingVerdict): Mark => CLOSING_MARKS[v] ?? 'unknown';

type Closing = NonNullable<FinderRun['closing']>;

/** What a closing verdict means for the article, beside the service's own message; null when that says it all. */
export function closingHelp(c: Pick<Closing, 'verdict' | 'surveys'>): string | null {
	if (c.verdict === 'coming_back') return 'This is not an alarm. An article that softens with level can take a while to recover, and the closing surveys were still getting nearer to the opening one. It is not yet known whether it comes back all the way.';
	if (c.verdict !== 'drifted' && c.verdict !== 'changed') return null;
	// a single one that does not match is taken again unless the budget has no room for it
	if (c.surveys === 1) return 'The exposure budget had no room for a second closing survey, so it is not known whether the article was still coming back. Let it rest and check the model again.';
	return 'The closing surveys had stopped getting nearer to the opening one. Look at the article and its mounting. One that is slow to recover can read this way too, so let it rest and check the model again before you take it to be damaged.';
}

/** How many closing surveys were taken and when the last one began. */
export const closingTaken = (c: Pick<Closing, 'surveys' | 'after_s'>): string => (c.surveys === 1 ? 'One closing survey was taken.' : `${c.surveys} closing surveys were taken. The last began ${timeWords(c.after_s)} after the climb.`);

/** What lowered the drive, in words. Each has a color and a hatch of its own where it is drawn. */
export const LOWERED_WORDS: Record<keyof FinderLowered, string> = {
	response_limits: 'Response Limit',
	widened_dips: 'Widened Dip',
	neighbor_bound: 'Neighboring Lines',
	growth_cap: 'Growth Cap'
};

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
	line: string;
}

/** What the drives are playing now, or are about to; null when the run plays nothing. */
export function playingNow(r: Pick<FinderRun, 'state' | 'part' | 'playing' | 'next' | 'bursts'>): Playing | null {
	if (r.state !== 'running' || !r.part) return null;
	if (r.part === 'noise') return { title: FINDER_PART_WORDS.noise, line: 'Measuring with the drives at zero.' };
	if (r.part !== 'climb') return { title: FINDER_PART_WORDS[r.part], line: 'Playing at a low level.' };
	const title = `Burst ${r.bursts.length + 1}`;
	const at = (b: { asked_db: number; kind: FinderBurst['kind'] }) => [shortLevel(b.asked_db), BURST_KIND_WORDS[b.kind].toLowerCase()].filter(Boolean).join(', ');
	const p = r.playing;
	if (p) {
		const stage = `stage ${p.stage + 1} of ${p.stages_db.length}`;
		return { title, line: `Playing ${at(p)}: ${stage}, ${p.settling ? 'settling' : `frame ${p.frames} of ${p.frames_planned}`}.` };
	}
	return { title, line: r.next ? `About to play ${at(r.next)}.` : 'Working out the next burst.' };
}

/** How near a limit a reading is. */
export const overWords = (over_db: number): string => (over_db > 0 ? `${over_db.toFixed(1)} dB over` : `${Math.abs(over_db).toFixed(1)} dB under`);

/** The reading of a burst that came nearest to a cut. Fewer frames scatter more, which the service
 * allows for, so it need not be the highest reading. */
export const nearestCut = (w: FinderWorst, name: (channel: number) => string): string =>
	`Nearest to a cut in this burst: ${name(w.channel)}, ${overWords(w.over_db)} its limit at ${w.hz.toFixed(0)} Hz${w.frames ? `, over ${w.frames} frame${w.frames === 1 ? '' : 's'}` : ''}.`;

/** What the exposure stands at against its budget. */
export const budgetWords = (e: { ceiling_s: number; budget_s: number }): string => `${timeWords(e.ceiling_s)} of ${timeWords(e.budget_s)}`;

/** Where the budget comes from. */
export const budgetFrom = (p: Pick<FinderPlan, 'budget_from'>): string => (p.budget_from === 'plan' ? "three times the plan's own, since the setup sets none" : 'set in the setup');

export const dateWords = (unix: number): string => new Date(unix * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
