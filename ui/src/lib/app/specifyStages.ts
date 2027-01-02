/** What the service says of a derivation and of an environment, read from the tables of
 * `project.derivation_stages`, `project.open_findings` and `project.plan_specifications` by their
 * column headings. */
import type { ParamValue, ParamValues } from '$lib/forms/params';
import type { OperationDescriptor, ParamDescriptor, SourceClass, ProjectObject, View } from '$lib/protocol/types';

export interface Stage {
	name: string;
	/** In the service's words: Not started, Not needed, In work, Done, Needs a person or Inputs changed since issue. */
	state: string;
	summary: string;
	/** The ids of the operations offered at it, in order. */
	operations: string[];
	/** How many findings wait at it. */
	waiting: number;
	/** The operation it opens on, the one the derivation needs next there; '' for its first. */
	opensOn: string;
}

/** A form a finding names: the operation, the stage it is offered at and what it starts with. */
export interface Opening extends Answer {
	stage?: string;
}
export interface Finding {
	/** What it is told apart by: two findings can have the same words. */
	id: string;
	stage: string;
	/** The name it is accepted by. */
	finding: string;
	/** Its words for a person, each number with its unit. */
	said: string;
	/** How much it matters, in the service's words: Blocks issue, Needs a look or Note. */
	matters: string;
	/** What it would do to the result; '' when `finding` says it. */
	effect: string;
	/** What clears it. */
	action: string;
	/** Whether accepting it by name settles it. */
	accepts: boolean;
	/** What a person can press to answer it, each an operation with its values. */
	offers: Answer[];
	/** The forms that may answer it, each to open filled in and never to run. */
	opens: Opening[];
	/** The field of a step that clears it once it is put right; null where the service names none. */
	field: { step: number; operation: string; param: string } | null;
	/** Why nobody can accept it, in the service's words; '' for one a person can. */
	whyNot: string;
	/** The number of the step it was found by; '' for one about no one step. */
	step: string;
	/** Every step it is of, `step` first, where it names several. */
	steps: string[];
	/** The screened record it is of and its number there, for one Apply Action settles. */
	record: string;
	number: string;
	/** What Apply Action takes for it, in the words of its form. */
	actions: string[];
	/** On the first of several the service says are of one kind: how many there are, and where. */
	ofKind: string;
}

/** One event of an environment: what it will issue, and every revision issued from it. */
export interface Planned {
	event: string;
	status: string;
	/** What is missing before the next revision; '' for nothing. */
	needs: string;
	/** Oldest first; `now` says whether it is as issued, changed since or superseded, and by which. */
	issued: { specification: string; revision: string; now: string; object: string }[];
}

/** Who chose a value, in the word its chip shows. */
export type Chooser = 'PERSON' | 'DEFAULT' | 'AGENT' | 'APPROVED';

export interface Chosen {
	/** The param's label. */
	param: string;
	/** Its own name, as the operation takes it. */
	key: string;
	/** As the param holds it, for a form opened on it. */
	value: string;
	/** The value for a person, with its unit; '' where the service gives none. */
	shown: string;
	by: Chooser;
	/** The agent's name, or who approved what it chose. */
	name: string;
}

/** What one agent brought in from one file, and a person has not confirmed. */
export interface BroughtIn {
	file: string;
	agent: string;
	names: string[];
}

/** The objects that wait for a person to confirm them, those of one file and one agent as one. */
export function broughtTogether(objects: { name: string; brought_from?: { file: string; agent: string } }[]): BroughtIn[] {
	const out: BroughtIn[] = [];
	for (const { name, brought_from: from } of objects) {
		if (!from) continue;
		const held = out.find((each) => each.file === from.file && each.agent === from.agent);
		if (held) held.names.push(name);
		else out.push({ ...from, names: [name] });
	}
	return out;
}

/** What waits of an import, in a line: how much of it, whose, and that it does not hold yet. */
export function broughtSaid({ file, agent, names }: BroughtIn): string {
	const one = names.length === 1;
	return `${one ? names[0] : `${names.length} objects`} brought in from ${file} by the agent${agent && ` ${agent}`} ${one ? 'waits' : 'wait'} for a person: what ${one ? 'it says' : 'they say'} a person did does not hold until ${one ? 'it is' : 'they are'} confirmed here.`;
}

