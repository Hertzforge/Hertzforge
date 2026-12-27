/**
 * The Model Finder's words: its states, parts, outcomes and verdicts, each verdict with a mark of
 * its own shape. Display only; the service's own messages are shown as they come.
 */
import type { FinderBurst, FinderCeiling, FinderClosing, FinderClosingVerdict, FinderEnd, FinderHold, FinderReading, FinderSetAside, FinderEndReason, FinderLowered, FinderHoldWhat, FinderLeftOut, FinderOpenHoldWhat, FinderOutcome, FinderPlan, FinderPart, FinderProtectionId, FinderRelease, FinderResonance, FinderRowPart, FinderRun, FinderRunState, FinderWorst } from '$lib/protocol/modelFinder';
import { notFoundWhy, timeWords } from '$lib/model/modelWords';
import type { Mark as SharedMark } from '../model/model';
import type { RunHead } from '../actions';
import { db, REGISTER_HELP } from '../words';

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
	closing_survey: 'Closing Survey',
	survey_again: 'Survey Again'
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
	survey_over_limit: 'Held: The Survey Went Over a Limit',
	limit_gauge: 'Held: A Limit Gauge Reads Far Too Low',
	control_gauge: 'Held: A Control Gauge Reads Far Too Low',
	earlier_hold: 'Held: An Earlier Hold Was Not Acknowledged'
};
/** A hold's title; a closing survey's is named as that. */
export const holdTitle = (h: Pick<FinderHold, 'what' | 'part'>): string => (h.what === 'survey_over_limit' && h.part === 'closing_survey' ? 'Held: The Closing Survey Went Over a Limit' : (HOLD_WORDS[h.what] ?? 'Held'));

/** What Continue does after each hold, as the service takes it. */
export const CONTINUE_WORDS: Record<FinderHoldWhat, string> = {
	abrupt: 'goes on with the climb.',
	not_judged: 'goes on to the next level without a verdict on this one.',
	far_over: 'goes to the closing survey. No higher level is played.',
	not_repeatable: 'accepts the two surveys as they are and climbs.',
	not_reached: 'goes to the closing survey.',
	overloaded: 'plays the part again.',
	survey_over_limit: 'plays the part again.',
	limit_gauge: 'goes to the closing survey. No higher level is played, since the gauge may not be guarding its limit.',
	control_gauge: 'goes to the closing survey. No higher level is played, since the next one would drive the article harder to make up for the gauge.',
	earlier_hold: 'acknowledges that hold and starts this run. Look at the article and its setup first.'
};
/** What Continue does at this hold. After a closing survey over a limit there is no climb left to end, so Stop is the other way on. */
export const continueWords = (h: Pick<FinderHold, 'what' | 'part'>): string =>
	h.part !== 'closing_survey' ? CONTINUE_WORDS[h.what]
	: h.what === 'survey_over_limit' ? 'takes the closing survey again, from 12 dB under its level up. Stop ends the run and stores the levels measured, and then nothing says whether the article changed.'
	: 'takes the closing survey again. Stop ends the run and stores the levels measured, and then nothing says whether the article changed.';
export const END_CLIMB_WORDS = 'goes straight to the closing survey and stores the model.';

/** The holds a person should read as gone wrong, not as a question of judgement. */
export const FAULT_HOLDS: readonly FinderHoldWhat[] = ['abrupt', 'far_over', 'survey_over_limit', 'limit_gauge', 'control_gauge', 'earlier_hold'];

/** What a person looks at when a gauge fell: the gauge is suspected and not the article, and the next run needs it sound. */
export const GAUGE_FELL_HELP = 'Suspect the gauge, its cable or its mounting, not the article. With the drives at zero, check that the gauge named above is firmly attached, that its cable is whole and seated at both ends, and that its input and sensitivity are right.';
export const GAUGE_HOLDS: readonly FinderHoldWhat[] = ['limit_gauge', 'control_gauge'];

