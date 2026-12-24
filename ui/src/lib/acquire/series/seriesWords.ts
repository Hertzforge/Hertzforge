/**
 * The words of the Series board: states, steps, who acts, what each rule found and what each
 * release will do (docs/series.md). The terms a person signs are not here: the control service
 * sends those, and the screen shows them as they are. Pure.
 */

import type { SeriesActor, SeriesChoice, SeriesDecision, SeriesRule, SeriesSaved, SeriesState, SeriesStep, SeriesStepKind, SeriesTerm } from '$lib/protocol/series';
import { formatNumber } from '$lib/viz/format';
import { sentence, type Mark } from '../mimo/mimoModel';

/** The service's reason on a hardware station, word for word (`series_simulator_only`). */
export const SIMULATOR_ONLY = 'A series runs on the simulator only, and a hardware station is selected.';

export const NO_AGENT_SIGNS = "A signature is a person's act. An agent or a rule that sends one is refused by the control service, whatever level it was handed.";

/** On the test's own screen, where the acts at a check are refused while a series is under way. */
export const BELONGS = 'This test belongs to a series: decide on the Series board.';

export type StateMark = 'none' | 'sign' | 'ready' | 'running' | 'stopping' | 'stopped' | 'done' | 'ended';

export const STATE_WORDS: Record<SeriesState, { word: string; mark: StateMark }> = {
	none: { word: 'No Series Loaded', mark: 'none' },
	unsigned: { word: 'Waiting for the First Signature', mark: 'sign' },
	ready: { word: 'Signed, Not Started', mark: 'ready' },
	running: { word: 'Running', mark: 'running' },
	waiting_for_signature: { word: 'Waiting for the Second Signature', mark: 'sign' },
	stopped: { word: 'Stopped for a Person', mark: 'stopped' },
	completed: { word: 'Completed', mark: 'done' },
	ended: { word: 'Ended', mark: 'ended' }
};

export type StepMark = SeriesStep['state'] | 'sign';

export const STEP_STATE_WORDS: Record<StepMark, string> = {
	pending: 'Waiting',
	running: 'Running',
	done: 'Done',
	stopped: 'Stopped for a Person',
	left_out: 'Left Out',
	sign: 'Waiting for a Signature'
};

/** How a step is shown: the signing step under way waits for a person, nothing runs. */
export function stepMark(s: SeriesStep, state: SeriesState): StepMark {
	return s.step === 'sign' && state === 'waiting_for_signature' && s.state !== 'done' ? 'sign' : s.state;
}

export const STEP_WORDS: Record<SeriesStepKind, string> = {
	model: 'Article Model',
	tailor: 'Tailor',
	sign: 'Sign the Tailored Revisions',
	check_before: 'Check Before',
	run: 'Run',
	check_after: 'Check After'
};

export function stepTitle(s: Pick<SeriesStep, 'step' | 'test'>): string {
	return s.step === 'tailor' && s.test ? `Tailor ${s.test}` : STEP_WORDS[s.step];
}

/** Who acts in a step. */
export const BY_WORDS: Record<SeriesStep['by'], { word: string; title: string }> = {
	person: { word: 'Person', title: 'Waits for a person. No rule and no agent may do it.' },
	run: { word: 'Station', title: 'Plays on the station and drives the article.' },
	rule: { word: 'Rules', title: 'Decided by the rules, inside what was signed.' },
	code: { word: 'Computed', title: 'Worked out from what was measured. Nothing plays.' }
};

export function actorWords(a: SeriesActor | null): string {
	if (a === null) return '-';
	if (a === 'rules') return 'The rules';
	return 'person' in a ? a.person : `${a.agent} (agent)`;
}