export interface Step {
	number: string;
	stage: string;
	done: string;
	operation: string;
	read: string;
	made: string;
	/** The names in `read` and in `made`, a name with a comma in it whole. */
	reads: string[];
	makes: string[];
	note: string;
	chosen: Chosen[];
	/** What a person reading its result has to know, in words: a level held past the data, channels pooled, the order of a margin and a floor. */
	facts: { fact: string; said: string }[];
	/** Recorded by hand, for work no operation recorded. */
	byHand: boolean;
	/** The operation whose form does the step again; '' where nothing can. */
	again: string;
	/** Why nothing can do it again, in words. */
	notAgain: string;
}

/** How the record says what a step did: a step that wrote into the object it read changed it, and the object that was issued is said to be that. */
export function didSaid(step: Pick<Step, 'reads' | 'makes' | 'read'>, issued: readonly string[] = []): { verb: string; read: string } {
	const within = step.makes.length > 0 && step.makes.every((name) => step.reads.includes(name));
	const read = within ? step.reads.filter((name) => !step.makes.includes(name)).join(', ') : step.read;
	const isIssued = step.makes.some((name) => issued.includes(name));
	return { verb: within ? 'changed' : isIssued ? 'made what was issued as' : 'made', read };
}

/** A source of the event, or what a Screen or Reduce step made of one, which is still that source. */
export interface Became {
	object: string;
	/** The event's source it is of. */
	of: string;
	class: SourceClass;
	/** The number of the step that made it; 0 for the source itself. */
	step: number;
}

/** One press that answers a finding: an operation, and the values it is sent beside who presses. */
export interface Answer {
	label: string;
	operation: string;
	params: ParamValues;
}

/** A finding of a step that was replaced since. */
export interface Superseded {
	stage: string;
	said: string;
	steps: string[];
	/** The step that replaced it. */
	by: string;
}

/** A finding a person accepted, or several: each once, by name, the last to accept it first. */
export interface Accepted {
	/** The name it was accepted by. */
	finding: string;
	/** As it is read. */
	shown: string;
	/** Those whose acceptance stands first; `void` says why one holds no longer, and it does not count. */
	people: { name: string; text: string; at: string; void?: string }[];
}
/** What was accepted, a finding an entry with everyone who accepted it, the last first. One is known by its key where that came, and else by its words; what one person said of it twice is said once. */
export function acceptances(held: NonNullable<NonNullable<ProjectObject['derives']>['accepted']>): Accepted[] {
	const out: (Accepted & { key: string })[] = [];
	for (const { finding, shown = finding, by: name, text, at, key = '', void: gone } of held.toReversed()) {
		const known = out.find((each) => each.finding === finding || (!!key && each.key === key));
		const said = { name, text, at, ...(gone ? { void: gone } : {}) };
		if (!known) out.push({ finding, shown, key, people: [said] });
		else {
			const one = known.people.findIndex((person) => person.name === name);
			if (one < 0) known.people.push(said);
			else if (known.people[one].void && !gone) known.people[one] = said;
		}
	}
	return out.map(({ finding, shown, people }) => ({ finding, shown, people: people.toSorted((a, b) => Number(!!a.void) - Number(!!b.void)) }));
}

/** A value a person stated in an earlier step, which an operation keeps for what it reads of the same object. */
export interface KeptValue {
	operation: string;
	param: string;
	/** As the param holds it, in SI. */
	value: string;
	step: string;
	/** The title of that step's operation. */
	from: string;
	object: string;
	shown: string;
}