/** What ended the run, by its name, and what to do about it. */
export const END_REASON_WORDS: Record<FinderEndReason, { title: string; next: string }> = {
	poor_coherence: { title: 'Failed: The Gauges Did Not Follow the Drives', next: "Check that every drive reaches its shaker and every gauge its channel, and each channel's sensitivity. If they are right, the survey is too near the noise: lower the noise, or shape to a higher test." },
	limit_in_noise: { title: 'Failed: A Limit Is Too Near the Noise', next: "Lower that gauge's noise, or raise its limit (a control's comes from the tests) if the article allows it. Then apply the setup and start again." },
	control_gauge: { title: 'Failed: A Control Gauge Does Not Answer', next: "Check that gauge, its cable and its channel's sensitivity. Then start again." },
	survey_line_over: { title: 'Failed: One Line Read Over Its Limit in the Opening Survey', next: 'The message names the line, how far over it read and the level the survey stood at. If that gauge is sound, a sharp resonance there is the likely cause. Starting again unchanged plays the same signal and is likely to stop again. Set Frame to 8192 samples, or to another length if it is that already, and start again. If the survey stood far over the level it looks for, lower the amplifier gain first.' },
	survey_too_low: { title: 'Failed: The Survey Did Not Reach Its Level', next: 'Check the amplifier gains, the wiring and the sensitivities. If a gauge was near its limit, check that limit.' },
	not_reached: { title: 'Completed: One Level Was Not Reached', next: 'The model holds the levels that were reached. Read on that burst what kept it down: a limit, a drive ceiling or an overload. Climb again only if you need the level.' },
	exposure_budget: { title: 'Ended: Exposure Budget Spent', next: 'The model holds the levels measured before the budget ran out. To climb further, raise the budget or shorten the bursts, and start a new run.' },
	most_bursts: { title: 'Ended: As Many Bursts as a Run May Play', next: 'The model holds the levels measured so far. Look for the levels that took several tries, and ask for fewer levels in a new run.' },
	drive_ceiling: { title: 'Ended: The Next Level Needs More Drive Than Its Ceiling', next: "The model holds the levels below it. Check that drive's ceiling and gain. Raise the ceiling only if the amplifier and shaker allow it, or lower the climb." },
	response_limit: { title: 'Ended: The Next Level Would Pass a Response Limit', next: 'The model holds the levels below it. Check that the limit is the one the article needs. If it is, this is as high as the climb may go.' },
	shaker_rating: { title: "Ended: The Next Level Is Over the Shaker's Rating", next: 'The model holds the levels below it. Check the shaker record. If it is right, lower the climb or use a larger shaker.' },
	ended_at_hold: { title: 'Climb Ended by a Person at a Hold', next: 'The model holds the levels measured so far. Look at the step the run held at before you climb again.' },
	ceiling_lowered: { title: 'Climb Ended: The Ceiling Was Lowered', next: 'The model holds the levels measured. Every level left was over the lower ceiling. To climb higher, start a new run and type its ceiling again.' },
	far_over: { title: 'Climb Ended: A Burst Read Far Over a Limit', next: 'Look at the article and at that gauge before anything else is played. The model holds the levels measured. Find out why the response was so far from its prediction before you climb again.' },
	law_failed: { title: 'Failed: A Drive Could Not Be Worked Out', next: 'Check that every drive moves the control gauges. If two drives do the same, take one out. Then start again.' },
	not_worked_out: { title: 'Failed: A Result Could Not Be Worked Out', next: 'Read the message above. Check that no gauge is dead or overloaded and start again. If it happens again, keep the run folder and report it.' },
	station_failed: { title: 'Failed: The Station Did Not Answer', next: "Check the station's connection and that nothing else uses it. Then start again." },
	limit_gauge: { title: 'Climb Ended: A Limit Gauge Read Far Too Low', next: 'Check that gauge, its cable and its mounting: while it reads low, its limit protects nothing. The model holds the levels measured. If the gauge is sound, a resonance moved away from it; raise Gauge Drop only when you know that.' },
	record_incomplete: { title: "Failed: The Run's Folder Is Not Complete", next: "Note what the article has seen from this screen: the folder may not have it. Check that the folder's disk is there and has room, and that nothing deletes from it. Then start a new run." }
};

/** The same two names after another end: before a level was played there is no model, and a stop, an abort or a trip came first. */
const LIMIT_GAUGE_DEAD = { title: 'Failed: A Limit Gauge Does Not Answer', next: 'No level was played. Check that gauge, its cable and its input, and start again. A person may also turn its limit off on the Channels tab; the next run records who did.' };
/** A control gauge that fell in the climb: the levels under it are measured. */
const CONTROL_GAUGE_FELL = { title: 'Climb Ended: A Control Gauge Read Far Too Low', next: 'Suspect that gauge, its cable or its mounting, not the article. Check that it is firmly attached and that its cable and its input are right before you climb again: every level is shaped to what it reads. The model holds the levels measured before it fell.' };