/** What each rule found, as a title. */
export const RULE_WORDS: Record<SeriesRule, string> = {
	model_current: 'The Model Is Current',
	model_other_unit: 'The Model Is of Another Unit',
	model_closing: "The Model's Closing Check Is Not Current",
	model_abrupt: 'A Step of the Climb Was Abrupt',
	model_not_the_one: 'The Model Is Not the One Signed',
	model_ended: 'Model Finder Ended Early',
	tailored_inside: 'Tailored Inside the Policy',
	tailored_for_person: 'The Tailored Revision Needs a Person',
	tailored_refused: 'The Tailored Revision Is Not Allowed',
	not_tailored: 'No Tailored Revision',
	revision_as_signed: 'The Revision Is as Signed',
	revision_changed: 'The Revision Changed After Signing',
	before_current: 'The Check Before Read Current',
	before_drifted_step: 'Drifted Before the Test, Signed to Go On',
	before_drifted: 'The Check Before Read Drifted',
	before_compared_step: 'Compared Only Before the Test, Signed to Go On',
	before_compared: 'The Check Before Could Only Compare',
	before_alarm: 'The Check Before Raised an Alarm',
	before_changed: 'The Article Had Changed Before the Test',
	before_setup_fault: 'The Check Before Found a Fault in the Setup',
	before_burst_again: 'The Check Before Is Repeated Once',
	before_burst: 'The Check Before Could Not Be Judged',
	before_not_this: 'The Check Before Is Not of This Test',
	before_failed: 'The Check Before Could Not Be Carried Out',
	run_completed: 'The Test Completed and Passed',
	run_recipe: 'A Pass Condition Was Not Met',
	run_not_judged: 'A Pass Condition Was Not Judged',
	run_not_started: 'The Test Did Not Start',
	run_held: 'The Test Is Held',
	run_ended: 'The Test Ended Early',
	run_above: 'The Test Started Higher Than Allowed',
	after_current: 'The Check After Read Current',
	after_drifted_step: 'Drifted After the Test, Signed to Go On',
	after_drifted: 'The Check After Read Drifted',
	after_compared_step: 'Compared Only After the Test, Signed to Go On',
	after_compared: 'The Check After Could Only Compare',
	after_alarm: 'The Check After Raised an Alarm',
	after_changed: 'The Article Still Reads Changed After the Test',
	after_changed_during: 'The Article Changed During the Test',
	after_setup_fault: 'The Check After Found a Fault in the Setup',
	after_burst_again: 'The Check After Is Repeated Once',
	after_burst: 'The Check After Could Not Be Judged',
	after_not_this: 'The Check After Is Not of This Test',
	step_failed: 'The Step Could Not Be Carried Out',
	person_stopped: 'Somebody Asked for a Stop',
	seat_lost: 'Nobody Was in Control',
	revision_declined: 'A Person Did Not Sign This Test',
	signing_declined: 'A Person Did Not Sign the Tailored Revisions'
};

const ACT_WORDS: Record<Exclude<SeriesDecision['rule'], SeriesRule>, string> = {
	signed_series: 'First Signature',
	signed_setups: 'Second Signature',
	started: 'Started',
	stop_asked: 'Stop Asked For',
	released: 'Stop Released',
	declared_untouched: 'Setup Declared Untouched',
	proposed: 'Proposed by an Agent',
	put_aside: 'Proposal Put Aside',
	declined: 'Not Signed',
	put_down: 'Series Put Down',
	series_completed: 'Series Completed',
	series_ended: 'Series Ended'
};

export function decisionTitle(rule: SeriesDecision['rule']): string {
	return (RULE_WORDS as Record<string, string>)[rule] ?? (ACT_WORDS as Record<string, string>)[rule] ?? rule.replaceAll('_', ' ');
}

/** Where a series loaded before stood. */
export function savedWords(s: Pick<SeriesSaved, 'state' | 'put_down' | 'outcome'>): string {
	if (s.outcome) return s.outcome.replace(/\.$/, '');
	if (s.state === null) return 'Its folder does not say where it stood';
	const word = s.state === 'running' ? 'Interrupted while it was running' : STATE_WORDS[s.state].word;
	return s.put_down ? `Put down by a person: ${word}` : word;
}

/** The service's own words for a stop its restart made. */
export function afterRestart(why: readonly string[]): boolean {
	return why.some((w) => w.startsWith('The service restarted'));
}

// --- releases --------------------------------------------------------------------------------