export interface Stages {
	stages: Stage[];
	keptValues: KeptValue[];
	/** The alarm and the abort of each specification that would be issued, and who chose them. */
	tolerance: { specification: string; band: string; about: string; by: string }[];
	/** The files behind the sources that are not as they were imported, each by its full path. */
	changedFiles: { source: string; file: string; todo: string }[];
	/** The specification an issue now would make. */
	toIssue: { specification: string; name: string; revision: string; level: string; duration: string; against: string }[];
	became: Became[];
	findings: Finding[];
	/** Empty for an event no derivation is started for. */
	steps: Step[];
	/** The sources each operation's form opens with, as the service names them; an operation it says nothing of is not listed. */
	opensWith: Record<string, string[]>;
	/** The steps Bring Up to Date runs again, in order, and why one cannot be run without a person; none where nothing is stale. */
	toRun: { step: string; operation: string; why: string }[];
	/** What a step read that is called something else now, made again or replaced since. */
	readsNow: { step: string; on: string; now: string }[];
	/** The steps that are no longer in it: which it was, what became of it, and by whom. */
	left: { was: string; became: string; what: string; by: string; at: string }[];
	/** What Undo would take back, as the service names it: a step, or bringing the derivation up to date as the one act it was. Empty where it says nothing of it. */
	undoes: string;
	/** What was accepted, as it is read in the units on show, in the order of the derivation's own list. */
	accepted: string[];
	/** What the form that issues opens with, by the param, and why. */
	asks: Record<string, { opens: string; said: string }>;
	/** The objects of the project that state no unit. */
	unitless: string[];
	/** Channels of the sources that may be the project's own under another name. */
	alike: { source: string; its: string; known: string; as: string }[];
}

/** What Run All Stages ran, or would run, and where it stopped. */
export interface Flow {
	/** Nothing was run: this is what would be. */
	preview: boolean;
	/** All of it in one sentence. */
	sentence: string;
	ran: { stage: string; done: string; made: string; because: string }[];
	/** The stage it stopped at. */
	stopped: string;
	why: string;
	/** What a person has to supply for it to go on. */
	supplies: string;
	/** The name of the finding that stopped it; '' for a choice no rule makes. */
	finding: string;
	/** Every finding it stopped at. */
	found: Finding[];
	/** Sources of the event it did not read, and why; '' for none. */
	unread: string;
}

/** The rows of a table that has all these columns, each by heading; none when no view does. */
export function rowsWith(views: View[], ...columns: string[]): Record<string, string>[] {
	for (const view of views) {
		if (view.view !== 'table' || !columns.every((c) => view.columns.includes(c))) continue;
		return view.rows.map((row) => Object.fromEntries(view.columns.map((c, i) => [c, row[i]])));
	}
	return [];
}

/** What clears a finding of several steps: each of them done again. */
const AGAIN = /\b(D|d)o steps ((?:\d+, )*\d+ and \d+) again/;

/** The steps a finding is of: the one it lists first, every other it lists, and those its action names. */
function stepsOf(step: string, action: string, listed = ''): string[] {
	const named = AGAIN.exec(action);
	return [...new Set([step, ...listed.split(', '), ...(named?.[2].match(/\d+/g) ?? [])].filter(Boolean))];
}

/**
 * What the findings of one kind have alike: the stage, how much they matter, what settles them and
 * their words, each name and number in them aside.
 */