/** What a person does next, after each other way a run ends. */
export const NEXT_WORDS: Record<FinderOutcome, string> = {
	completed: 'Open the model, or start a new run.',
	budget: 'The model holds the levels measured before the budget ran out. To climb further, raise the budget or shorten the bursts, and start a new run.',
	refused_level: 'The model holds the levels below it. Read why the level was refused before you change a limit or a drive ceiling.',
	climb_ended: 'The model holds the levels measured so far. Look at the step the run held at before you climb again.',
	operator_stop: 'Start a new run when you are ready.',
	safe_stop: 'Take control again before you start a new run, and keep this screen connected while it runs.',
	aborted: 'Find out why it was aborted before you start a new run.',
	tripped: 'Read which protection tripped and look at the article and its gauges before you start a new run.',
	failed: 'Read the message above, put right what it names, and start a new run.'
};

const SHORT_OF_PLAN = (done: number, planned: number) => ({ title: `Completed, ${done} of ${planned} Levels Reached`, next: 'The model holds the levels measured. Read under Steps what kept the climb down before you climb again.' });

const REST_AND_SURVEY = 'Let the article rest, then survey it again below. Until a survey finds it back, look at the article and its mounting before you use the model or run a higher level.';
const LOOK_AND_SURVEY = 'Nothing says whether the article changed. Check the gauges, the drives and their cables, then survey it again below before you use the model or run a higher level.';

/** What the closing survey found, for a title, and what it asks a person to do; none where the article reads unchanged. */
export const CLOSING_WORDS: Record<FinderClosingVerdict, { title: string; next: string | null } | null> = {
	current: null,
	came_back: { title: 'Came Back Later', next: null },
	coming_back: { title: 'Not Back Within the Time Allowed', next: REST_AND_SURVEY },
	different: { title: 'Different at the End', next: REST_AND_SURVEY },
	not_judged_setup: { title: 'Closing Survey Not Judged', next: LOOK_AND_SURVEY },
	not_judged_burst: { title: 'Closing Survey Not Judged', next: LOOK_AND_SURVEY },
	compared_only: { title: 'Closing Survey Not Judged', next: LOOK_AND_SURVEY }
};
/** The same for a run that has no closing reading at all. */
const NO_CLOSING = { title: 'No Closing Survey', next: 'Nothing says whether the article changed. Look at the article and its mounting before you use the model.' };
/** What the closing survey found, in the words of a title; null when the article reads unchanged. */
export const closingTitle = (c: Pick<FinderClosing, 'verdict'> | null): string | null => (c ? (CLOSING_WORDS[c.verdict]?.title ?? null) : NO_CLOSING.title);

/** What a stopped run says of its article: the closing surveys it finished, and whether one was playing (`leftOut`, what the stop broke off). */
export function stopSaid(part: FinderPart | null | undefined, finished: number, leftOut: FinderPart | null = null): string {
	if (finished > 0) return `It was stopped after ${finished === 1 ? 'one closing survey, which did not match the opening one' : `${finished} closing surveys, none of which matched the opening one`}. The article was not found back: let it rest, and look at it and its mounting first.`;
	if (part === 'closing_survey' && leftOut !== part) return 'The run had come to its closing survey and nothing was playing when it was stopped, so nothing says whether the article changed.';
	if (part === 'closing_survey') return 'The closing survey was started and stopped before it was finished, so nothing says whether the article changed.';
	return 'The closing survey was not played, so nothing says whether the article changed.';
}