const RELEASE_LABELS: Record<SeriesChoice, string> = {
	again: 'Do the Step Again',
	go_on: 'Go On',
	tailor_again: 'Tailor Again',
	leave_out: 'Leave the Test Out',
	resume: 'Resume',
	end: 'End the Series'
};

const AGAIN: Record<SeriesStepKind, string> = {
	model: 'The article model is made or read again from the beginning, and judged again.',
	tailor: 'The test is tailored again and judged again.',
	sign: 'The step is carried out again.',
	check_before: 'The signed revision is read again, the low-level check is played again from its beginning, and the same rules judge it.',
	run: 'The check before the test is played again, then the test runs again from its beginning.',
	check_after: 'The low-level check is played again and the same rules judge it.'
};

const GO_ON: Record<SeriesStepKind, string> = {
	model: 'You accept the model as it is, and the tests are tailored to it.',
	tailor: 'You accept this revision as it is. It still waits for the second signature, which names you.',
	sign: 'The series goes on.',
	check_before: 'You take the finding on yourself and the test starts from the stored model and climbs its own start-up levels. It never starts at level.',
	run: 'You take the finding on yourself, and the check after the test follows. The test does not count as completed.',
	check_after: 'You take the finding on yourself and the series goes on. The next test starts from the model and climbs its own start-up levels.'
};

/** One release of a stop: its button's words and what it will do. */
export function releaseWords(choice: SeriesChoice, rule: SeriesRule, step: SeriesStepKind): { label: string; does: string } {
	const label = RELEASE_LABELS[choice];
	switch (choice) {
		case 'again':
			return { label, does: AGAIN[step] };
		case 'go_on':
			return { label, does: rule === 'run_held' ? 'First take the held run on, or stop it, on the MIMO Random screen. The check after it follows. The test does not count as completed.' : GO_ON[step] };
		case 'tailor_again':
			return { label, does: 'The test is tailored again and judged again, and the series waits for the second signature again.' };
		case 'leave_out':
			return { label, does: 'This test is not run. Its steps are marked left out and the series goes on with the next test.' };
		case 'resume':
			return { label, does: 'The series goes on from here. A test that was checked and not started is checked again first.' };
		case 'end':
			return { label, does: 'The series ends here and cannot go on. What has run stays recorded.' };
	}
}

export const STOP_WORDS = 'Stop the Series ramps a test under way down, and no further step begins. That test cannot be continued: it can be run again from its start. The series can go on.';

/** For a page that was reloaded while a series is under way, and for a copy of the page in control. */
export const TAKE_BACK = 'This page was reloaded and does not control the station. The series holds at its next step until somebody is in control. Taking control back lets it go on for this page.';
export const TAKE_BACK_FROM_ANOTHER = 'Another page is in control, and this one is a copy of it or was reloaded. Taking control back lets the series go on for this page, and the other page can then only watch.';

// --- what is signed --------------------------------------------------------------------------

export const TERM_WORDS: Record<SeriesTerm['term'], string> = { on_drifted: 'If a Check Reads Drifted', on_compared: 'If a Check Can Only Compare', start_mode: 'How It Starts', record_inputs: 'Recording of Its Inputs', two_people: 'Who Gives the Second Signature' };

export const VALUE_WORDS: Record<SeriesTerm['value'], string> = { person: 'Stop for a Person', compare: 'Compare Only', step: 'Start From the Model', at_level: 'Start at Level', on: 'On', required: 'Another Person', not_required: 'May Be the Same Person' };

/** A term's value beside its name: what is done about a finding, the way of a start. */
export function termValue(t: SeriesTerm): string {
	return t.term !== 'start_mode' && t.value === 'step' ? 'Go On, Starting From the Model' : VALUE_WORDS[t.value];
}