export function kindOf(finding: Finding): string {
	const words = (finding.record ? finding.finding.replaceAll(finding.record, '#') : finding.finding).replace(/\S*\d\S*/g, '#').replace(/#(?:(?:,| and| to)? #)+/g, '#');
	return JSON.stringify([finding.stage, finding.matters, finding.accepts, finding.actions, words]);
}

/** What a finding is, before where it is and how large: what the service counts a kind by. */
export const whatOf = (finding: Finding): string => finding.said.split(' (')[0];

/** The findings in their order, those of one kind together where the first of them stands: as the service says it, and by their words where it says nothing. */
export function byKind(findings: Finding[]): Finding[][] {
	const said = (each: Finding) => JSON.stringify([each.stage, each.matters, whatOf(each)]);
	const counted = new Set(findings.filter((each) => each.ofKind).map(said));
	const kinds = new Map<string, Finding[]>();
	for (const each of findings) {
		const kind = counted.has(said(each)) ? said(each) : kindOf(each);
		kinds.set(kind, [...(kinds.get(kind) ?? []), each]);
	}
	return [...kinds.values()];
}

/** What clears a finding, its steps left to the list beside it where there are several, and nothing of accepting it where that is not offered. */
export function clears(finding: Finding, accepted = true): string {
	const said = accepted ? finding.action : finding.action.replace(/, or accept (?:it as it is|them as they are)(?=\.?$)/, '');
	return finding.steps.length > 1 ? said.replace(AGAIN, '$1o each of these steps again') : said;
}

/** Whether a finding only says what a step did, which doing the step again would say once more. */
export const asksNothing = (finding: Finding): boolean => /^nothing to do\b/i.test(finding.action);

/** What a stale step rests on that a later step has made again, as its finding says it. */
export interface Stale {
	/** The number of the stale step. */
	step: string;
	/** Each thing it read, the step that replaced it ('' where the finding names none), and what that is called now. */
	rests: { on: string; by: string; now: string }[];
}

/** The stale step a finding is of (`core.derivation`, `step_stale`); null for any other finding. */
export function staleOf(finding: Pick<Finding, 'finding'>): Stale | null {
	const step = /^Step (\d+) is stale: it rests on /.exec(finding.finding);
	if (!step) return null;
	const rests = [...finding.finding.slice(step[0].length).matchAll(/(?:^| and on )((?:(?! \([0-9a-f]{8}\)).)+) \([0-9a-f]{8}\), which (?:step (\d+) replaced|was replaced) with (.+?) \([0-9a-f]{8}\)/g)];
	return { step: step[1], rests: rests.map(([, on, by, now]) => ({ on, by: by ?? '', now })) };
}

/** The step a finding says is out of date for a time that changed (`core.derivation`, `check_time`), a check a person can still accept as it was; '' for any other finding. */
export const outOfDate = (finding: Pick<Finding, 'finding'>): string => /^Step (\d+) is out of date: /.exec(finding.finding)?.[1] ?? '';

/** A finding of every step that rests on what has changed, which one press clears. */
export const bringsUp = (finding: Pick<Finding, 'action'>): boolean => /^bring everything up to date/i.test(finding.action);

/** A specification a step made, and those made after it: from it, or in place of it when its step was done again. */
export interface Product {
	name: string;
	step: string;
	after: { name: string; step: string }[];
}

/** The names of a list the service joins with commas. A name can hold a comma itself: of the names `known`, the longest that fits is taken. */
export function names(list: string, known: ReadonlySet<string> = new Set()): string[] {
	const parts = list.split(', ').filter(Boolean);
	const out: string[] = [];
	for (let k = 0; k < parts.length; ) {
		let to = parts.length;
		while (to > k + 1 && !known.has(parts.slice(k, to).join(', '))) to--;
		out.push(parts.slice(k, to).join(', '));
		k = to;
	}
	return out;
}

/**
 * The specifications the steps made, in order, each with what the derivation went on to, by the
 * rule the service issues by (`core.derivation.products`): the one with nothing after it is what is
 * issued when none is named. `stale` are the numbers of the stale steps.
 */
export function products(steps: Step[], isSpecification: (name: string) => boolean, stale: { has(step: string): boolean } = new Set<string>()): Product[] {
	const makerOf = (name: string, before: number) => steps.findLastIndex((s, k) => k < before && s.makes.includes(name));
	/** The step that made what step `k` read: one before it, or a later one that was taken out and done again the same. A stale step read something else. */
	const makerFor = (name: string, k: number) => {
		const before = makerOf(name, k);
		return before >= 0 || stale.has(steps[k].number) ? before : steps.findIndex((s, j) => j > k && s.makes.includes(name) && !s.reads.includes(name));
	};
	/** Everything a step's product was made from, back to the sources. */
	const behind = (k: number, met = new Set<string>()): Set<string> => {
		for (const read of steps[k].reads) {
			const maker = makerFor(read, k);
			if (maker < 0 || met.has(read)) continue;
			met.add(read);
			behind(maker, met);
		}
		return met;
	};
	/** What a thing is, whichever time it was made: the operations it came through from its sources. */
	const line = (name: string, before: number): string => {
		const k = makerOf(name, before);
		return k < 0 ? name : JSON.stringify([steps[k].operation, steps[k].makes.indexOf(name), steps[k].reads.map((read) => line(read, k))]);
	};
	const made = steps.flatMap((s, k) => s.makes.filter((name) => isSpecification(name) && makerOf(name, steps.length) === k).map((name) => ({ name, k, step: s.number })));
	return made.map(({ name, k, step }) => ({
		name,
		step,
		after: made.filter((other) => other.name !== name && (behind(other.k).has(name) || (other.k > k && line(other.name, steps.length) === line(name, steps.length)))).map((other) => ({ name: other.name, step: other.step }))
	}));
}

/** The records a refusal says were given one name (`core.screening`): the object, the records by number and the name. */
export function sameNamed(refusal: string): { object: string; records: string[]; dof: string } | null {
	const found = /(?:^|: )([^:]+): records (\d+(?:, \d+)+) are all named (.+?)(?:;|\. )/.exec(refusal);
	return found && { object: found[1], records: found[2].split(', '), dof: found[3] };
}

const REPLAYED: [RegExp, string][] = [
	[/^recorded by hand/i, '◇'],
	[/^(identical|same within)/i, '✓'],
	[/^(differs|failed)/i, '✗']
];

/** A replay's steps, each result with a mark before its words: a tick for the same, a cross for not, a diamond for a step recorded by hand, which is neither, and a dash for what was not compared. The mark stays on the line of its word. */
export function replayMarked(views: View[]): View[] {
	return views.map((view) => {
		if (view.view !== 'table' || !['Step', 'Result', 'Why'].every((c) => view.columns.includes(c))) return view;
		const at = view.columns.indexOf('Result');
		return { ...view, rows: view.rows.map((row) => row.map((cell, i) => (i === at ? `${REPLAYED.find(([words]) => words.test(cell))?.[1] ?? '–'}\u00a0${cell}` : cell))) };
	});
}

/** Each finding with its identity: the service's `Id`, or where it was found and its words where it gives none, and which one of them it is where that repeats. */
function identified(findings: (Omit<Finding, 'id'> & { given: string | undefined })[]): Finding[] {
	const met = new Map<string, number>();
	return findings.map(({ given, ...each }) => {
		const at = given || JSON.stringify([each.stage, each.step, each.record, each.number, each.finding]);
		const n = (met.get(at) ?? 0) + 1;
		met.set(at, n);
		return { id: given && n === 1 ? given : `${at} ${n}`, ...each };
	});
}

export function readStages(views: View[], known: ReadonlySet<string> = new Set()): Stages {
	const chosen = rowsWith(views, 'Step', 'Parameter', 'Chosen by');
	const facts = rowsWith(views, 'Step', 'Fact', 'Shown');
	return {
		stages: rowsWith(views, 'Stage', 'State', 'Operations').map((r) => ({
			name: r.Stage,
			state: r.State,
			summary: r.Summary,
			operations: r.Operations.split(', ').filter(Boolean),
			waiting: Number(r.Waiting) || 0,
			opensOn: r['Opens on'] ?? ''
		})),
		keptValues: rowsWith(views, 'Operation', 'Param', 'Value', 'Step', 'From', 'Object').map((r) => ({ operation: r.Operation, param: r.Param, value: r.Value, step: r.Step, from: r.From, object: r.Object, shown: r.Shown ?? r.Value })),
		tolerance: rowsWith(views, 'Specification', 'Band', 'About the level', 'Chosen by').map((r) => ({ specification: r.Specification, band: r.Band, about: r['About the level'], by: r['Chosen by'] })),
		changedFiles: rowsWith(views, 'Source', 'File', 'What to do').map((r) => ({ source: r.Source, file: r.File, todo: r['What to do'] })),
		toIssue: rowsWith(views, 'Specification', 'Name', 'Revision', 'Duration').map((r) => ({ specification: r.Specification, name: r.Name, revision: r.Revision, level: r['Overall level'] ?? '', duration: r.Duration, against: r.Against ?? '' })),
		became: rowsWith(views, 'Object', 'Of', 'Class', 'Step').map((r) => ({ object: r.Object, of: r.Of, class: r.Class as SourceClass, step: Number(r.Step) || 0 })),
		// what waits for a person is what blocks the issue
		findings: identified(rowsWith(views, 'Stage', 'Finding', 'Default action').map((r) => ({ stage: r.Stage, finding: r.Finding, said: r.Shown || r.Finding, matters: 'Blocks issue', effect: '', action: r['Default action'], accepts: r['Can be accepted'] === 'Yes', whyNot: r['Why it cannot be accepted'] ?? '', offers: [], opens: [], field: null, ofKind: '', step: '', steps: stepsOf('', r['Default action']), record: '', number: '', actions: [], given: r.Id }))),
		steps: rowsWith(views, 'Step', 'Stage', 'Done').map((r) => ({
			number: r.Step,
			stage: r.Stage,
			done: r.Done,
			operation: r.Operation,
			read: r.Read,
			made: r.Made,
			reads: names(r.Read ?? '', known),
			makes: names(r.Made ?? '', known),
			note: r.Note,
			chosen: chosen.filter((c) => c.Step === r.Step).map((c) => ({ param: c.Parameter, key: c.Param ?? '', value: c.Value, shown: c.Shown ?? '', by: c['Chosen by'] as Chooser, name: c.Name })),
			facts: facts.filter((f) => f.Step === r.Step).map((f) => ({ fact: f.Fact, said: f.Shown })),
			byHand: r['Recorded by hand'] === 'Yes',
			again: r.Again ?? r.Operation,
			notAgain: r['Not again'] ?? ''
		})),
		opensWith: Object.fromEntries(rowsWith(views, 'Operation', 'Sources').map((r) => [r.Operation, r.Sources.split('\n').filter(Boolean)])),
		toRun: rowsWith(views, 'Step', 'Operation', 'Not by itself').map((r) => ({ step: r.Step, operation: r.Operation, why: r['Not by itself'] })),
		readsNow: rowsWith(views, 'Step', 'It read', 'Now').map((r) => ({ step: r.Step, on: r['It read'], now: r.Now })),
		accepted: rowsWith(views, 'Acceptance', 'As it is read').map((r) => r['As it is read']),
		left: rowsWith(views, 'Was step', 'What became of it').map((r) => ({ was: r['Was step'], became: r['What became of it'], what: r.What ?? '', by: r.By ?? '', at: r.At ?? '' })),
		undoes: rowsWith(views, 'Undo takes back', 'Steps')[0]?.['Undo takes back'] ?? '',
		asks: Object.fromEntries(rowsWith(views, 'Param', 'Opens with', 'Said').map((r) => [r.Param, { opens: r['Opens with'], said: r.Said }])),
		unitless: rowsWith(views.filter((view) => view.view === 'table' && view.columns.length === 1), 'Object').map((r) => r.Object),
		alike: rowsWith(views, 'Source', 'Its name', "The project's name").map((r) => ({ source: r.Source, its: r['Its name'], known: r["The project's name"], as: r['As in'] ?? '' }))
	};
}

/** The answers a finding offers, from the JSON of its cell; none where it is blank or cannot be read. */
function answers(cell: string | undefined): Answer[] {
	try {
		const read: unknown = JSON.parse(cell || '[]');
		return Array.isArray(read) ? read.filter((each): each is Answer => typeof each?.label === 'string' && typeof each?.operation === 'string').map((each) => ({ ...each, params: each.params ?? {} })) : [];
	} catch {
		return [];
	}
}

/** The field a finding names, from the JSON of its cell; null where it is blank or cannot be read. */
function fieldNamed(cell: string | undefined): Finding['field'] {
	try {
		const read = JSON.parse(cell || 'null');
		return typeof read?.step === 'number' && typeof read.operation === 'string' && typeof read.param === 'string' ? read : null;
	} catch {
		return null;
	}
}

/** A line the sheet lists under Assumptions and Known Differences. */
export interface SheetLine {
	says: string;
	known: boolean;
	/** Who added it: '' for one a finding says. */
	addedBy: string;
	at: string;
	/** How many records a finding's line is of; '' where it is of none. */
	records: string;
	/** What it is taken back by; '' for one that cannot be taken off this list. */
	number: string;
}
/** What the sheet will list, from `project.sheet_assumptions`; a column with nothing in it is not sent. */
export const readSheetLines = (views: View[]): SheetLine[] =>
	rowsWith(views, 'What It Says', 'Kind', 'Said by').map((r) => ({ says: r['What It Says'], known: r.Kind === 'Known difference', addedBy: r.At ? r['Said by'] : '', at: r.At ?? '', records: r.Records ?? '', number: r.Number ?? '' }));

/** The findings of a step that a later one replaced: history, open no more. */
export const readSuperseded = (views: View[]): Superseded[] =>
	rowsWith(views, 'Stage', 'Finding', 'Superseded by step').map((r) => ({ stage: r.Stage, said: r.Shown || r.Finding, steps: (r.Steps ?? '').split(', ').filter(Boolean), by: r['Superseded by step'] }));

/** Everything open in a derivation, the notes with what blocks an issue. */
export function readFindings(views: View[]): Finding[] {
	return identified(rowsWith(views, 'Stage', 'Matters', 'Finding', 'What clears it').map((r) => ({
		stage: r.Stage,
		finding: r.Finding,
		said: r.Shown || r.Finding,
		matters: r.Matters,
		effect: r.Effect,
		action: r['What clears it'],
		accepts: r['Can be accepted'] === 'Yes',
		whyNot: r['Why it cannot be accepted'] ?? '',
		offers: answers(r.Offers),
		opens: answers(r.Opens),
		field: fieldNamed(r.Field),
		step: r.Step ?? '',
		steps: stepsOf(r.Step ?? '', r['What clears it'], r.Steps),
		record: r.Record ?? '',
		number: r.Number ?? '',
		actions: (r['Allowed actions'] ?? '').split(', ').filter(Boolean),
		ofKind: r['Of this kind'] ?? '',
		given: r.Id
	})));
}

export function readPlan(views: View[]): Planned[] {
	const issued = rowsWith(views, 'Specification', 'Event', 'Revision', 'Now');
	return rowsWith(views, 'Event', 'Specified as', 'Status', 'Needs').map((r) => ({
		event: r.Event,
		status: r.Status,
		needs: r.Needs,
		issued: issued.filter((each) => each.Event === r.Event).map((each) => ({ specification: each.Specification, revision: each.Revision, now: each.Now, object: each.Object || each.Specification }))
	}));
}

/** Why the two revisions a comparison is of have no difference by band beneath them, in words; null where they have, or for what is no comparison. */
export function comparisonLacks(views: View[]): string | null {
	const change = views.find((v) => v?.view === 'reading' && v.rows?.some((r) => r?.label === 'What changed'));
	if (!change || views.some((v) => v?.view === 'table' && v.title === 'Difference by band')) return null;
	const drawn = views.find((v) => v?.view === 'spectrum' && v.title === change.title);
	if (drawn?.view !== 'spectrum') return 'The two are not drawn together, and no difference by band is given: they are of different kinds or share no channel.';
	return `No difference by band is given: ${drawn.x.unit === 's' ? 'a waveform is over time, and has no bands' : 'a sine specification has one level at each frequency, and no bands'}.`;
}

export function readFlow(views: View[], preview: boolean): Flow {
	const rows = views.flatMap((view) => (view.view === 'reading' ? view.rows : []));
	const said = (label: string) => String(rows.find((r) => r.label === label)?.value ?? '');
	return {
		preview,
		sentence: said('Result'),
		ran: rowsWith(views, 'Stage', 'Done', 'Made', 'Because').map((r) => ({ stage: r.Stage, done: r.Done, made: r.Made, because: r.Because })),
		stopped: said('Stopped at'),
		why: said('Why'),
		supplies: said('A person supplies'),
		finding: said('Finding'),
		found: identified(rowsWith(views, 'Stage', 'Finding', 'What clears it', 'Can be accepted').map((r) => ({ stage: r.Stage, finding: r.Finding, said: r.Shown || r.Finding, matters: 'Blocks issue', effect: '', action: r['What clears it'], accepts: r['Can be accepted'] === 'Yes', whyNot: r['Why it cannot be accepted'] ?? '', offers: [], opens: [], field: null, ofKind: '', step: '', steps: stepsOf('', r['What clears it']), record: '', number: '', actions: [], given: r.Id }))),
		unread: said('Not read')
	};
}

/** A value of a step as its param holds it, from the text the service lists; undefined for one it no longer takes. */
export function recorded(p: ParamDescriptor, text: string): ParamValue | undefined {
	// an object that is gone is still what the step read: the form says it is not there
	if (p.type === 'string' || p.options_from) return text;
	if (p.type === 'enum') return p.options?.find((o) => String(o.value) === text)?.value;
	try {
		const value: unknown = JSON.parse(text);
		return typeof value === (p.type === 'boolean' ? 'boolean' : 'number') ? (value as ParamValue) : undefined;
	} catch {
		return undefined;
	}
}

/** The headings a long list is read under, each with the ids it takes. */
const GROUPS: [string, RegExp][] = [
	['Change the derivation', /^project\.(bring_up_to_date|remove_derivation_step|undo_last_step)$/],
	['Accept and issue', /^project\.(accept_derivation_finding|withdraw_acceptance|sheet_assumptions|add_assumption|take_back_assumption|confirm_brought_in|answer_changed_source|issue_derivation|plan_specifications|open_findings)$/],
	['Send to a test', /^project\.(issue_to_\w+|write_reference_folder)$/],
	['Tailor to a model of the structure', /^project\.(tailor_\w+|\w+_article_model|set_model_ledger|new_tailoring_policy)$/],
	['Test series', /^project\.(\w*series\w*|pretest_exposure)$/],
	['Check', /^project\.(check_feasibility|compare_revisions|replay_derivation|\w+_prediction|preview_lab_test|choose_gauges_and_controls|synthesize_shock_pulse|replication_reference)$/],
	['Swept sine', /^project\.((limit|shape|margin|notch|sweep)_sines?|track_sweep|suggest_test_track)$/],
	['Time on test', /^project\.(set_test_duration|set_number_of_shocks|damage_test|compress_test|fatigue)$/],
	['Margin', /^project\.(add_margin|add_expansion_allowance|scale_specification|damage_test_margin)$/],
	['Tolerance', /^project\.set_tolerance$/]
];
/** What derives a component's specification from records of the system it is on: under its own heading however short the list. */
const OF_COMPONENT = /^project\.(declare_component|state_stood|declare_region|\w+_component_map|compare_component_\w+|derive_for_component|map_to_component|map_tones|take_axis|correct_mass_loading|response_limits|derive_single_axis)$/;

/** The operations of a stage as its list shows them: the one it opens on first, then the rest, under headings where there are many. */
export function grouped(operations: OperationDescriptor[], opensOn: string): { heading: string; operations: OperationDescriptor[] }[] {
	const usual = operations.filter((op) => op.id === opensOn);
	const rest = operations.filter((op) => op.id !== opensOn);
	const under = (op: OperationDescriptor) => (OF_COMPONENT.test(op.id) ? 'A component of the system' : (rest.length > 8 && GROUPS.find(([, ids]) => ids.test(op.id))?.[0]) || 'Also here');
	const headings = ['A component of the system', 'Swept sine', 'Time on test', 'Margin', 'Tolerance', 'Check', 'Accept and issue', 'Change the derivation', 'Send to a test', 'Tailor to a model of the structure', 'Test series', 'Also here'];
	return [{ heading: 'Usual here', operations: usual }, ...headings.map((heading) => ({ heading, operations: rest.filter((op) => under(op) === heading) }))].filter((group) => group.operations.length);
}