/** How a run ended and what to do next, in plain words. A plain "Completed" is a run no person let past a hold and whose article read unchanged at the end. */
export function endWords(
	end: Pick<NonNullable<FinderRun['end']>, 'outcome' | 'reason'> & { part?: FinderPart | null; left_out?: Pick<FinderLeftOut, 'part'> | null },
	released: Pick<FinderRelease, 'hold' | 'action'>[],
	progress: Pick<FinderRun['progress'], 'levels_done' | 'levels_planned'> | undefined,
	closing: Pick<FinderClosing, 'verdict'> | null,
	surveys: Pick<FinderRun['surveys'][number], 'part'>[] = []
): { title: string; next: string } {
	const short = end.outcome === 'completed' && progress && progress.levels_done < progress.levels_planned ? SHORT_OF_PLAN(progress.levels_done, progress.levels_planned) : undefined;
	let named = end.reason ? END_REASON_WORDS[end.reason] : undefined;
	if (end.reason === 'limit_gauge' && end.outcome === 'failed') named = LIMIT_GAUGE_DEAD;
	if (end.reason === 'control_gauge' && end.outcome === 'climb_ended') named = CONTROL_GAUGE_FELL;
	if (named && end.reason === 'record_incomplete' && end.outcome !== 'failed') named = { title: `${FINDER_OUTCOME_WORDS[end.outcome]}, and the Run's Folder Is Not Complete`, next: named.next };
	let said = named ?? short ?? { title: FINDER_OUTCOME_WORDS[end.outcome] ?? end.outcome, next: NEXT_WORDS[end.outcome] ?? '' };
	if (end.outcome === 'operator_stop') said = { ...said, next: `${said.next} ${stopSaid(end.part, surveys.filter((s) => s.part === 'closing_survey').length, end.left_out?.part)}` };
	const back = closing ? CLOSING_WORDS[closing.verdict] : end.outcome === 'completed' ? NO_CLOSING : null;
	// One that an earlier run left says nothing of this one.
	const past = released.filter((r) => r.action === 'continue' && r.hold !== 'earlier_hold');
	// A run that ended early says why first; what the article then needs comes before a next climb.
	if (end.outcome !== 'completed') return back?.next ? { ...said, next: `${back.next} ${said.next}` } : said;
	const title = back ? `${said.title}, ${back.title}` : said.title;
	if (!past.length) return { title, next: back?.next ?? said.next };
	return {
		title: `${title}, After ${past.length} ${past.length === 1 ? 'Hold Was' : 'Holds Were'} Released`,
		next: past.some((r) => r.hold === 'abrupt') ? 'Look at the article and its mounting, and find out what changed, before you use the model.' : (back?.next ?? said.next)
	};
}

const HELD_FOR: Record<FinderOpenHoldWhat, string> = {
	abrupt: 'the step was abrupt',
	not_judged: 'the step could not be judged',
	far_over: 'the burst read far over a limit',
	not_repeatable: 'the opening surveys differed',
	not_reached: 'the level was not reached',
	overloaded: 'an input overloaded',
	survey_over_limit: 'the survey went over a limit',
	limit_gauge: 'a limit gauge read far under its prediction',
	control_gauge: 'a control gauge read far under its prediction',
	burst_over_limit: 'a burst was cut on a response limit and the run ended before a later one was played to its end',
	earlier_hold: 'a hold that an earlier run left on these channels was not acknowledged'
};

/** One hold that a person released: at which level and why the run held, who let it go on and the reason given. */
export const releasedWords = (r: FinderRelease): string => `${r.hold === 'earlier_hold' ? 'Before anything was driven' : `At ${r.asked_db === null ? 'the survey' : shortLevel(r.asked_db)}`} the run held because ${HELD_FOR[r.hold] ?? r.hold}. ${r.by} ${r.action === 'continue' ? 'let it go on' : 'ended the climb'}: ${r.reason.trim().replace(/\.$/, '')}.`;

/** The hold a run leaves open when it ends: why, what it stops, and what a person does. */
export function openHoldWords(h: NonNullable<FinderEnd['hold']>): { title: string; why: string; next: string } {
	const why = `The run held because ${HELD_FOR[h.what] ?? h.what}, and no person has acknowledged it.`;
	const look = h.what === 'burst_over_limit' || h.what === 'survey_over_limit' || h.what === 'far_over' ? 'Look at the article and at that gauge first.' : h.what === 'limit_gauge' || h.what === 'control_gauge' ? 'Suspect that gauge, its cable or its mounting, not the article, and check them first.' : 'Look at the article and its setup first.';
	return h.recorded
		? { title: 'A Hold Stays Open', why, next: `${look} The next run on these channels, here or from a stored model, holds until a person acknowledges it.` }
		: { title: 'A Hold Stays Open and Could Not Be Recorded', why, next: `${look} The service cannot write its register of holds, so no test drives these channels, no Model Finder run is armed, no survey is taken again and nothing starts from a stored model. ${REGISTER_HELP}` };
}