/** The service's words, with a value it writes in backticks given the name the board has for it. */
export function plainWords(words: string): string {
	return kept(words.replace(/`([^`]*)`/g, (_, v: string) => (VALUE_WORDS as Record<string, string>)[v] ?? v));
}

/** A number stays on one line with its unit. */
const kept = (words: string) => words.replace(/(\d) (?=(?:s|min|h|Hz|dB|g|V|percent)\b)/g, '$1\u00a0');

/** The service's words as a sentence of their own. */
export const says = (words: string): string => plainWords(sentence(words));

/** The words that are signed say "in Step" for this way of starting. */
export const STEP_MEANS = 'Step, in these words, is Start From the Model: the test begins from the stored model and climbs its own start-up levels.';

/** What signing without the untouched statement leads to, under these terms. */
export function untouchedMeans(terms: readonly SeriesTerm[]): string {
	return terms.some((t) => t.term === 'on_compared' && t.value === 'step')
		? 'Not stated: a check can only compare, so every test starts from the model and none starts at level.'
		: 'Not stated: with these terms the series will stop at its first check, which can then only compare.';
}

/** Two typed names are one person's, as the control service compares them. */
export const sameName = (a: string, b: string): boolean => plainName(a) === plainName(b);
const plainName = (n: string) => n.trim().split(/\s+/).join(' ').toLowerCase();

/** Why a typed name does not do as a signer's yet, or null. */
export function nameWanting(name: string): string | null {
	const n = name.trim();
	if (!n) return 'Give your full name: it is kept in the record.';
	return n.length < 2 ? 'Give your full name: one letter does not say who you are.' : null;
}

type Obj = Record<string, unknown>;
export const obj = (v: unknown): Obj => (typeof v === 'object' && v !== null && !Array.isArray(v) ? (v as Obj) : {});
export const list = (v: unknown): unknown[] => (Array.isArray(v) ? v : []);
export const str = (v: unknown): string => (typeof v === 'string' ? v : typeof v === 'number' ? formatNumber(v) : '');
const hz = (a: unknown, b: unknown) => (b === null || b === undefined ? `${str(a)} Hz and above` : `${str(a)} to ${str(b)} Hz`);
const pair = (v: unknown) => `${str(list(v)[0])} to ${str(list(v)[1])}`;

/** One change a tailored revision makes to the issued specification, in words. */
export function changeWords(change: unknown): string {
	const c = obj(change);
	switch (c.class) {
		case 'notches':
			return `Notch, ${hz(c.start_hz, c.stop_hz)}, ${str(c.depth_db)} dB deep`;
		case 'reference':
			return `Cross terms written, ${hz(c.low_hz, c.high_hz)}: coherence ${pair(c.coherence)}, phase ${pair(c.phase_deg)} degrees`;
		case 'reshape':
			return `Level changed at ${str(c.gauge)}, ${hz(c.low_hz, c.high_hz)}: up ${str(c.up_db)} dB, down ${str(c.down_db)} dB`;
		default:
			return JSON.stringify(change);
	}
}

/** The start of a hash, for a line that is read; the whole one is beside it wherever it is signed. */
export function shortHash(h: string | null | undefined): string {
	return h ? h.replace(/^sha256:/, '').slice(0, 12) : '-';
}

/** Words with each whole hash in them cut to its start, for a list that is read at a glance. */
export const shortHashes = (words: string): string => words.replace(/(?:sha256:)?[0-9a-f]{64}/g, shortHash);

/** A recipe's verdict on a run, sealed by the service that judged it, or why there is none. */
export function verdictWords(v: unknown): { name: string; mark: Mark; word: string; why: string } {
	const o = obj(v);
	const name = str(obj(o.recipe).id);
	const why = str(o.not_judged) || list(o.reasons).map(str).join('; ');
	if (o.verdict === 'pass') return { name, mark: 'pass', word: 'Met', why };
	if (o.verdict === 'fail') return { name, mark: 'fail', word: 'Not Met', why };
	return { name, mark: 'warn', word: 'Not Judged', why };
}

/** What a step answered has something to show beyond the rule's words. */
export const hasFound = (saw: Record<string, unknown> | null | undefined): boolean => ['checked', 'completed', 'ended', 'predicted', 'tailored', 'model'].includes(str(saw?.outcome));

/** A share of the response, as a person says it: 0.163 is 16.3 percent. */
export const share = (v: unknown): string => (typeof v === 'number' ? `${formatNumber(v * 100, 3)}%` : '-');

/** A folder by its own name. */
export const folderName = (path: unknown): string => str(path).split(/[/\\]/).filter(Boolean).at(-1) ?? '';