const ENDED_BY: Record<FinderLeftOut['ended_by'], string> = { abort: 'Aborted', stop: 'Stopped', protection: "Ended by a protection of the run", record: 'Stopped because the record could not be kept', fault: 'Ended by a fault' };

/** What the end of a run broke off, as facts: which, who ended it, how long it was driven and its highest reading. */
export function leftOutFacts(o: FinderLeftOut, name: (channel: number) => string): [string, string][] {
	const out: [string, string][] = [
		['What', o.burst === null ? FINDER_PART_WORDS[o.part] : `Burst ${o.burst}, ${shortLevel(o.asked_db ?? 0)}`],
		['Ended', `${ENDED_BY[o.ended_by]}${o.by ? ` by ${o.by}` : ''}`],
		['Driven For', timeWords(o.time_s)]
	];
	if (o.highest) out.push(['Nearest to a Cut', `${name(o.highest.channel)}, ${overWords(o.highest.over_db)} its limit at ${o.highest.hz.toFixed(0)} Hz`]);
	return out;
}

/** What a release means for using the model; null when none was for an abrupt step. */
export const releasedMeans = (released: Pick<FinderRelease, 'hold'>[]): string | null =>
	released.some((r) => r.hold === 'abrupt') ? 'The response jumped between levels. Do not rely on the model near or above the level where it jumped until you know what changed.' : null;

/** The worst passing of its limit by each gauge in the bursts played, over a whole burst or its running average; none when every gauge stayed under. */
export function limitsPassed(bursts: Pick<FinderBurst, 'n' | 'headroom' | 'highest' | 'outcome'>[]): { channel: number; over_db: number; hz: number; n: number; cut: boolean }[] {
	const worst = new Map<number, { channel: number; over_db: number; hz: number; n: number; cut: boolean }>();
	for (const b of bursts) {
		const read = b.headroom.map((h) => ({ channel: h.channel, over_db: -h.headroom_db, hz: h.hz, n: b.n, cut: b.outcome.what === 'cut' }));
		if (b.highest) read.push({ channel: b.highest.channel, over_db: b.highest.over_db, hz: b.highest.hz, n: b.n, cut: b.outcome.what === 'cut' });
		for (const r of read) if (r.over_db >= 0.05 && r.over_db > (worst.get(r.channel)?.over_db ?? 0)) worst.set(r.channel, r);
	}
	return [...worst.values()].sort((a, b) => b.over_db - a.over_db);
}

/** The resonances the highest level measured did not show, in a sentence; null when it showed them all. */
export function lostWords(resonances: Pick<FinderResonance, 'mode' | 'level_db'>[], bursts: Pick<FinderBurst, 'asked_db' | 'headroom'>[], reason?: NonNullable<FinderRun['end']>['reason']): string | null {
	const levels = bursts.filter((b) => b.headroom.length > 0).map((b) => b.asked_db);
	if (!levels.length) return null;
	const top = Math.max(...levels);
	const lost = resonances.filter((r) => r.level_db === null || r.level_db < top - 0.01).map((r) => r.mode);
	if (!lost.length) return null;
	const one = lost.length === 1;
	return `${one ? 'Resonance' : 'Resonances'} ${lost.length > 6 ? `${lost.slice(0, 6).join(', ')} and ${lost.length - 6} more` : lost.join(', ')} ${one ? 'was' : 'were'} not found at ${shortLevel(top)}${reason === 'limit_gauge' || reason === 'control_gauge' ? `. A ${reason === 'limit_gauge' ? 'limit' : 'control'} gauge read far too low there, which can hide them` : `: ${notFoundWhy(one)}`}.`;
}

/** Whether a resonance's change is one this measurement can tell. */
export const isTold = (r: Pick<FinderResonance, 'change_percent' | 'told_percent'>): boolean => r.told_percent !== null && Math.abs(r.change_percent) >= r.told_percent;

/** How far the article's resonances depend on level, in a sentence that says how small a change could be told; null when none was followed. */
export function dependsWords(resonances: FinderResonance[], closing: Pick<FinderClosing, 'verdict'> | null): string | null {
	const moved = resonances.filter((r) => r.by_level.length > 1).sort((a, b) => Math.abs(b.change_percent) - Math.abs(a.change_percent));
	if (!moved.length) return null;
	const back = closing?.verdict === 'current' ? ' The closing survey found it back where it was.' : closing?.verdict === 'came_back' ? ' A survey taken again after the run found it back where it was.' : '';
	const percent = (v: number | null) => `${Number((v ?? 0).toPrecision(2))}%`;
	const changed = moved.filter(isTold);
	if (!changed.length) {
		const least = percent(Math.max(...moved.map((r) => r.told_percent ?? 0)));
		return `No change with level that this measurement can tell. It can tell one of ${least} or more${moved.length > 1 ? ' in every resonance' : ''}.`;
	}
	const top = changed[0];
	return `Resonance ${top.mode} ${top.change_percent < 0 ? 'fell' : 'rose'} ${Math.abs(top.change_percent).toFixed(2)}% with level, from ${Number(top.survey_hz.toPrecision(4))} Hz in the survey to ${Number(top.hz.toPrecision(4))} Hz at ${shortLevel(top.level_db)}${changed.length > 1 ? `, the most of ${changed.length} that changed` : ''}. The smallest change this measurement can tell there is ${percent(top.told_percent)}.${back}`;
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

/** What the opening pair differ by, and why the run held when the band as a whole does not show it. */
export function repeatWords(r: NonNullable<FinderRun['repeat']>, held: boolean): string {
	const said = `The two differ by ${Number(r.reading.toPrecision(3))}% (${Number(r.noise.toPrecision(3))}% from averaging alone).`;
	const whole = r.reading > r.changed_above && r.reading > 1.5 * r.noise;
	return held && !whole ? `${said} That is the band over all gauges. One gauge alone differs by more than averaging explains, so the run held.` : said;
}

/** A burst's verdict on its step. A burst that left none is not judged, and one that was refused was not played. */
export function verdictMark(b: Pick<FinderBurst, 'verdict' | 'outcome'>): MarkWords {
	const v = b.verdict;
	if (!v && b.outcome.what === 'refused') return { mark: 'unknown', word: BURST_OUTCOME_WORDS.refused };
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
	stopped: 'Stopped',
	lowered: 'Ceiling Lowered'
};

/** What a run's levels do not say. */
export const NOT_CERTIFIED = 'Model Finder reports what it played; it does not certify any level as safe for another signal. On an article with two states at one drive level no protection can bound how far or how long a response goes over its limit: the ceiling a person types bounds only what the climb itself plays.';

/** The ceiling a person typed and the highest level played, in one line; null when nobody typed one. */
export function typedCeilingWords(c: FinderCeiling): string | null {
	const [first, ...lowered] = c.typed?.given ?? [];
	if (!first) return null;
	const n = (v: number, d: number) => Number(v.toPrecision(d));
	const top = c.typed!.highest_percent;
	return `Ceiling typed by ${first.by}: ${n(first.percent, 4)}% of the highest test${lowered.map((g) => `, lowered to ${n(g.percent, 4)}% by ${g.by}`).join('')}. ${top === null ? 'No level was played.' : `Highest level played: ${n(top, 3)}%.`}`;
}

/** The ceiling in force, percent of the highest test: the last a person typed, else the plan's. */
export const ceilingInForce = (c: FinderCeiling): number => c.typed?.given.at(-1)?.percent ?? c.percent;

export const BURST_KIND_WORDS: Record<FinderBurst['kind'], string> = { ladder: '', half_step: 'Half Step', retry: 'Tried Again' };

const CLOSING_MARKS: Record<FinderReading['verdict'], Mark> = { current: 'pass', came_back: 'pass', coming_back: 'returning', different: 'warn', not_judged_setup: 'unknown', not_judged_burst: 'unknown', not_measured: 'unknown', compared_only: 'compared' };
/** The mark of a comparison with the opening survey; one that differs a lot has a shape of its own. */
export const closingMark = (r: Pick<FinderReading, 'verdict' | 'size'>): Mark => (r.verdict === 'different' && r.size === 'changed' ? 'fail' : (CLOSING_MARKS[r.verdict] ?? 'unknown'));

/** What a closing verdict means for the article, beside the service's own message; null when that says it all. */
export function closingHelp(c: Pick<FinderClosing, 'verdict' | 'surveys'>): string | null {
	// One that matched the first time never saw the article away.
	if (c.verdict === 'current') return `${c.surveys > 1 ? 'The article came back from the climb. ' : ''}This does not say that the article responds alike at every level.`;
	if (c.verdict === 'came_back') return 'The article had not come back when the run ended. This does not say that the article responds alike at every level.';
	return null;
}

/** The level a survey was taken at, when it stayed under the opening one's. The reading's own message says why. */
export const stageWords = (stage_db: number | undefined): string => (stage_db ? `Taken ${-stage_db} dB under the opening survey's level.` : '');

/** One gauge that a survey left out, and what to look at. */
export const setAsideWords = (a: FinderSetAside, name: (channel: number) => string): string =>
	a.silent ? `${name(a.channel)} reads only its noise floor.` : `${name(a.channel)} reads ${a.under_db.toFixed(1)} dB under what the opening survey predicts; the others ${Math.abs(a.others_db) < 1 ? 'read as it predicts' : `read about ${Math.abs(a.others_db).toFixed(1)} dB ${a.others_db < 0 ? 'over' : 'under'} it`}.`;
export const SET_ASIDE_HELP = 'It is left out of the comparison. Check the gauge, its cable and its mounting before you trust the reading.';

/** What Survey Again plays and what it adds to the exposure, said before it is pressed. */
export function againWords(r: Pick<FinderRun, 'plan' | 'exposure'>): string | null {
	const row = r.plan.rows.find((x) => x.part === 'closing_survey');
	if (!row) return null;
	const after = r.exposure.ceiling_s + row.ceiling_s;
	const over = r.exposure.budget_s !== null && after > r.exposure.budget_s ? ', which is over it' : '';
	return `Plays one more survey at ${Number(row.response_percent.toPrecision(2))}% of the highest test for ${timeWords(row.time_s)}, which counts as ${timeWords(row.ceiling_s)} at the ceiling. The article would then have seen ${timeWords(after)} of the budget of ${timeWords(r.exposure.budget_s)}${over}.`;
}

/** A stored model's levels: how many, and the highest response measured, with what was asked beside it when they differ. */
export function levelsWords(m: Pick<NonNullable<FinderRun['model']>, 'levels' | 'highest_db' | 'reached_db'>): string {
	const asked = m.highest_db !== null && Math.abs(m.highest_db - m.reached_db) >= 0.05 ? ` (asked ${db(m.highest_db)})` : '';
	return `${m.levels}, the survey among them. The highest reached ${db(m.reached_db)} against the highest test${asked}`;
}

/** What lowered the drive, in words. Each has a color and a hatch of its own where it is drawn. */
export const LOWERED_WORDS: Record<keyof FinderLowered, string> = {
	response_limits: 'Response Limit',
	widened_dips: 'Widened Dip',
	neighbor_bound: 'Neighboring Lines',
	growth_cap: 'Growth Cap'
};

/** What each protection does, in one line. */
export const PROTECTION_HELP: Record<FinderProtectionId, string> = {
	measured_limit: 'Watches the running response of every limited gauge and cuts the burst when a reading passes its full-level limit by more than averaging explains: several dB over the first frames, less as the average grows. A large excess is cut inside a frame length, without waiting for the frame to end. That shortens an excess; it does not prevent one. A smaller passing is not cut; it is named when the run ends.',
	widened_dips: 'Widens each dip the drive has at a resonance, so a resonance that moves with level stays inside the dip and is not driven at full drive.',
	neighbor_bound: 'Bounds each line of the drive against its neighbors, so a frequency where the article barely responds is not driven with a spike.'
};

/** A protection's settings as it runs with them. */
export function protectionSettings(id: FinderProtectionId, s: Record<string, number>): string {
	const n = (v: number | undefined) => (v === undefined ? '-' : String(Number(v.toPrecision(3))));
	if (id === 'measured_limit') return `Cuts ${n(s.cut_db)} dB over the limit${s.quick_db === undefined ? '' : `, ${n(s.quick_db)} dB over on few frames`}${s.frame_db === undefined ? '' : `, ${n(s.frame_db)} dB over inside a frame length`}; holds a level predicted ${n(s.hold_db)} dB over it.`;
	if (id === 'widened_dips') return `Follows a resonance that moves by up to ${n(s.shift_percent)}%.`;
	return `Within ${n(s.octaves)} octave, no line more than ${n(s.over_db)} dB over its neighbors.`;
}

/** A level by its place under the ceiling. */
export const levelWords = (v: number | null | undefined): string => (v === null || v === undefined ? 'Survey' : v === 0 ? 'Ceiling' : `${db(v)} from ceiling`);
export const shortLevel = (v: number | null | undefined): string => (v === null || v === undefined ? 'Survey' : v === 0 ? '0 dB (ceiling)' : db(v, Number.isInteger(v) ? 0 : 1));

/** The one level a burst played, by its number in the model, with what was asked and what was measured as its values. */
export function levelFacts(b: Pick<FinderBurst, 'asked_db' | 'response_db' | 'level' | 'measured_db'>): string {
	const asked = `Asked ${b.asked_db === 0 ? '0 dB' : shortLevel(b.asked_db)} from the ceiling, ${db(b.response_db)} from the highest test.`;
	const measured = b.measured_db === undefined || b.measured_db === null ? '' : ` Measured ${db(b.measured_db)} from the highest test.`;
	return `${b.level === undefined || b.level === null ? '' : `Level ${b.level} of the model. `}${asked}${measured}`;
}

export interface Playing {
	title: string;
	line: string;
}

/** What the drives are playing now, or are about to; null when the run plays nothing. */
export function playingNow(r: Pick<FinderRun, 'state' | 'part' | 'playing' | 'next' | 'bursts'>): Playing | null {
	if (r.state !== 'running' || !r.part) return null;
	if (r.part === 'noise') return { title: FINDER_PART_WORDS.noise, line: 'Measuring with the drives at zero.' };
	if (r.part === 'survey_again') return { title: FINDER_PART_WORDS.survey_again, line: 'Playing once at a low level, to compare with the opening survey.' };
	if (r.part !== 'climb') return { title: FINDER_PART_WORDS[r.part], line: r.part === 'closing_survey' ? 'Playing at a low level, again until the article is back or its time is up.' : 'Playing at a low level.' };
	const title = `Burst ${r.bursts.length + 1}`;
	const at = (b: { asked_db: number; kind: FinderBurst['kind'] }) => [shortLevel(b.asked_db), BURST_KIND_WORDS[b.kind].toLowerCase()].filter(Boolean).join(', ');
	const p = r.playing;
	if (p) {
		const stage = `stage ${p.stage + 1} of ${p.stages_db.length}`;
		return { title, line: `Playing ${at(p)}: ${stage}, ${p.settling ? 'settling' : `frame ${p.frames} of ${p.frames_planned}`}.` };
	}
	return { title, line: r.next ? `About to play ${at(r.next)}.` : 'Working out the next burst.' };
}

/** The burst playing or about to play, named as the finished ones are: its number and its level. */
export function playingStep(r: Pick<FinderRun, 'playing' | 'next' | 'bursts'>): string {
	const b = r.playing ?? r.next;
	return b ? `${r.bursts.length + 1}. ${shortLevel(b.asked_db)}` : `Burst ${r.bursts.length + 1}`;
}

/** How near a limit a reading is. */
export const overWords = (over_db: number): string => (over_db > 0 ? `${over_db.toFixed(1)} dB over` : `${Math.abs(over_db).toFixed(1)} dB under`);

/** How long the response is estimated to have stood over a limit, and what that is at the limit by two fatigue curves. */
export const overLimitWords = (o: NonNullable<FinderBurst['over_limit']>): string =>
	`Over a limit for ${timeWords(o.time_s)}. By a fatigue curve that is as much as ${o.equivalents.map((e) => `${timeWords(e.seconds)} at the limit (exponent ${e.exponent})`).join(' or ')}. Neither figure is a life estimate.`;

/** The reading of a burst that came nearest to a cut. Fewer frames scatter more, which the service
 * allows for, so it need not be the highest reading. `playing` while the burst still is. */
export const nearestCut = (w: FinderWorst, name: (channel: number) => string, playing = false): string =>
	`Nearest to a cut while it played: ${name(w.channel)}, ${overWords(w.over_db)} its limit at ${w.hz.toFixed(0)} Hz${w.frames ? `, averaged over ${w.frames} frame${w.frames === 1 ? '' : 's'}${playing ? ' so far' : ''}` : ''}.`;

/** What the exposure stands at against its budget. */
export const budgetWords = (e: { ceiling_s: number; budget_s: number | null }): string => `${timeWords(e.ceiling_s)} of ${timeWords(e.budget_s)}`;

/** Where the budget comes from. */
export const budgetFrom = (p: Pick<FinderPlan, 'budget_from'>): string => (p.budget_from === 'plan' ? "three times the plan's own, since the setup sets none" : 'set in the setup');

export const dateWords = (unix: number): string => new Date(unix * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
