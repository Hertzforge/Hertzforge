/**
 * The Specify workspace: which environment, event and derivation it is on, where the derivation
 * stands, and the form of the operation chosen at the current stage. The service says what the
 * stages are, what each offers and what waits; nothing of a derivation is worked out here.
 */
import { holdsNothing, objectKinds, optionsFor, defaultValues, readIn, rescaled, rescaledQuantities, validate, validateAll, waitsFor, withUnit, withUnitsSent, type ParamValue, type ParamValues } from '$lib/forms/params';
import { asSentence, plainLabel, putRight, refusedAsked, refusedFields } from '$lib/forms/told';
import { RequestError } from '$lib/protocol/client.svelte';
import type { LifeEvent, OperationDescriptor, OpResult, ParamDescriptor, ProjectChildren, ProjectObject, ReadingRow, ReadingView, Series, Shown, View } from '$lib/protocol/types';
import type { SourceMark } from '$lib/viz/apartLook';
import { SETUP_MODULES, type SetupModule } from '$lib/acquire/setupFiles/setupFile';
import { askMatrix } from '$lib/viz/askMatrix';
import type { SpecMatrix } from '$lib/viz/specMatrix';
import type { AppState } from './state.svelte';
import { ADD_STEP, BY_HAND, BY_HAND_OR_RUN, HAND_NOTES, handParams, handProblems, handSent } from './stepByHand';
import { asksCount, belongs, blankWords, clearable, COUNT_WORDS, clockSaid, damageAsked, headed, motionsTogether, needed, numbersSaid, localLabel, ofKind, partWords, pickedFrom, placeSaid, recordsOf, shownValue, timeSaid, type Place } from './specifyForm';
import { revisionsOf } from '$lib/project/issued';
import { acceptances, bringsUp, broughtTogether, byKind, names, outOfDate, products, readFindings, readFlow, readPlan, readStages, recorded, replayMarked, sameNamed, staleOf, type Chosen, type Finding, type Opening, type Flow, type Planned, type Product, type Stage, type Stages, type Stale, type Step, readSuperseded, type Accepted, type Answer, type BroughtIn, type Superseded, readSheetLines, rowsWith, type SheetLine } from './specifyStages';

const NEW_ENVIRONMENT = 'project.new_environment';
const ADD_EVENT = 'project.add_environment_event';
const ADD_SOURCE = 'project.add_environment_source';
const ALL_ADDED = 'Every object this takes is a source of the event already. Import or make another to add it.';
/** The kinds of object each kind of event can be derived from. */
const SERVES: Record<string, string[]> = {
	random: ['time_history', 'psd', 'specification'],
	random_and_tones: ['time_history', 'psd', 'specification', 'sine_level', 'sine_level_set'],
	sine: ['time_history', 'sine_level', 'sine_level_set', 'sine_sweep_specification'],
	shock: ['time_history', 'srs', 'shock_specification', 'transient_specification'],
	replication: ['time_history', 'transient_specification']
};
const START = 'project.start_derivation';
/** Writes a tone at each of the channels it is given. */
const LIFT_TONES = 'project.lift_tones';
const ACCEPT = 'project.accept_derivation_finding';
const ISSUE = 'project.issue_derivation';
const WRITE_FOLDER = 'project.write_reference_folder';
/** How the finding on values an agent chose begins: they are approved on issuing. */
const APPROVAL = 'An agent chose';
/** Who chose a value of a step done again, under its field. */
const CHOSE: Partial<Record<Chosen['by'], (name: string) => string>> = {
	PERSON: () => 'A person chose this.',
	AGENT: (name) => `Agent ${name} chose this.`,
	APPROVED: (name) => `An agent chose this and ${name} approved it.`
};
/** Its form opens on the times of a shock that is marked. */
const MARK_SHOCK = 'project.set_shock';
/** The choices each person who signs makes anew: no form is filled with what the last one chose. */
const EACH_TIME: Record<string, string[]> = { 'project.new_tailoring_policy': ['two_people'] };
/** A value a person stated in an earlier step, which a step runs with unless it is stated again. */
interface Kept {
	value: ParamValue;
	step: string;
	/** The title of that step's operation. */
	from: string;
	/** What each source holds, where they hold different ones: the field is then blank until a person types one. */
	differ?: string;
}
/** Two fields that state one thing: one stated leaves the other, where that was only kept. */
const SAME_THING: Record<string, string> = { threshold: 'rise_db', rise_db: 'threshold' };
/** Fields whose lines are each of one object: what several objects keep is put together. */
const BY_LINE = new Set(['reject', 'restore', 'weights', 'adders']);
const SET_TOLERANCE = 'project.set_tolerance';
/** What changes a specification itself, and makes no other: of one that is issued, a copy (`_on_its_own` in `ops_sheets.py`). */
const EDITED_IN_PLACE = new Set(['project.edit_specification', SET_TOLERANCE]);
/** The bands of a specification, by the field that states each. */
const BANDS: Record<string, string> = { alarm_db: 'Alarm', abort_db: 'Abort' };
const SCREEN_DATA = 'project.screen_data';
const SCREEN_FINDINGS = 'project.screen_findings';
/** The action that is done by screening again with two other channels, and not by Apply Action. */
const ANOTHER_PAIR = 'name_another_pair';
/** The refusal of a margin beside a floor that no document orders. */
const ORDER_ASKED = /state the order of margin and floor/i;
/** The title of the reading an answer ends with that says each value back with its unit. */
const UNDERSTOOD = 'Values as understood';
const NOTHING: Stages = { stages: [], accepted: [], keptValues: [], tolerance: [], changedFiles: [], toIssue: [], became: [], findings: [], steps: [], opensWith: {}, toRun: [], readsNow: [], left: [], undoes: '', asks: {}, unitless: [], alike: [] };
const APPLY_ACTION = 'project.apply_finding_action';
/** The action of a finding that changes nothing: the record is used as it was measured. */
const LEAVE = 'keep';
/** The fields that name a record or a channel of what the form reads. */
const PICKED_FROM_RECORDS = new Set(['record', 'records', 'source_records', 'dof', 'dofs', 'channel', 'shared']);
const RENAME = 'project.rename_dof';
const REPLAY = 'project.replay_derivation';
const SAME = 'project.same_channels';
const CHECK = 'project.check_feasibility';
/** The steps of a tailoring, which work on what the open derivation made and refuse any other (`ops_specify_tailor`). */
const TAILORS = new Set(['project.attach_article_model', 'project.tailor_notches', 'project.tailor_feasibility', 'project.tailor_response', 'project.tailor_controls', 'project.tailor_reference', 'project.tailor_levels']);
/** What a derivation issues. */
const ISSUED_KINDS = new Set(['specification', 'shock_specification', 'transient_specification', 'sine_sweep_specification']);
const RUN_ALL = 'project.run_all_stages';
const BRING_UP = 'project.bring_up_to_date';
const UNDO = 'project.undo_last_step';
const REMOVE_STEP = 'project.remove_derivation_step';
const WITHDRAW = 'project.withdraw_acceptance';
const SHEET_LINES = 'project.sheet_assumptions';
const ADD_LINE = 'project.add_assumption';
const TAKE_BACK_LINE = 'project.take_back_assumption';
const REMOVE_SOURCE = 'project.remove_environment_source';
const CHANGED_SOURCE = 'project.answer_changed_source';
const SET_ORIGIN = 'project.set_source_origin';
const COMPARE = 'project.compare_revisions';
const STOOD = 'project.state_stood';
const MAKE_MAP = 'project.make_component_map';
const DERIVE_COMPONENT = 'project.derive_for_component';
const SINGLE_AXIS = 'project.derive_single_axis';
/** What is said of a component at Sources, one after another: the form stays, for the next record or the next map. */
const OF_COMPONENT = new Set(['project.declare_component', STOOD, 'project.declare_region', MAKE_MAP, 'project.check_component_map']);
/** The forms whose `records` are matrices of the field, and not time histories. */
const HOLD_AGAINST_FIELD = new Set([MAKE_MAP, 'project.check_component_map']);
/** The number of the step a finding is put right in: where what it read is missing, the one that made that. */
const stepNumber = (finding: Finding): string => (finding.field ? String(finding.field.step) : /^Do step (\d+) again\b/.exec(finding.action)?.[1] || finding.step || finding.steps[0]);
/** Two names of one person, as the service compares them: capitals and spaces aside. */
const samePerson = (one: string, other: string): boolean => one.trim().replace(/\s+/g, ' ').toLowerCase() === other.trim().replace(/\s+/g, ' ').toLowerCase();
/** The kinds whose records can be the pairs of a matrix of autospectra and cross spectra. */
const MATRICES = new Set(['psd', 'specification']);
/** The kinds of curves over frequency, and how many are told apart on flat axes. */
const CURVES = new Set(['psd', 'specification', 'spectrum', 'srs', 'shock_specification']);
const FLAT_CURVES = 24;
/** What a person signs is what its result shows, so that result is drawn uncut. */
const SIGN_SERIES = 'project.sign_test_series';
/** The operations a person signs, and whether what they sign keeps the station's name beside theirs. */
const SIGNS: Record<string, string> = { [SIGN_SERIES]: ' The signature is taken as {signer}\'s, in words of their own, and the record keeps both names.', 'project.new_tailoring_policy': ' The policy is signed as {signer}, and keeps both names.', [ISSUE]: ' It is issued as {signer}, and the revision keeps both names.' };

/** What each kind of event is derived into, said under the kind as it is picked. Several channels are
 * not a kind of their own: the kind says what is specified, and its sources how many channels. */
export const KIND_NOTES: Record<LifeEvent['kind'] | 'sine', string> = {
	sine: 'A swept sine: amplitude over frequency, with its sweep rate, for one channel or several.',
	random: 'A PSD, the power spectral density. For several shakers it is this kind too: records of several channels give one matrix of PSDs and cross spectra.',
	random_and_tones: 'Tones beside a PSD, the power spectral density of the floor. For several shakers it is this kind too: records of several channels give one matrix of PSDs and cross spectra.',
	shock: 'A shock response spectrum from the shocks marked on its records, of one channel or several.',
	replication: 'A time history to replicate as it was measured, of one channel or several.'
};

/** Words under a field: why a value was suggested, or what a choice means. */
export type FieldNotes = Record<string, { lead?: string; text: string }>;

/** The control module an operation hands an issued specification to; undefined for any other. */
const moduleFor = (id: string): SetupModule | undefined => {
	const module = /^project\.issue_to_(\w+)$/.exec(id)?.[1];
	return SETUP_MODULES.find((each) => each === module);
};

/** A form left with values typed in it. */
interface Draft {
	op: string;
	values: ParamValues;
	picked: string[];
	again: Step | null;
	inUse: boolean;
	held: ReadonlySet<string>;
	newer: ReadonlyMap<string, string>;
	put: ParamValues;
	edited: ReadonlySet<string>;
}

/** A value the service suggests for a field, held beside it until a person takes it. */
export interface Offer {
	name: string;
	label: string;
	/** Null where only the reason came: what to give first. */
	value: number | string | null;
	/** The value, and what the form holds now, in words. */
	shown: string;
	now: string;
	reason: string;
	/** Where each point suggested is on the article, in words. */
	places?: string[];
}

/** A person's: what an import by an agent says a person did holds nothing until they confirm it. */
const CONFIRM_IMPORT = 'project.confirm_brought_in';
const ADD_TEST = 'project.add_series_test';

const message = (err: unknown): string => (err instanceof Error ? err.message : String(err));
/** A fault inside the program in words for a person, whose own words are for the log of the service; any other error as it says itself. */
const faultSaid = (err: unknown, words: string): string => (err instanceof RequestError && err.code === 'internal' ? words : message(err));
const sentence = (text: string): string => `${text}${/[.!?]$/.test(text) ? '' : '.'}`;

/**
 * The params a form sends: what the person changed, what the workspace filled in from where it
 * is (`filled`), and what has no default. A default left as the form showed it is left out, so the
 * record says it was a default and not a person's choice (`descriptors.Resolved`).
 */
export function sentParams(params: ParamDescriptor[], opened: ParamValues, values: ParamValues, filled: ReadonlySet<string>): ParamValues {
	return Object.fromEntries(
		params
			// a form that could not show the default (an option that is gone) opened on another value
			.filter((p) => p.default === undefined || filled.has(p.name) || values[p.name] !== opened[p.name] || opened[p.name] !== p.default)
			.filter((p) => !holdsNothing(values[p.name]))
			.map((p) => [p.name, values[p.name]])
	);
}

/** An answer without the table of the whole record it ends in, which stands in its own panel under it. */
const withoutRecord = (views: View[]): View[] => {
	const rest = views.filter((v) => !(v.view === 'table' && ['Step', 'Stage', 'Operation', 'Chosen', 'Note'].every((c) => v.columns.includes(c))));
	return rest.length ? rest : views;
};

/** The derivation a step is recorded in: the workspace's, so never asked. */
const asksWhere = (p: ParamDescriptor): boolean => p.name === 'derivation' && p.default === '';

export class SpecifyState {
	private environmentName = $state<string | null>(null);
	private eventName = $state<string | null>(null);
	private recordName = $state<string | null>(null);
	/** The stage on show, from 0. */
	stage = $state(0);
	private read = $state.raw<Stages>(NOTHING);
	/** The findings of steps that were replaced since, for the record's history. */
	superseded = $state.raw<Superseded[]>([]);
	/** What the environment will issue and has, an event at a time. */
	planned = $state.raw<Planned[]>([]);
	stagesError = $state<string | null>(null);
	private stagesSeq = 0;
	/** The project the findings were read from. */
	private readOf = $state.raw<unknown>(null);
	/** The environment and event the form was opened at. */
	private at = '';
	/** The event the form on show was opened at. */
	private formAt = '';
	private get here(): string {
		return JSON.stringify([this.environment?.name, this.event?.name]);
	}
	/** Which of the projects opened that was in (`project.replaced`). */
	private inProject = 0;

	opId = $state<string | null>(null);
	values = $state<ParamValues>({});
	/** What the form opened on. */
	private opened: ParamValues = {};
	/** What the app put in a field by itself, where that is no default of the operation's. */
	private put = $state.raw<ParamValues>({});
	/** The fields a person worked in, whatever they hold now: a value changed and changed back is one they chose. The sources ticked go by 'source'. */
	private edited = $state.raw<ReadonlySet<string>>(new Set());
	/** Params the workspace fills from where it is, and does not ask. */
	private filled = $state.raw<ReadonlySet<string>>(new Set());
	/** Whether the stage opened this form by itself, and not a person who picked it. */
	private byStage = false;
	/** The params whose values stay when the project changes under the form, though it would open on others: a step's, or what was just run. */
	private held: ReadonlySet<string> = new Set();
	/** The step whose values the form was opened with, to do it again. */
	again = $state.raw<Step | null>(null);
	/** The form opened by itself on the values of a step in force: nobody asked to do that step again, so Apply asks before it takes its place. */
	inUse = $state(false);
	/** The event's sources an operation that reads several is run on. */
	picked = $state<string[]>([]);
	tried = $state(false);
	running = $state(false);
	runError = $state<string | null>(null);
	/** The form as it was when `runError` was said of it. */
	private refused = '';
	/** What each form left with values typed in it held, by where it was and its operation. */
	private drafts = new Map<string, Draft>();
	/** The form a stage was left on, where it had values typed in it. */
	private leftAt = new Map<string, string>();
	/** The form was opened on what was typed in it before. */
	restored = $state(false);
	/** The form as it was last run or restored: only what is typed after it is kept on leaving. */
	private settledAs = '';
	/** What the last operation answered, until something else is shown. */
	/** The last result. `uncut` for one a person signs: drawn with nothing shortened or left to scroll to. */
	result = $state.raw<{ title: string; views: View[]; read?: string[]; uncut?: boolean; module?: SetupModule; /** The object that was issued to the module's test. */ issued?: string; /** The display units it is in. */ units?: string } | null>(null);
	/** The matrix that was made, drawn with its result. */
	made = $state.raw<{ name: string; held: SpecMatrix } | null>(null);
	/** Every matrix the run made, by name. */
	madeAll = $state.raw<string[]>([]);
	/** How far the operation that runs has got (`op.progress`); a total of -1 is a stage that cannot count itself. */
	progress = $state.raw<{ done: number; total: number; /** The step it is at, where a press runs several. */ doing?: string } | null>(null);
	/** Cancel was asked of it: it stops at its next report. */
	cancelling = $state(false);
	/** The derivation the form was filled in for. */
	private builtFor = '';
	/** The events a reference may combine, as the service lists them, by the derivation it was asked for. */
	private events_ = $state.raw<{ of: unknown; events: { event: string; seconds: number; matrices: string[] }[]; said: string } | null>(null);
	/** The object selected, read as a matrix of its channels; null for one that is not. */
	matrix = $state.raw<{ name: string; held: SpecMatrix } | null>(null);
	/** The curves selected on flat axes, for a selection Analysis stands in depth; null for one it does not. */
	flat = $state.raw<View[] | null>(null);
	/** What the values of the form were understood as, by the last preview or run of them, and what was sent. */
	private heard = $state.raw<{ rows: ReadingRow[]; preview: boolean; of: string } | null>(null);
	/** How reading it stands: a matrix of many channels takes seconds. Null for an object that is none. */
	matrixRead = $state.raw<{ name: string; state: 'reading' | 'done' | 'failed' } | null>(null);
	private matrixSeq = 0;
	/** What Run All Stages did, or would do, until something else is run. */
	flow = $state.raw<Flow | null>(null);
	/** The project as it was when the list of what would run was made. */
	private flowOf: unknown = null;
	flowError = $state<string | null>(null);
	runningAll = $state(false);
	/** Why each suggested value is what it is, held with the value it was given for. */
	private suggested = $state.raw<Record<string, { value: unknown; reason: string }>>({});
	/** What Suggest gave that differs from the form, for a person to take or not; null before it was asked. */
	offers = $state.raw<Offer[] | null>(null);
	/** The operation that chooses the same more fully, where Suggest names one. */
	offersSee = $state<string | null>(null);
	seeTitle(): string {
		return this.app.catalog?.operations.find((o) => o.id === this.offersSee)?.title ?? '';
	}
	suggesting = $state(false);
	/** A source was just added. */
	private justAdded = false;
	/** The class and the origin a person stated of the source last added, which the next one opens on. */
	private carried: ParamValues = {};
	/** The kind of object that source was: a table of levels is not what a recording was. */
	private carriedFrom = '';
	/** What was stated of the last source, where the one picked is of the same kind. */
	private get carriedOn(): ParamValues {
		return this.opId === ADD_SOURCE && this.kindOf(this.values.source) === this.carriedFrom ? this.carried : {};
	}
	private kindOf(name: unknown): string {
		return this.objects.find((o) => o.name === name)?.kind ?? '';
	}
	/** The values kept from earlier steps for the form on show, by param, and the form they are of. */
	private kept_ = $state.raw<{ of: string; values: Record<string, Kept> }>({ of: '', values: {} });
	/** What the fields kept hold where nothing is kept. */
	private bare: ParamValues = {};
	/** The records of the objects a form reads, by the object. */
	private listed = $state.raw<Record<string, ReturnType<typeof recordsOf>>>({});
	/** The steps of the revision the next one follows, by the name of its record. */
	private follows = $state.raw<{ record: string; steps: Step[] } | null>(null);
	/** Issue with what is open said to be open. */
	knowing = $state(false);
	/** The identity of the finding being accepted, and the words a person accepts it with. The name stays for the next. */
	accepting = $state<string | null>(null);
	by = $state('');
	why = $state('');
	/** The words are for every finding of the kind, not the one alone. */
	every = $state(false);
	/** The action the words are for: '' to accept the finding, else one of those it takes. */
	acting = $state('');
	/** What the last action on a finding did, in words, by the list it was taken in. */
	private saidOf = $state.raw({ of: '', words: '' });
	get settledSaid(): string {
		return this.saidOf.of === this.place('') ? this.saidOf.words : '';
	}
	set settledSaid(words: string) {
		this.saidOf = { of: this.place(''), words };
	}
	/** Why the last action on a finding did not go through. */
	findingError = $state<string | null>(null);
	/** The project's objects when From a Run asked for a file: the first that comes in is offered as a source. */
	private awaitingRun: Set<string> | null = null;

	constructor(private readonly app: AppState) {
		app.analysis.on('op.progress', (data) => {
			const { op, done, total, step, doing = step } = data as unknown as { op: string; done: number; total: number; step?: string; doing?: string };
			if (!this.running && !(this.suggesting && op === this.suggestAsked)) return;
			// a count that names no step is of the one that runs, and starts again with the next: it is no share of the whole
			this.progress = op === BRING_UP && !doing ? { done: 0, total: -1 } : { done, total, ...(doing ? { doing } : {}) };
		});
	}

	/** The request a Suggest waits for: what it reports is under that name. */
	private suggestAsked = '';

	/** Stop what runs, or the suggestion being worked out, at its next report of progress (`op.cancel`). */
	async cancel(): Promise<void> {
		if (!(this.running || this.suggesting) || this.cancelling) return;
		this.cancelling = true;
		try {
			await this.app.analysis.request('op.cancel', {});
		} catch (err) {
			this.refuse(err);
			this.cancelling = false;
		}
	}
	/** What ran has ended. */
	private ended(): void {
		this.running = this.cancelling = false;
		this.runningOp = null;
		this.progress = null;
	}

	/** The name of who is at the station, as the forms were last given it. */
	private signed = '';
	/** Put who is at the station where a form asks for a person's name, but over none that was typed. */
	signAs(): void {
		const [was, now] = [this.signed, this.app.person.name ?? ''];
		this.signed = now;
		if (!this.by.trim() || this.by === was) this.by = now;
		for (const name of this.signers) {
			if (this.held.has(name) || (this.values[name] !== '' && this.values[name] !== was)) continue;
			const ran = this.asked() === this.settledAs;
			this.values[name] = this.opened[name] = now;
			if (ran) this.settledAs = this.asked();
		}
	}
	/** The fields of the form that hold the name of who does it. */
	private get signers(): string[] {
		return this.params.filter((p) => p.name === 'by' && p.type === 'string').map((p) => p.name);
	}

	private get objects(): ProjectObject[] {
		return this.app.project.summary?.objects ?? [];
	}

	get environments(): ProjectObject[] {
		return this.objects.filter((o) => o.kind === 'environment');
	}

	get environment(): ProjectObject | null {
		return this.environments.find((o) => o.name === this.environmentName) ?? this.environments[0] ?? null;
	}

	get events(): LifeEvent[] {
		return this.environment?.events ?? [];
	}

	get event(): LifeEvent | null {
		return this.events.find((e) => e.name === this.eventName) ?? this.events[0] ?? null;
	}

	/** The derivations of the event, in the project's order. */
	get records(): ProjectObject[] {
		const [life, event] = [this.environment?.name, this.event?.name];
		return this.objects.filter((o) => o.derives && o.derives.environment === life && o.derives.event === event);
	}

	/** The derivation on show: the one picked, or the last that is open, or the last. */
	get record(): ProjectObject | null {
		const records = this.records;
		return records.find((o) => o.name === this.recordName) ?? records.findLast((o) => !o.derives?.revision) ?? records.at(-1) ?? null;
	}

	/** The derivation an operation is recorded in: an issued one takes no more steps. */
	get openRecord(): ProjectObject | null {
		return this.record && !this.record.derives?.revision ? this.record : null;
	}

	get stages(): Stage[] {
		return this.read.stages;
	}

	get steps(): Step[] {
		return this.read.steps;
	}

	/**
	 * Whether what is settled just now is not yet in the list of findings: the project has changed
	 * and the service has not answered what is open in it. An action then would be sent for a
	 * finding that may be settled already, and be recorded a second time.
	 */
	get settling(): boolean {
		return this.running || (!!this.app.project.summary && this.readOf !== this.app.project.summary);
	}

	/** Apply has to wait: nothing is read of what was picked, or a revision would be issued on what is known from before the last step. */
	get notYet(): boolean {
		return this.reading || (this.opId === ISSUE && !this.running && this.settling);
	}

	/** The operation that runs now, by its id. */
	private runningOp = $state.raw<string | null>(null);
	/** The operation still running that was started in another form than the one open, where this one reads the sources; '' for none. */
	get stillMaking(): string {
		const op = this.running && this.runningOp && this.runningOp !== this.opId && this.readsSeveral ? this.app.catalog?.operations.find((o) => o.id === this.runningOp) : undefined;
		return op?.title ?? '';
	}

	/** The project has changed and what the form reads of the derivation is not read again yet: run now, it would be on the sources known from before. */
	get waitsForStages(): boolean {
		return this.readsSeveral && !!this.event && this.settling && !this.running && !this.stagesError;
	}

	/** The files behind the sources that are not as they were imported. */
	get changedFiles(): Stages['changedFiles'] {
		return this.openRecord ? this.read.changedFiles : [];
	}
	/** A source the event lists that no object of the project is. */
	missing(source: string): boolean {
		return !this.objects.some((each) => each.name === source);
	}
	/** What an issue now would make, by name, revision, level and duration. */
	get toIssue(): Stages['toIssue'] {
		if (!this.openRecord) return [];
		// a first issue is named by the form while it is open, and the form is what will be issued
		const typed = this.opId === ISSUE && !this.values.revises ? String(this.values.name ?? '').trim() : '';
		return typed ? this.read.toIssue.map((each) => (each.revision === 'A' ? { ...each, name: typed } : each)) : this.read.toIssue;
	}

	/** The stages of what was just picked are not read yet: nothing of the last one is shown for them. */
	get reading(): boolean {
		return !!this.event && !this.stages.length && !this.stagesError;
	}

	/** Everything open in the derivation, in the order of the stages. */
	get allFindings(): Finding[] {
		return this.read.findings;
	}

	/** What is open at the stage on show. */
	get findings(): Finding[] {
		return this.read.findings.filter((f) => f.stage === this.stages[this.stage]?.name);
	}

	/** The operations offered at the stage on show; before there is an event, what makes one. */
	get operations(): OperationDescriptor[] {
		const ids = this.stages[this.stage]?.operations ?? [this.environment ? ADD_EVENT : NEW_ENVIRONMENT];
		const all = this.app.catalog?.operations ?? [];
		return ids.flatMap((id) => all.find((o) => o.id === id) ?? []);
	}

	get op(): OperationDescriptor | null {
		return this.app.catalog?.operations.find((o) => o.id === this.opId) ?? null;
	}

	private get params(): ParamDescriptor[] {
		return this.op ? this.app.analyze.paramsOf(this.op) : [];
	}

	/** Whether the operation reads one or more of the event's sources, which are ticked instead of typed. */
	get readsSeveral(): boolean {
		return this.opId !== ADD_SOURCE && !!this.op?.params.some((p) => p.name === 'more') && !!this.op.params.some((p) => p.name === 'source');
	}

	/** The form reads matrices of cross terms, every one ticked by the same form. */
	get readsMatrices(): boolean {
		return this.readsSeveral && /matri/i.test(this.op?.params.find((p) => p.name === 'source')?.label ?? '');
	}

	/** The form reads time histories as well as matrices: a map takes either. */
	get readsHistories(): boolean {
		const source = this.op?.params.find((p) => p.name === 'source');
		return !!source && objectKinds(source).includes('time_history');
	}

	/** The event's sources, and what Screen and Reduce made of them, that the operation can read. */
	get readable(): LifeEvent['sources'] {
		const kinds = this.op?.params.find((p) => p.name === 'source');
		const taken = kinds ? objectKinds(kinds) : [];
		const sources = this.event?.sources ?? [];
		const made = this.read.became.flatMap((b) => {
			const of = sources.find((s) => s.object === b.of);
			return of && b.object !== b.of ? [{ ...of, object: b.object }] : [];
		});
		// what a step made can be a source of the event in its own right too: it is read once
		const reads = (object: ProjectObject | undefined) => !!object && taken.includes(object.kind) && (!this.readsMatrices || object.records === undefined || object.kind === 'time_history' || this.isMatrix(object));
		return [...sources, ...made.filter((m) => !sources.some((s) => s.object === m.object))].filter((s) => reads(this.objects.find((o) => o.name === s.object)));
	}

	get formParams(): ParamDescriptor[] {
		// the records of each source are asked only where the step done again was run on some of them
		const several = this.opId === ADD_SOURCE ? ['more'] : this.readsSeveral ? ['source', 'more', ...(this.recall().more_records ? [] : ['more_records'])] : [];
		const asked = this.params.filter((p) => !this.filled.has(p.name) && !several.includes(p.name) && !p.in_view && !asksWhere(p) && p.name !== this.op?.commits && belongs(p, this.values, this.params) && ofKind(p, this.event?.kind, this.values)).map((p) => (this.opId === ADD_EVENT && p.name === 'duration_s' ? { ...p, min: undefined } : p.name === 'order' && this.orderWanted ? { ...p, options: p.options?.filter((o) => o.value !== '') } : this.issuedLocal(this.byNumber(this.byName(this.lastMadeFirst(this.asMeasured(this.onlyMadeHere(this.onlyIssued(this.canServe(pickedFrom(p, this.readsSeveral && this.picked.length === 1 ? { ...this.values, source: this.picked[0] } : this.values, this.objects)))))))))));
		if (this.opId === ADD_STEP) return handParams(asked);
		// both are pressed on the finding itself: one screens again, and the other is accepting it by name
		if (this.opId === APPLY_ACTION) return asked.map((p) => (p.name === 'action' ? { ...p, options: p.options?.filter((o) => ![ANOTHER_PAIR, ...(this.asksWho ? [] : [LEAVE])].includes(String(o.value))) } : p));
		// who starts it and what is kept are asked only of a revision that follows one that is issued
		if (this.opId === START) return asked.filter((p) => !['revises', 'steps_kept', 'by'].includes(p.name) || (this.issuedRecords.length > 0 && (p.name === 'revises' || (!!this.values.revises && p.name === 'by'))));
		if (this.opId === ISSUE) {
			// what is open is ticked beside its list, and what it revises is asked only where something is in force;
			// issuing an earlier product is a choice only where one is picked
			const inForce = this.inForce;
			return asked.filter((p) => p.name !== 'with_open' && (p.name !== 'unchanged' || this.repeats) && (p.name !== 'revises' || inForce.length > 0) && (p.name !== 'earlier' || !!this.willIssue?.picked?.after.length)).map((p) => (p.name === 'specification' ? this.madeHere(p) : p.name === 'revises' ? { ...p, type: 'enum' as const, options: [{ value: '', label: 'Neither: it is another specification, under a name of its own' }, ...inForce.map((each) => ({ value: each.name, label: this.revisionsIssued().find((one) => one.specification === each.name && one.revision === each.revision)?.label ?? `${each.name}, revision ${each.revision}` }))] } : p));
		}
		// a folder is written of a reference by the derivation that made it
		if (this.opId === WRITE_FOLDER) return asked.map((p) => (p.name === 'specification' ? this.madeHere(p) : p));
		// which events are combined is asked before how
		return motionsTogether([...asked.filter((p) => p.name === 'combine_events'), ...asked.filter((p) => p.name !== 'combine_events')]);
	}

	/** A choice of what this derivation made, where the service says what each object was made in. */
	private madeHere(p: ParamDescriptor): ParamDescriptor {
		if (!this.objects.some((o) => 'made_in' in o)) return p;
		const mine = (name: string) => !!(this.objects.find((o) => o.name === name) as { made_in?: string[] } | undefined)?.made_in?.includes(this.record?.name ?? '');
		return { ...p, options: p.options?.filter((o) => o.value === '' || mine(String(o.value))) };
	}

	/** The revision would repeat the one before it, as the service says when the form opens or refuses it for that. */
	private get repeats(): boolean {
		return !!this.read.asks.unchanged?.said || this.values.unchanged === true || (!!this.runError && this.refusedOf.detail?.param === 'unchanged');
	}

	/** The issued specifications of the event in force, which a new one revises or stands beside. */
	private get inForce(): { name: string; revision: string }[] {
		return [...(this.read.asks.revises?.said ?? '').matchAll(/(?:^|; )(.+?) revision (\S+)(?=;|$)/g)].map(([, name, revision]) => ({ name, revision }));
	}

	/** What the steps made, the last first, and the rest after it: the limit just made is the one a profile is drawn over. */
	private lastMadeFirst(p: ParamDescriptor): ParamDescriptor {
		// a revision is listed by its standing
		if (p.issued || p.type !== 'enum' || !/^(objects|verb):/.test(p.options_from ?? '') || !p.options) return p;
		// several of one step stay in the order it made them
		const made = this.steps.toReversed().flatMap((step) => step.makes);
		const at = (value: ParamValue) => (made.includes(String(value)) ? -made.indexOf(String(value)) : -Infinity);
		return { ...p, options: p.options.toSorted((a, b) => Number(b.value === '') - Number(a.value === '') || (at(b.value) === at(a.value) ? 0 : at(b.value) - at(a.value))) };
	}

	/** A record as it was measured holds no statistic: in a list of limits its name says so. */
	private asMeasured(p: ParamDescriptor): ParamDescriptor {
		if (p.name !== 'limit' || p.type !== 'enum' || !p.options_from) return p;
		const bare = new Set([...this.read.became, ...(this.event?.sources ?? []).map(({ object, class: of }) => ({ object, class: of }))].filter((each) => each.class !== 'table').map((each) => each.object));
		return { ...p, options: p.options?.map((o) => (bare.has(String(o.value)) ? { ...o, label: `${o.label}, one source, no statistic in it` } : o)) };
	}

	/** What can be a source of this kind of event and is none yet, with what a derivation made after what came in. */
	private canServe(p: ParamDescriptor): ParamDescriptor {
		const kinds = this.opId === ADD_SOURCE && p.name === 'source' && SERVES[this.event?.kind ?? ''];
		if (!kinds || !p.options) return p;
		const already = new Set(this.event!.sources.map((each) => each.object));
		const of = (name: string) => this.objects.find((each) => each.name === name) as (ProjectObject & { made_in?: string[] }) | undefined;
		const made = (name: string) => Number(!!of(name)?.made_in?.length || !!of(name)?.issued?.length);
		// what this derivation made is no source of it
		const own = (name: string) => !!of(name)?.made_in?.includes(this.record?.name ?? '');
		const options = p.options.filter((o) => o.value === '' || o.value === this.values.source || (!already.has(String(o.value)) && !own(String(o.value)) && kinds.includes(of(String(o.value))?.kind ?? '')));
		const taken = !options.some((o) => o.value !== '') && p.options.some((o) => already.has(String(o.value)));
		return { ...p, ...(taken ? { none_said: ALL_ADDED } : {}), options: options.toSorted((a, b) => made(String(a.value)) - made(String(b.value))) };
	}

	/** What this derivation made, for a step that refuses the levels of any other. */
	private onlyMadeHere(p: ParamDescriptor): ParamDescriptor {
		if (!TAILORS.has(this.opId ?? '') || p.name !== 'specification' || !this.openRecord || !p.options) return p;
		const made = new Set([...this.steps.flatMap((step) => step.makes), ...this.toIssue.map((each) => each.specification)]);
		return { ...p, options: p.options.filter((o) => o.value === '' || made.has(String(o.value))) };
	}

	/** A test runs what is issued, so only that is offered for one: any other would be refused once the form is filled. */
	private onlyIssued(p: ParamDescriptor): ParamDescriptor {
		if (!p.issued && (this.opId !== ADD_TEST || p.name !== 'specification') || p.type !== 'enum') return p;
		const issued = new Set(this.planned.flatMap((each) => each.issued.map((one) => one.object)));
		const options = p.options?.filter((o) => o.value === '' || issued.has(String(o.value)));
		return options?.length || p.issued ? { ...p, options: options ?? [] } : p;
	}

	/** What the environment issued, or one event of it, the ones in force first. */
	revisionsIssued(event?: string): ReturnType<typeof revisionsOf> {
		return this.issuedHere.filter((each) => each.environment === this.environment?.name && (event === undefined || each.event === event));
	}
	/** Every revision issued, its label with the time as the report prints it, where the service's has the day in UTC. */
	private get issuedHere(): ReturnType<typeof revisionsOf> {
		return revisionsOf(this.objects).map((each) => ({ ...each, label: localLabel(each) }));
	}
	/** The choices of a field, each issued revision by the label it has everywhere else. */
	private issuedLocal(p: ParamDescriptor): ParamDescriptor {
		if (!p.issued || !p.options) return p;
		const known = revisionsOf(this.objects);
		return { ...p, options: p.options.map((o) => ({ ...o, label: known.filter((each) => each.object === String(o.value)).reduce((label, each) => label.replace(each.label, () => localLabel(each)), o.label) })) };
	}
	/** What an event issued, as the plan lists it, each named by its letter, date and standing. */
	named(event: string, issued: Planned['issued']): (Planned['issued'][number] & { label: string })[] {
		const known = this.revisionsIssued(event);
		const at = (one: Planned['issued'][number]) => known.findIndex((each) => each.specification === one.specification && each.revision === one.revision);
		const old = (one: Planned['issued'][number]) => Number(/^superseded/i.test(one.now));
		return issued.toReversed().map((one) => ({ ...one, label: known[at(one)]?.label ?? `${one.specification}, revision ${one.revision}${one.now && !/^as issued/i.test(one.now) ? `, ${one.now.charAt(0).toLowerCase()}${one.now.slice(1)}` : ''}` })).toSorted((a, b) => old(a) - old(b) || at(a) - at(b));
	}
	/** The revision a derivation was issued as, with its date and standing; null for one that is open. */
	recordSaid(name: string): string | null {
		const issued = this.revisionsIssued().find((each) => each.derivation === name);
		const revision = this.objects.find((o) => o.name === name)?.derives?.revision;
		if (issued) return issued.label.replace(`${issued.specification}, `, () => '');
		return revision ? `revision ${revision}` : null;
	}
	/** Whether two revisions of the environment can be put side by side. */
	get canCompare(): boolean {
		return this.revisionsIssued().length > 1 && !!this.app.catalog?.operations.some((o) => o.id === COMPARE) && this.stages.some((each) => each.operations.includes(COMPARE));
	}
	/** Open the form that compares an issued revision, or the event's in force, with another. */
	compare(revision = (this.revisionsIssued(this.event?.name)[0] ?? this.revisionsIssued()[0])?.object ?? ''): void {
		this.pickStage(this.stages.findIndex((each) => each.operations.includes(COMPARE)));
		this.openOp(COMPARE, { revision });
	}

	/** A source that does not say itself whether it was measured or simulated. */
	private saysNoOrigin(name: string): boolean {
		const object = this.objects.find((o) => o.name === name);
		return !!object && !object.source;
	}
	/** Whether the origin of a source is a person's to state. */
	canSetOrigin(name: string): boolean {
		return this.saysNoOrigin(name) && !!this.app.catalog?.operations.some((o) => o.id === SET_ORIGIN);
	}
	/** Open the form that states where a source of an event is from, on what is stated now. */
	setOrigin(event: string, name: string): void {
		if (event !== this.event?.name) this.pickEvent(event);
		const label = this.event?.sources.find((each) => each.object === name)?.label;
		this.openAtSources(SET_ORIGIN, { name, origin: label === 'SIM' ? 'simulated' : label ? 'measured' : '' });
	}

	/** The derivations of the event that are issued, the last first. */
	get issuedRecords(): ProjectObject[] {
		return this.records.filter((o) => o.derives?.revision).reverse();
	}

	/** A record's number as a choice of the records there are, each with its channel, where they are known. */
	private byNumber(p: ParamDescriptor): ParamDescriptor {
		const held = p.type === 'integer' && p.name === 'record' ? this.listed[String(this.values.source ?? this.values.data ?? '')] : undefined;
		return held?.length ? { ...p, type: 'enum', options: held.map((each) => ({ value: each.number, label: each.label })) } : p;
	}

	/** A name that has to be one the event or its derivation holds, as a choice of those. */
	private byName(p: ParamDescriptor): ParamDescriptor {
		const list = (names: string[]) => ({ ...p, type: 'enum' as const, options: names.map((name) => ({ value: name, label: name })) });
		if ((this.opId === REMOVE_SOURCE && p.name === 'name') || ([CHANGED_SOURCE, STOOD].includes(this.opId ?? '') && p.name === 'source')) return list((this.event?.sources ?? []).map((each) => each.object));
		if (this.opId === SET_ORIGIN && p.name === 'name') return list((this.event?.sources ?? []).map((each) => each.object).filter((name) => this.saysNoOrigin(name)));
		// a revision is not compared with itself
		if (this.opId === COMPARE && p.name === 'before') return { ...p, options: p.options?.filter((o) => o.value !== this.values.revision).map((o) => (o.value === '' ? { ...o, label: 'The revision before it' } : o)) };
		if (this.opId !== WITHDRAW) return p;
		if (p.name === 'finding') return list(this.accepted.filter((each) => each.people.some((one) => !one.void)).map((each) => each.finding));
		const people = this.accepted.find((each) => each.finding === this.values.finding)?.people.filter((one) => !one.void) ?? [];
		return p.name === 'accepted_by' && people.length ? { ...p, type: 'enum', options: [{ value: '', label: '(whoever withdraws it)' }, ...people.map((one) => ({ value: one.name, label: one.name }))] } : p;
	}

	/** The objects the form reads records of. */
	private get readFrom(): string[] {
		// a response is held at a channel of the function that gives it, and not of the profile
		if ('function' in this.values) return [String(this.values.function ?? '')].filter(Boolean);
		return this.readsSeveral ? this.picked : ['source', 'data', 'limit', 'specification'].map((name) => String(this.values[name] ?? '')).filter(Boolean).slice(0, 1);
	}

	/** Ask which channel each record of what the form reads is of, where the form asks for one by its number or its name. */
	async readRecords(): Promise<void> {
		if (!this.params.some((p) => PICKED_FROM_RECORDS.has(p.name))) return;
		const project = this.app.project.summary;
		for (const name of this.readFrom.filter((each) => !(each in this.listed))) {
			this.listed = { ...this.listed, [name]: [] };
			try {
				const held = recordsOf(await this.app.analysis.request<ProjectChildren>('project.children', { name }));
				if (this.app.project.summary === project) this.listed = { ...this.listed, [name]: held };
			} catch {
				// the field is typed, as where nothing is listed
			}
		}
	}

	/** What a field that is typed can be picked from: the records read by their numbers, or their channels. */
	get choices(): Record<string, { many: boolean; heading: string; options: { value: string; label: string }[] }> {
		const read = this.readFrom.map((name) => ({ name, records: this.listed[name] ?? [] })).filter((each) => each.records.length);
		const dofs = [...new Set(read.flatMap((each) => each.records.map((one) => one.dof)))].filter(Boolean);
		const out: SpecifyState['choices'] = {};
		const events = this.events_?.events.filter((each) => each.matrices.length) ?? [];
		if (events.length && this.combines) out.combine_events = { many: true, heading: 'Events of this environment with a matrix', options: events.map((each) => ({ value: each.event, label: `${each.event}, ${timeSaid(each.seconds)}: ${each.matrices.join(', ')}` })) };
		for (const p of this.formParams) {
			if (p.type !== 'string') continue;
			const open = this.opId === ACCEPT && p.name === 'finding' ? this.allFindings.filter((each) => this.takesAccept(each)) : [];
			if (open.length) out.finding = { many: !!p.multiline, heading: 'Open findings', options: open.map((each) => ({ value: each.finding, label: each.said })) };
			else if (p.name === 'channel' && dofs.length) out.channel = { many: false, heading: 'Channels read', options: dofs.map((dof) => ({ value: dof, label: dof })) };
			else if (p.name === 'dof' && dofs.length) out.dof = { many: this.opId === LIFT_TONES, heading: 'Channels read', options: dofs.map((dof) => ({ value: dof, label: dof })) };
			else if (p.name === 'dofs' && dofs.length) out.dofs = { many: true, heading: 'Channels read', options: dofs.map((dof) => ({ value: dof, label: dof })) };
			else if (p.name === 'shared' && dofs.length) out.shared = { many: false, heading: 'Channels read', options: dofs.map((dof) => ({ value: dof, label: dof })) };
			else if (this.listOf(p).length) out[p.name] = { many: !!p.offers, heading: /shock/.test(p.offers ?? p.picks ?? '') ? 'Records of shocks' : 'Channels', options: this.listOf(p).map((each) => ({ value: each, label: each })) };
			else if (p.name === 'more' && this.alikeWith().length) out.more = { many: true, heading: 'Sources of the event, and what was made of them', options: this.alikeWith().map((name) => ({ value: name, label: name })) };
			else if (clearable(p).length) out[p.name] = { many: true, heading: 'Fields to leave with nothing', options: clearable(p).map((name) => ({ value: name, label: name })) };
			else if (p.name === 'records' && p.multiline && !this.params.some((one) => one.name === 'source')) {
				const matrices = HOLD_AGAINST_FIELD.has(this.opId ?? '');
				// a run of the lab test is not the field the map is held against
				const from = [...(this.event?.sources ?? []), ...this.read.became].filter((each) => !matrices || each.class !== 'lab');
				const held = [...new Set(from.map((each) => each.object))].filter((name) => this.objects.some((o) => o.name === name && (matrices ? this.isMatrix(o) : !/record numbers/i.test(p.label) && o.kind === 'time_history')));
				if (held.length) out.records = { many: true, heading: matrices ? 'Field matrices of the event' : 'Time histories of the event', options: held.map((name) => ({ value: name, label: name })) };
			} else if ((p.name === 'records' || p.name === 'source_records') && read.length) out[p.name] = { many: true, heading: `Records of ${read[0].name}`, options: read[0].records.map((one) => ({ value: String(one.number), label: one.label })) };
		}
		return out;
	}

	/** What the first object of the form can be read with, alike: what the derivation holds that its own picker takes, but for the one picked and what this operation made. */
	private alikeWith(): string[] {
		const first = this.params.find((p) => p.type === 'enum' && /^objects:/.test(p.options_from ?? ''));
		if (!first) return [];
		const [own] = this.ofItself();
		const held = [...(this.event?.sources ?? []).map((each) => each.object), ...this.steps.flatMap((step) => step.makes)].filter((name) => !own.has(name) && name !== this.values[first.name]);
		const kinds = objectKinds(first);
		return [...new Set(held)].filter((name) => this.objects.some((o) => o.name === name && kinds.includes(o.kind)));
	}

	/** The names a text is picked from, of every object the form reads there; none where the project lists none. */
	private listOf(p: ParamDescriptor): string[] {
		const [param, key] = (p.offers ?? p.picks ?? '').split('.');
		if (!key) return [];
		const of = param === 'source' ? this.readFrom : [String(this.values[param] ?? '')];
		return [...new Set(of.flatMap((name) => { const held = (this.objects.find((o) => o.name === name) as Record<string, unknown> | undefined)?.[key]; return Array.isArray(held) ? held.map(String) : []; }))];
	}

	/** The form combines whole events, each by its own matrices. */
	get combinesEvents(): boolean {
		return this.combines && !!String(this.values.combine_events ?? '').trim();
	}
	private get combines(): boolean {
		return this.params.some((p) => p.name === 'combine_events');
	}
	/** Ask which events a reference may combine, where the form does. */
	async readEvents(): Promise<void> {
		const derivation = this.record?.name;
		const of = this.app.project.summary;
		if (!this.combines || !derivation || this.events_?.of === of) return;
		try {
			const res = await this.app.analysis.request<{ reason?: string; events?: { event: string; seconds: number; matrices: string[] }[] }>('project.suggest_events', { derivation });
			if (of === this.app.project.summary) this.events_ = { of, events: res.events ?? [], said: res.reason ?? '' };
		} catch {
			// the events are typed, as where the service names none
		}
	}

	/** The object picked as a source states no unit, so the form has to. */
	private get unitWanted(): boolean {
		return this.opId === ADD_SOURCE && 'data_unit' in this.values && [String(this.values.source ?? ''), ...this.adding].some((name) => this.read.unitless.includes(name));
	}

	/** Channels of a source that may be the project's own under another name, by the source. */
	get alikeChannels(): { source: string; pairs: { its: string; known: string; as: string }[] }[] {
		if (!this.openRecord || !this.offered(SAME)) return [];
		const by = Map.groupBy(this.read.alike, (each) => each.source);
		return [...by].map(([source, pairs]) => ({ source, pairs }));
	}
	/** The form that says they are the same, filled in for a person to look over. */
	openSame(source: string): void {
		const pairs = this.alikeChannels.find((each) => each.source === source)?.pairs ?? [];
		this.openAtSources(SAME, { source, pairs: pairs.map((each) => `${each.its} = ${each.known}`).join('\n') });
	}

	/** The head each object of a picker is listed under, by the field. */
	get heads(): Record<string, Record<string, string>> {
		const heads = {
			made: this.steps.flatMap((each) => each.makes).reverse(),
			elsewhere: this.objects.filter((o) => 'made_in' in o).map((o) => o.name),
			event: [...(this.event?.sources ?? []).map((each) => each.object), ...this.read.became.map((each) => each.object), ...(this.planned.find((each) => each.event === this.event?.name)?.issued ?? []).map((each) => each.object)]
		};
		return Object.fromEntries(this.formParams.flatMap((p) => { const under = headed(p, heads); return under ? [[p.name, under]] : []; }));
	}

	/** The fields the form cannot run without, marked before Apply is pressed. */
	get required(): string[] {
		return this.formParams.filter((p) => needed(p) || (p.name === 'data_unit' && this.unitWanted) || (p.name === 'order' && this.orderWanted) || (this.opId === ADD_EVENT && p.name === 'duration_s') || (this.opId === ISSUE && p.name === 'specification' && (this.willIssue?.ends.length ?? 0) > 1) || (this.opId === START && p.name === 'by')).map((p) => p.name);
	}

	/** The unit a bare number is read in, under each field of a physical quantity. */
	get readAs(): Record<string, string> {
		return readIn(this.formParams, this.app.units.length?.unit);
	}

	/** What the values in the form were understood as; null once any of them is changed. */
	get understood(): { rows: ReadingRow[]; preview: boolean } | null {
		return this.heard?.of === this.asked() ? this.heard : null;
	}

	private asked(): string {
		return JSON.stringify([this.opId, this.values, this.picked]);
	}

	/** The form as it stood, its order aside, when the service asked for the order of a margin and a floor: no document gives one for that pair. */
	private orderless = $state.raw<string | null>(null);

	private withoutOrder(): string {
		return JSON.stringify([this.opId, { ...this.values, order: '' }, this.picked]);
	}

	/** The order of margin and floor is a person's to state in this form, and has no default. */
	get orderWanted(): boolean {
		return this.orderless !== null && 'order' in this.values && this.orderless === this.withoutOrder();
	}

	/** What was tried last was Apply, and not Preview, which takes a count left blank. */
	private keeping = $state(false);

	/** What the service would refuse in the forms that name a new thing, said at the field. */
	get problems(): Record<string, string> {
		const out: Record<string, string> = {};
		const blank = (name: string, words: string) => {
			if (name in this.values && !String(this.values[name] ?? '').trim()) out[name] = words;
		};
		for (const p of this.formParams) {
			if (needed(p) && p.type === 'string') blank(p.name, blankWords(p));
			if (this.tried && this.keeping && asksCount(p) && holdsNothing(this.values[p.name])) out[p.name] = COUNT_WORDS;
			const wrong = partWords(p, this.values[p.name]);
			if (wrong) out[p.name] = wrong;
		}
		if (this.opId === START && this.values.revises) blank('by', 'Give the name of who starts the next revision.');
		if (this.opId === ISSUE && this.willIssue && !this.willIssue.picked && this.willIssue.ends.length > 1) out.specification = 'Pick which one to issue.';
		if (this.unitWanted) blank('data_unit', this.adding.length ? 'One or more of these state no unit: give the unit of their values, or "not stated" if nobody knows it.' : 'This source states no unit: give the unit of its values, or "not stated" if nobody knows it.');
		if (this.opId === ADD_EVENT) {
			blank('event', 'Give the event a name.');
			if (!(Number(withUnit(this.values.duration_s)?.number ?? this.values.duration_s) > 0)) out.duration_s = 'Enter more than 0 s.';
		}
		if (this.opId === ADD_STEP) {
			blank('operation', 'Say what was done.');
			Object.assign(out, handProblems(this.values));
		}
		return out;
	}

	/** Why Apply or Preview did nothing: the fields to put right, by their labels, some of which may be out of sight; null before it was tried. */
	get stopped(): string | null {
		if (!this.tried || this.running) return null;
		const wrong = this.formParams.filter((p) => this.errors[p.name]);
		if (!wrong.length && this.openAtIssue.length && !this.knowing) return `Nothing was issued. Settle what is open first, or tick "Issue with ${this.openAtIssue.length === 1 ? 'this finding' : `these ${this.openAtIssue.length} findings`} open".`;
		return putRight(wrong);
	}

	/** What is open and does not block the issue: the form lists it, and is run only by a person who says so. Asked once nothing blocks it. */
	get openAtIssue(): Finding[] {
		return this.opId === ISSUE && !this.issuedAlready && !this.blockers.length ? this.allFindings.filter((f) => f.matters === 'Needs a look') : [];
	}

	/** The refusal's detail, which has the code names of the fields it is of, and the values it was of. */
	private refusedOf = $state.raw<{ detail?: Record<string, unknown>; values: ParamValues }>({ values: {} });

	/** The fields a refusal is of: those it names, or else the one that holds what it says was asked for. */
	private refusedWhere(words: string): Record<string, string> {
		const named = refusedFields(this.refusedOf.detail, this.formParams, words, this.refusedOf.values);
		return Object.keys(named).length ? named : refusedAsked(words, this.formParams, this.refusedOf.values);
	}

	/** What the service refused, at the fields it named, until one of those is changed. It does not stop another run: what was refused may have been put right elsewhere. */
	get refusals(): Record<string, string> {
		if (!this.runError) return {};
		const at = this.refusedWhere(asSentence(this.runError));
		return Object.keys(at).every((name) => this.values[name] === this.refusedOf.values[name]) ? at : {};
	}

	/** The fields refused, by their labels, for the words beside the buttons; null where the refusal names none, '' once one of them is changed. */
	get refusedAt(): string | null {
		if (!this.runError || !Object.keys(this.refusedWhere(this.runError)).length) return null;
		const names = Object.keys(this.refusals);
		const at = this.formParams.filter((p) => names.includes(p.name));
		// one refusal at several fields is put right at any of them
		return at.length > 1 ? `Nothing was run. Put one of these right: ${at.map(plainLabel).join('; ')}.` : (putRight(at) ?? '');
	}

	/** What the service refused was of the form as it was, and a value has been changed since. */
	get refusedBefore(): boolean {
		return !!this.runError && this.refused !== this.asked();
	}

	get errors(): Record<string, string> {
		const wrong = { ...this.problems, ...validateAll(this.formParams, this.values, true) };
		// a field left blank because its sources differ is the service's to refuse, which names them
		return Object.fromEntries(Object.entries(wrong).filter(([name]) => !(this.kept_.values[name]?.differ && this.asKept(name))));
	}

	/** An operation says what it would do without doing it, or it does not. */
	get canPreview(): boolean {
		return !!this.op?.previews || !!this.op?.commits;
	}

	/** Some field of the form has a value the service can suggest. */
	get canSuggest(): boolean {
		return this.formParams.some((p) => p.suggest);
	}

	/** Under each field: the reason of a value suggested, until the person changes it, and what the kind picked means. */
	get notes(): FieldNotes {
		const out: FieldNotes = this.opId === ADD_STEP ? { ...HAND_NOTES } : this.opId === ISSUE ? { specification: { text: this.read.asks.specification?.said ? sentence(this.read.asks.specification.said) : '(none) issues the one the derivation ends in.' } } : {};
		if (this.opId === MAKE_MAP && !String(this.values.bands ?? '').trim()) out.bands = { text: 'Preview with this blank shows what each route reaches and a route for each band, with a button that puts them here.' };
		if (this.opId === ISSUE && this.read.asks.name?.said) out.name = { text: sentence(this.read.asks.name.said) };
		if (this.opId === ISSUE && this.read.asks.unchanged?.said) out.unchanged = { text: sentence(this.read.asks.unchanged.said) };
		if (this.opId === ISSUE && this.inForce.length) out.revises = { text: 'In force for this event now. Pick the one this takes the place of, or leave it and give this one a name of its own.' };
		if (this.events_?.said && this.combines) out.combine_events = { text: this.events_.said };
		if (!this.again) for (const name of this.preselected) out[name] = { lead: 'DEFAULT.', text: this.opId === ADD_SOURCE && name === 'source' && this.justIn.includes(String(this.values.source)) ? 'It came in with the last import.' : 'Picked by the app and not by you.' };
		for (const [name, value] of Object.entries(this.carriedOn)) if (!this.edited.has(name) && this.values[name] === value) out[name] = { lead: 'As the last source.', text: 'Change it where this one differs.' };
		const [signer, station] = [String(this.values.by ?? '').trim(), this.app.person.name ?? ''];
		const signs = SIGNS[this.opId ?? ''];
		if (signs && signer && station && !samePerson(signer, station)) out.by = { lead: 'Not the name at the station.', text: `${station} is at the station.${signs.replace('{signer}', () => signer)}` };
		const was = this.recall();
		for (const each of this.again?.chosen ?? []) {
			const who = CHOSE[each.by]?.(each.name);
			if (who && this.values[each.key] === was[each.key]) out[each.key] = { lead: who, text: `Step ${this.again?.number} was run with it.` };
		}
		for (const [name, each] of Object.entries(this.suggested)) if (this.values[name] === each.value && each.reason) out[name] = { lead: 'Suggested.', text: each.reason };
		const kind = this.opId === ADD_EVENT && KIND_NOTES[this.values.kind as LifeEvent['kind']];
		if (kind) out.kind = { text: kind };
		for (const [name, each] of Object.entries(this.kept_.values)) {
			if (this.asKept(name)) out[name] = each.differ ? { lead: 'The sources differ.', text: `${each.differ} Type the one to run with.` } : this.opId === MARK_SHOCK ? { lead: 'As it stands.', text: 'Applied as it is, this moves nothing on a record that has shocks marked. For another shock, change its number and its times.' } : { lead: `Kept from step ${each.step}, ${each.from}.`, text: 'It is run again unless you change it here.' };
			else if (this.edited.has(name) && !Object.is(this.values[name], each.value)) {
				const place = each.differ ? 'of what the sources hold' : `of ${this.saidAs(name, each.value)}, kept from step ${each.step}`;
				out[name] = { lead: 'Yours.', text: holdsNothing(this.values[name]) && !holdsNothing(this.bare[name]) ? `Blank runs the default, ${this.saidAs(name, this.bare[name])}, in place ${place}.` : `It is run in place ${place}.` };
			}
		}
		const source = this.opId === ADD_SOURCE && this.params.find((p) => p.name === 'source');
		const held = this.event?.sources.map((each) => each.object) ?? [];
		if (source && held.length && optionsFor(source).every((o) => held.includes(String(o.value)))) out.source = { text: ALL_ADDED };
		if (source && this.nothingToAdd && (source as { none_said?: string }).none_said !== ALL_ADDED) out.source = { text: 'The project holds nothing this takes yet. Import a file first; what comes in is then offered here.' };
		if (this.addable.length) out.source = { ...out.source, text: `${out.source ? `${out.source.text} ` : ''}Others of its kind can be ticked at the foot of this form, to add them in the same step.` };
		const worked = EDITED_IN_PLACE.has(this.opId ?? '') && this.openRecord && this.issuedHere.find((each) => each.object === this.values.specification);
		if (worked) out.specification = this.steps.some((step) => step.makes.includes(worked.object))
			? { lead: `Issued as revision ${worked.revision}.`, text: `${this.openRecord!.name} changes a copy of its own; what is issued stays as it is.` }
			: { lead: `Issued as revision ${worked.revision}.`, text: 'What is issued does not change. Start its next revision, or work on a copy.' };
		if (this.orderWanted) out.order = { lead: 'Required.', text: 'No document read here gives the order for this margin and this floor.' };
		return out;
	}

	/** The field holds what was kept, and nobody has worked in it. */
	private asKept(name: string): boolean {
		const kept = this.kept_.values[name];
		return !!kept && !this.edited.has(name) && Object.is(this.values[name], kept.value);
	}
	/** A value as its field shows it. */
	private saidAs(name: string, value: ParamValue): string {
		const p = this.params.find((each) => each.name === name);
		if (typeof value === 'boolean') return value ? 'On' : 'Off';
		if (value === '') return 'blank';
		return (p && optionsFor(p).find((o) => o.value === value)?.label) || `${value}${typeof value === 'number' && p?.unit ? ` ${p.unit}` : ''}`;
	}
	private keptFor(): string {
		return JSON.stringify([this.opId, this.openRecord?.name]);
	}
	/** The names of the objects the form reads. */
	private get readsNow(): string[] {
		return this.readsSeveral ? this.picked : (this.op?.params ?? []).filter((p) => p.options_from && !asksWhere(p)).map((p) => String(this.values[p.name] ?? '')).filter(Boolean);
	}
	/** Show in the fields what the operation keeps from the earlier steps of the derivation on what the form reads, as the service lists it. */
	readKept(): void {
		const op = this.op;
		const reads = this.readsNow;
		// what a record keeps after its issue, the service says
		const rows = !op || !this.record || op.id === ADD_STEP || this.values.afresh === true ? [] : this.read.keptValues.filter((each) => each.operation === op.id && reads.includes(each.object));
		const kept: Record<string, Kept> = {};
		for (const [name, all] of Map.groupBy(rows, (each) => each.param)) {
			const lines = BY_LINE.has(name) ? [...new Set(all.flatMap((each) => each.value.split('\n')).filter((line) => line.trim()))].join('\n') : null;
			const differ = lines === null && new Set(all.map((each) => each.value)).size > 1;
			const held = this.asShown(op!, [{ param: '', key: name, value: lines ?? all[0].value, shown: '', by: 'PERSON', name: '' }])[name];
			if (held === undefined) continue;
			// a switch has no blank: it stands as the operation has it, and its note says what the sources hold
			const none = typeof held === 'number' ? NaN : typeof held === 'boolean' ? (this.bare[name] ?? false) : '';
			const { step, from } = all.at(-1)!;
			kept[name] = { value: differ ? none : held, step, from, ...(differ ? { differ: all.map((each) => `Kept for ${each.object}: ${each.shown}, from step ${each.step}.`).join(' ') } : {}) };
		}
		this.holdKept(kept);
	}
	/** Each kept value goes in its field, and what is kept no longer leaves it, where nobody has worked in the field. */
	private holdKept(kept: Record<string, Kept>): void {
		const each = EACH_TIME[this.opId ?? ''] ?? [];
		const next = Object.fromEntries(Object.entries(kept).filter(([name]) => this.params.some((p) => p.name === name) && !this.filled.has(name) && !each.includes(name)));
		const names = [...new Set([...Object.keys(this.kept_.values), ...Object.keys(next)])];
		if (!names.length) return;
		const settled = this.asked() === this.settledAs;
		const put = Object.fromEntries(names.map((name) => [name, name in next ? next[name].value : this.bare[name]]));
		// a step done again holds what a person stated in it
		const mine = (name: string) => this.edited.has(name) || ['PERSON', 'APPROVED'].includes(this.choseAgain(name) ?? '') || !(this.held.has(name) || Object.is(this.values[name], this.opened[name]));
		const free = Object.fromEntries(Object.entries(put).filter(([name, value]) => !mine(name) && !Object.is(this.values[name], value)));
		this.kept_ = { of: this.keptFor(), values: next };
		this.opened = { ...this.opened, ...put };
		this.put = Object.fromEntries(Object.entries(this.put).filter(([name]) => !(name in next)));
		if (Object.keys(free).length) this.values = { ...this.values, ...free };
		if (settled) this.settledAs = this.asked();
	}
	/** What the form cannot be sent without and does not hold yet, in words. */
	get waiting(): string | null {
		return waitsFor(this.formParams, this.values, this.required);
	}

	/** The fields that hold what the app put there, while nobody has worked in them. */
	private get preselected(): string[] {
		return Object.keys(this.put).filter((name) => !this.edited.has(name) && this.values[name] === this.put[name]);
	}
	/** What the app puts in the form as it opens: a value where the operation has no default, or another than its default. A name to sign with, and what a person said of the source before, are not the app's. */
	private putBy(given: ParamValues): ParamValues {
		const named = (p: ParamDescriptor) => p.name in given || (this.readsSeveral && ['source', 'more'].includes(p.name)) || this.filled.has(p.name) || this.signers.includes(p.name) || p.name in this.carriedOn;
		const by = this.opId === ADD_STEP ? [] : this.params.filter((p) => p.type !== 'boolean' && !named(p) && (p.default === undefined || (p.default !== null && this.opened[p.name] !== p.default)));
		return Object.fromEntries(by.map((p) => [p.name, this.opened[p.name]]).filter(([, value]) => value !== '' && !holdsNothing(value)));
	}
	/** What was typed as a signer's own words, and whose they are. */
	private wordsOf = { by: '', words: '' };
	/** What the last import brought in that is not a source of the event yet. */
	private get justIn(): string[] {
		const held = this.event?.sources.map((each) => each.object) ?? [];
		// what came into the project after them, by another way than this window's own import, is the last there is
		const kinds = objectKinds(this.params.find((p) => p.name === 'source') ?? ({} as ParamDescriptor));
		const last = this.objects.filter((o) => kinds.includes(o.kind) && !(o as ProjectObject & { made_in?: string[] }).made_in?.length).at(-1);
		if (last && !this.app.project.cameIn.includes(last.name)) return [];
		return this.app.project.cameIn.filter((name) => !held.includes(name));
	}
	/** A person worked in a field. */
	edit(name: string): void {
		if (this.opId === SIGN_SERIES && name === 'said') this.wordsOf = { by: String(this.values.by ?? ''), words: String(this.values.said ?? '') };
		// words typed for one signer are not the next one's
		if (this.opId === SIGN_SERIES && name === 'by' && this.wordsOf.by.trim()) this.values = { ...this.values, said: this.values.by === this.wordsOf.by ? this.wordsOf.words : '' };
		if (!this.edited.has(name)) this.edited = new Set([...this.edited, name]);
		const other = SAME_THING[name];
		if (other && this.asKept(other) && !holdsNothing(this.values[name])) {
			const { [other]: _gone, ...values } = this.kept_.values;
			this.kept_ = { ...this.kept_, values };
			this.opened = { ...this.opened, [other]: this.bare[other] };
			this.values = { ...this.values, [other]: this.bare[other] };
		}
		if (name === 'source' && this.opId === ADD_SOURCE) {
			const on = this.carriedOn;
			const mine = Object.keys(this.carried).filter((each) => !this.edited.has(each) && [this.carried[each], this.bare[each]].includes(this.values[each]));
			this.values = { ...this.values, ...Object.fromEntries(mine.map((each) => [each, on[each] ?? this.bare[each]])) };
		}
		if (name === 'specification' && this.opId === SET_TOLERANCE) this.values = { ...this.values, ...Object.fromEntries(Object.keys(BANDS).filter((band) => !this.edited.has(band)).map((band) => [band, NaN])), ...Object.fromEntries(Object.entries(this.standing(String(this.values.specification ?? ''))).filter(([band]) => !this.edited.has(band))) };
	}
	/** The bands of what would be issued, and who chose each. */
	get tolerance(): Stages['tolerance'] {
		return this.openRecord ? this.read.tolerance : [];
	}
	/** The bands a specification stands at, as Set Tolerance states them: one number either way. */
	private standing(specification: string): ParamValues {
		if (this.opId !== SET_TOLERANCE) return {};
		return Object.fromEntries(Object.entries(BANDS).flatMap(([name, band]) => {
			const about = this.read.tolerance.find((each) => each.specification === specification && each.band === band)?.about;
			const either = /^±([\d.]+) dB$/.exec(about ?? '')?.[1];
			return either ? [[name, Number(either)]] : [];
		}));
	}
	get canSetTolerance(): boolean {
		return this.operations.some((o) => o.id === SET_TOLERANCE);
	}
	setTolerance(specification: string): void {
		this.openOp(SET_TOLERANCE, { specification });
	}
	/** Who chose a value of the step done again, as its record says. */
	private choseAgain(name: string): Chosen['by'] | undefined {
		return this.again?.chosen.find((c) => c.key === name)?.by;
	}
	/** The sources ticked are the ones the form opened on, and no person's. */
	get pickedByApp(): boolean {
		return this.readsSeveral && !this.edited.has('source') && (!this.again || this.tickedByApp || this.choseAgain('source') === 'DEFAULT') && this.picked.length > 0 && JSON.stringify(this.picked) === JSON.stringify(this.openedOn);
	}
	private openedOn: string[] = [];
	/** The form shows the values of a step in force, and the app ticked sources beside what that step says it read. */
	private tickedByApp = false;

	/** What makes the form's operation take less time, where the service knows a way. */
	get cheaper(): { said: string; params: ParamValues } | null {
		return this.op?.cheaper ?? null;
	}
	/** The values of the quicker way are not all in the form. */
	get couldBeCheaper(): boolean {
		return Object.entries(this.cheaper?.params ?? {}).some(([name, value]) => this.values[name] !== value);
	}
	takeCheaper(): void {
		if (!this.cheaper) return;
		this.values = { ...this.values, ...this.cheaper.params };
		for (const name of Object.keys(this.cheaper.params)) this.edit(name);
	}

	/** What Add Source can add in the same step as the source picked: the others of its kind, which the class and the origin stated can hold for, that are no source yet and that no step made. */
	get addable(): string[] {
		const source = this.opId === ADD_SOURCE && this.params.some((p) => p.name === 'more') && this.params.find((p) => p.name === 'source');
		const [picked, kind] = [String(this.values.source ?? ''), this.kindOf(this.values.source)];
		if (!source || !kind) return [];
		const held = this.event?.sources.map((each) => each.object) ?? [];
		return optionsFor(source).map((o) => String(o.value)).filter((name) => name !== picked && !held.includes(name) && this.kindOf(name) === kind && !this.isMade(name));
	}
	/** Of those, the ones ticked. */
	get adding(): string[] {
		const ticked = String(this.values.more ?? '').split('\n');
		return this.addable.filter((name) => ticked.includes(name));
	}
	toggleAdding(name: string): void {
		const on = this.adding.includes(name) ? this.adding.filter((each) => each !== name) : [...this.adding, name];
		this.values = { ...this.values, more: this.addable.filter((each) => on.includes(each)).join('\n') };
		this.edit('more');
	}

	/** Add Source is open and the project has no object it takes. */
	get nothingToAdd(): boolean {
		const source = this.opId === ADD_SOURCE && this.params.find((p) => p.name === 'source');
		return !!source && !optionsFor(source).length;
	}

	/** The most channels a time history among the event's sources has; 0 with none. */
	channels(event: LifeEvent): number {
		return Math.max(0, ...event.sources.map((s) => this.objects.find((o) => o.name === s.object && o.kind === 'time_history')?.records ?? 0));
	}

	/** What Issue Revision would issue as its form stands: the one picked, or the only one the derivation ends in, and what it ends in. Null for any other form. */
	get willIssue(): { picked: Product | null; ends: Product[]; byChoice: boolean } | null {
		if (this.opId !== ISSUE || this.issuedAlready) return null;
		const made = products(this.steps, (name) => ISSUED_KINDS.has(this.objects.find((o) => o.name === name)?.kind ?? ''), this.stale);
		const ends = made.filter((each) => !each.after.length);
		const named = String(this.values.specification ?? '');
		return { picked: named ? (made.find((each) => each.name === named) ?? { name: named, step: '', after: [] }) : ends.length === 1 ? ends[0] : null, ends, byChoice: this.values.earlier === true };
	}

	/** The issue form open on a derivation that is issued: what to do instead, for it would be refused. */
	get issuedAlready(): string | null {
		const revision = this.record?.derives?.revision;
		return this.opId === ISSUE && revision ? `${this.record!.name} is already issued, as revision ${revision}. To issue a change, start the next revision at Sources.` : null;
	}

	/** Everything that blocks the issue, at the stage that issues: the count beside the list of findings is of the same ones. */
	get blockers(): Finding[] {
		return this.stages[this.stage]?.operations.includes(ISSUE) ? this.allFindings.filter((f) => f.matters === 'Blocks issue') : [];
	}

	/** Every stale step, with what it rests on, by its number. */
	get stale(): Map<string, Stale> {
		return new Map(this.allFindings.flatMap((f) => staleOf(f) ?? (bringsUp(f) ? f.steps.map((step) => ({ step, rests: [] })) : outOfDate(f) ? [{ step: outOfDate(f), rests: [] }] : [])).map((each) => [each.step, each]));
	}

	/** Two channels of one name the last run was refused for, where a record of them can be renamed here. */
	get toRename(): { object: string; records: string[]; dof: string } | null {
		const found = this.runError ? sameNamed(this.runError) : null;
		return found && this.objects.some((o) => o.name === found.object) && this.app.catalog?.operations.some((o) => o.id === RENAME) ? found : null;
	}

	/** The form left to rename a channel, gone back to once it is renamed. */
	private left = $state.raw<{ op: string; values: ParamValues; picked: string[]; again: Step | null; held: ReadonlySet<string>; name: string } | null>(null);
	/** Said over the form that was gone back to. */
	renamed = $state('');

	/** The title of the form a rename goes back to; '' when none was left. */
	get leftFor(): string {
		return this.opId === RENAME ? (this.left?.name ?? '') : '';
	}

	/**
	 * Open Rename DOF on one record of those that have one name: of the source a step's product was
	 * made from, where they have the same records, as doing that step again would bring the old name back.
	 */
	openRename(object: string, record: string, dof: string): void {
		const op = this.op;
		if (!op) return;
		const from = this.read.became.find((b) => b.object === object && b.of !== object);
		const count = (name: string) => this.objects.find((o) => o.name === name)?.records;
		const source = from && count(from.of) === count(object) ? from : null;
		const left = { op: op.id, values: this.values, picked: this.picked, again: this.again, held: this.held, name: op.title };
		this.openOp(RENAME, { source: source?.of ?? object, source_records: record, old: dof });
		this.left = left;
		this.madeUnder = source ? { object, step: source.step } : null;
	}
	/** What a step made of the source being renamed, under its old name. */
	private madeUnder: { object: string; step: number } | null = null;

	/** Back to the form that was left, as it was left. */
	backToForm(): void {
		const left = this.left;
		if (!left) return;
		this.openOp(left.op);
		[this.again, this.picked, this.held] = [left.again, left.picked, new Set([...left.held, ...Object.keys(left.values)])];
		this.values = { ...this.values, ...left.values };
	}

	/** Said over the form that records work done elsewhere. */
	get byHand(): string | null {
		return this.opId !== ADD_STEP ? null : this.op?.params.some((p) => p.name === 'run') ? BY_HAND_OR_RUN : BY_HAND;
	}

	/** Said beside a form that would be recorded in a derivation, and will not be. */
	get unrecorded(): string | null {
		if (!this.op?.params.some(asksWhere) || this.openRecord) return null;
		return this.record
			? `${this.record.name} is issued and takes no more steps. This runs on its own and is not recorded; start the next revision at Sources to record it.`
			: 'No derivation is started for this event. This runs on its own and is not recorded; start one at Sources to record it.';
	}

	// ---- where it is ------------------------------------------------------------------------

	pickEnvironment(name: string): void {
		this.stash();
		if (name !== this.environment?.name) {
			this.planned = [];
			this.app.project.clearSelection();
		}
		this.environmentName = name;
		this.pickEvent(null);
	}

	pickEvent(name: string | null): void {
		this.stash();
		const was = this.record?.name;
		const at = this.event?.name;
		this.eventName = name;
		this.recordName = null;
		this.result = null;
		// an object of the event left, drawn beside this one, would be read as this one's
		if (name !== null && this.event?.name !== at) this.app.project.clearSelection();
		if (name === null || this.event?.name !== at || this.record?.name !== was) this.unread();
		this.closeFlow();
		this.opId = null;
	}

	/** Open the form a finding names, filled in, at its stage: nothing runs until the person applies it. */
	openNamed(named: Opening): void {
		const at = this.stages.findIndex((each) => each.operations.includes(named.operation));
		if (at >= 0) this.pickStage(at);
		const { derivation: _here, ...given } = named.params;
		this.openOp(named.operation, given as ParamValues);
		// the finding's values are the program's until a person works in them
		this.put = { ...this.put, ...Object.fromEntries(Object.entries(given as ParamValues).filter(([, value]) => typeof value !== 'boolean' && value !== '' && !holdsNothing(value))) };
	}
	/** Open the form a suggestion points to, with what this one holds under the same names: nothing typed here is typed again. */
	openSeen(): void {
		const to = this.app.catalog?.operations.find((o) => o.id === this.offersSee);
		if (!to) return;
		const [values, put, edited] = [{ ...this.values, ...(this.readsSeveral ? this.sourcesRead() : {}) }, this.put, this.edited];
		const given = Object.fromEntries(to.params.filter((p) => !this.filled.has(p.name) && p.name in values && values[p.name] !== '' && !holdsNothing(values[p.name])).map((p) => [p.name, values[p.name]]));
		this.openOp(to.id, given);
		this.edited = new Set([...edited].filter((name) => name in given));
		this.put = { ...this.put, ...Object.fromEntries(Object.entries(put).filter(([name]) => name in given)) };
	}
	/** The other derivation a finding here is of: it made what a step read, and something is open in it. */
	derivationOf(finding: Finding): string | null {
		return this.objects.find((o) => o.derives && o.name !== this.record?.name && (finding.said.startsWith(`${o.name}, which made `) || finding.said.startsWith(`${o.name}: `)))?.name ?? null;
	}
	/** Go to a derivation, of whichever environment and event. */
	openDerivation(name: string): void {
		const derives = this.objects.find((o) => o.name === name)?.derives;
		if (!derives) return;
		if (derives.environment !== this.environment?.name) this.pickEnvironment(derives.environment);
		if (derives.event !== this.event?.name) this.pickEvent(derives.event);
		this.pickRecord(name);
		this.toOpen = name;
	}
	/** The derivation gone to for what is open in it, until it is read: its first finding says at which stage. */
	private toOpen: string | null = null;

	pickRecord(name: string): void {
		this.stash();
		const was = this.record?.name;
		this.recordName = name;
		this.result = null;
		if (name !== was) this.unread();
		this.closeFlow();
		this.opId = null;
	}

	/** What was read is of what was on show before: none of it stands, or can be pressed, for what is now. */
	private unread(): void {
		this.read = NOTHING;
		this.readOf = null;
		this.stagesError = null;
		this.accepting = null;
		this.runError = null;
		this.removing = null;
		this.withdrawing = null;
		this.lineForm = null;
		this.sheetLines = this.linesOf = null;
		this.linesError = null;
		this.notDone = null;
		this.findingError = null;
		this.sheetError = null;
		this.settledSaid = '';
		this.renamed = '';
	}

	/** The selection that was on show when another stage was picked: it stays selected, and is not drawn over what the stage shows. */
	private putAway = $state('');
	private get selectedNow(): string {
		const { objects, records } = this.app.project.selection;
		return objects.length ? JSON.stringify([objects, records]) : '';
	}
	get selectionAway(): boolean {
		return !!this.putAway && this.putAway === this.selectedNow;
	}

	pickStage(index: number): void {
		// what was run at another stage is not this one's
		if (index !== this.stage) {
			this.result = null;
			this.putAway = this.selectedNow;
		}
		this.stash();
		this.stage = index;
		this.opId = null;
		const left = this.leftAt.get(this.place(String(index)));
		if (left && this.operations.some((o) => o.id === left)) this.openOp(left);
		else this.openFirst();
	}

	/** Where a form is: the event, its derivation, and the form itself. */
	private place(form: string): string {
		return JSON.stringify([this.environment?.name, this.event?.name, this.record?.name, form]);
	}

	/** Keep what was typed in the form being left, for when it is opened again. */
	private stash(): void {
		const op = this.op;
		if (!op || this.reading) return;
		const [at, stage] = [this.place(op.id), this.place(String(this.stage))];
		if (this.asked() === this.settledAs) {
			if (this.leftAt.get(stage) === op.id) this.leftAt.delete(stage);
			return;
		}
		this.drafts.set(at, { op: op.id, values: Object.fromEntries(Object.entries(this.values).filter(([name, value]) => (value !== this.opened[name] || this.held.has(name) || this.edited.has(name)) && !Number.isNaN(value))), picked: this.picked, again: this.again, inUse: this.inUse, held: this.held, newer: this.newer, put: this.put, edited: this.edited });
		this.leftAt.set(stage, op.id);
	}

	/** Forget what was typed in the form on show. */
	private forget(): void {
		if (!this.op) return;
		this.drafts.delete(this.place(this.op.id));
		this.leftAt.delete(this.place(String(this.stage)));
	}

	/** Put what was typed in the form when it was left back in it. */
	private restore(): void {
		const left = this.op && this.drafts.get(this.place(this.op.id));
		if (!left) return;
		[this.again, this.inUse, this.held, this.newer] = [left.again, left.inUse, left.held, left.newer];
		this.values = { ...this.values, ...left.values };
		this.edited = left.edited;
		this.putAsBefore(Object.keys(left.values), left.put);
		if (this.readsSeveral) this.picked = left.picked.filter((name) => this.readable.some((s) => s.object === name));
		this.restored = true;
	}

	/** The fields whose values were kept hold what the app put there before, or a person's value. */
	private putAsBefore(kept: string[], before: ParamValues): void {
		const others = Object.entries(this.put).filter(([name]) => !kept.includes(name));
		this.put = Object.fromEntries([...others, ...Object.entries(before).filter(([name]) => kept.includes(name))]);
	}

	/** A source clicked: it is selected in the project, which shows it as Analysis does. */
	showObject(name: string): void {
		this.result = null;
		this.putAway = '';
		this.app.project.clickObject(name, this.objects.map((o) => o.name));
	}

	/** Read the object selected as a matrix, where it holds every pair of its channels, or else what is selected as flat curves. */
	/** What was run and named nothing new: its step was done again in place, and the record says what that made. */
	private ranOn: { op: string; read: string[] } | null = null;
	private drawAgain(): void {
		const ran = this.ranOn;
		if (!ran || !this.result) return;
		this.ranOn = null;
		const step = this.steps.findLast((each) => each.operation === ran.op && ran.read.every((name) => each.reads.includes(name)));
		this.madeAll = (step?.makes ?? []).filter((name) => this.objects.some((o) => o.name === name && this.isMatrix(o)));
		void this.drawMade(this.madeAll[0]);
	}
	private isMatrix(object: ProjectObject): boolean {
		const n = Math.sqrt(object.records ?? 0);
		return n >= 2 && Number.isInteger(n) && MATRICES.has(object.kind);
	}
	/** Read the matrix a run made, to draw it with the result: the result stands without it where it cannot be read. */
	async drawMade(name: string | undefined): Promise<void> {
		const of = this.result;
		if (!name || !of) return;
		try {
			const held = await askMatrix((method, params) => this.app.analysis.request(method, params), name);
			if (held && this.result === of) this.made = { name, held };
		} catch {
			// it is still drawn when it is picked
		}
	}

	async readSelected(): Promise<void> {
		const seq = ++this.matrixSeq;
		const { objects, records } = this.app.project.selection;
		const object = objects.length === 1 && !records[objects[0]]?.length ? this.objects.find((o) => o.name === objects[0]) : undefined;
		if (!object || !this.isMatrix(object)) {
			this.matrix = null;
			this.matrixRead = null;
			await this.readFlat(seq);
			return;
		}
		this.flat = null;
		if (this.matrix?.name !== object.name) this.matrixRead = { name: object.name, state: 'reading' };
		try {
			const held = await askMatrix((method, params) => this.app.analysis.request(method, params), object.name);
			if (seq !== this.matrixSeq) return;
			this.matrix = held && { name: object.name, held };
			this.matrixRead = held && { name: object.name, state: 'done' };
		} catch {
			// the selection is still drawn as Analysis draws it
			if (seq !== this.matrixSeq) return;
			this.matrix = null;
			this.matrixRead = { name: object.name, state: 'failed' };
		}
	}

	private async readFlat(seq: number): Promise<void> {
		const { objects, records } = this.app.project.selection;
		const picked = this.objects.filter((o) => objects.includes(o.name));
		const curves = picked.reduce((n, o) => n + (records[o.name]?.length || (o.records ?? 0)), 0);
		if (!curves || curves > FLAT_CURVES || !picked.every((o) => CURVES.has(o.kind))) {
			this.flat = null;
			return;
		}
		const { component, limits } = this.app.analyze.prefs;
		try {
			const shown = await this.app.analysis.request<Shown>('project.show', { objects, records, prefs: { flat: true, component, limits } });
			if (seq === this.matrixSeq) this.flat = shown.views;
		} catch {
			if (seq === this.matrixSeq) this.flat = null;
		}
	}

	/**
	 * What the source a curve is of is: named at the front of the curve's name where a plot is of
	 * several, else the plot's title when it is of one, else the one source `of` names. Null for what
	 * no source of the event became.
	 */
	markOf(series: Pick<Series, 'name'>, of: string[] = [], title = ''): SourceMark | null {
		const sources = this.event?.sources ?? [];
		const known = [...this.read.became, ...sources.map((s) => ({ object: s.object, of: s.object }))];
		// the longest name first: one object's name can begin another's
		const named = known.filter((b) => series.name === b.object || series.name.startsWith(`${b.object}, `) || series.name.startsWith(`${b.object}: `)).sort((a, b) => b.object.length - a.object.length)[0];
		const found = named ?? known.find((b) => b.object === title) ?? (of.length === 1 ? known.find((b) => b.object === of[0]) : undefined);
		const source = found && sources.find((s) => s.object === found.of);
		return source ? { class: source.class, simulated: source.label === 'SIM', ...(source.reached_short ? { reached: source.reached_short } : {}), ...(source.tag ? { tag: source.tag } : {}) } : null;
	}

	/** Ask where the derivation stands; dropped when a later question overtakes it. */
	async refresh(): Promise<void> {
		const seq = ++this.stagesSeq;
		const project = this.app.project.summary;
		if (!project) return;
		const another = this.inProject !== this.app.project.replaced;
		// the names picked in the project before are not this one's, though it has some that are the same
		if (another && this.at) [this.environmentName, this.eventName, this.recordName] = [null, null, null];
		// what would run was listed for the project as it was, and is another list now
		if (this.flow?.preview && this.flowOf !== project) this.closeFlow();
		const [life, event, record] = [this.environment, this.event, this.record];
		const at = this.here;
		if (another) {
			this.inProject = this.app.project.replaced;
			if (this.at) {
				this.stage = 0;
				this.closeFlow();
				this.heard = null;
				this.unread();
			}
			// its result and what was typed in its forms are not the next project's, whatever the names
			this.drafts.clear();
			this.leftAt.clear();
			this.kept_ = { of: '', values: {} };
			this.carried = {};
			this.result = null;
			this.opId = null;
			if (this.at) [this.read, this.superseded] = [NOTHING, []];
		}
		// a form opened at another event, or in a project since closed, is not this one's
		if (at !== this.at) {
			// one opened here before the stages were read is
			if (this.formAt !== at) this.opId = null;
			if (this.at) [this.read, this.superseded] = [NOTHING, []];
		}
		this.at = at;
		if (!life || !event) {
			// an empty project in place of the one it was of: its last answer went with it
			if (!this.objects.length) this.result = null;
			this.read = NOTHING;
			this.planned = [];
			this.readOf = project;
			this.stagesError = null;
			this.openFirst();
			return;
		}
		const params: ParamValues = record ? { derivation: record.name } : { environment: life.name, event: event.name };
		try {
			const ask = (op: string, given: ParamValues) => this.app.analysis.request<OpResult>('op.run', { op, params: given });
			const [res, found, plan] = await Promise.all([ask('project.derivation_stages', params), record ? ask('project.open_findings', { derivation: record.name }) : null, ask('project.plan_specifications', { environment: life.name })]);
			if (seq !== this.stagesSeq) return;
			const read = readStages(res.views, new Set(this.objects.map((o) => o.name)));
			this.read = found ? { ...read, findings: readFindings(found.views) } : read;
			this.superseded = found ? readSuperseded(found.views) : [];
			this.planned = readPlan(plan.views);
			this.readOf = project;
			if (!this.read.findings.some((f) => f.id === this.accepting)) this.accepting = null;
			this.stagesError = null;
			this.listed = {};
			this.asInForce();
			this.drawAgain();
			this.offerRun();
			if (this.toOpen === this.record?.name) {
				const first = this.allFindings.find((f) => f.matters === 'Blocks issue') ?? this.allFindings[0];
				const at = this.stages.findIndex((each) => each.name === first?.stage);
				if (at >= 0 && at !== this.stage) this.pickStage(at);
			}
			this.toOpen = null;
			this.openFirst();
			this.readKept();
		} catch (err) {
			if (seq !== this.stagesSeq) return;
			this.stagesError = faultSaid(err, 'Where the derivation stands could not be read, for a fault inside the program. What is shown of the record is from before the last change, which Undo takes back. The log of the analysis service has the details.');
			// what was run is not shown as done beside a record that does not show it
			this.result = null;
			this.readOf = project;
		}
	}

	// ---- the form ---------------------------------------------------------------------------

	/** The derivation's data was reduced to matrices of its channels, as the step's choice of spectrum says. */
	private get hasMatrix(): boolean {
		return this.steps.some((step) => step.chosen.some((each) => each.param === 'Spectrum' && /matri/i.test(String(each.value))));
	}
	/** What the stage opens on: of matrices, the operation that asks which events are combined, until it was run. */
	get opensOn(): string {
		const taking = this.hasMatrix ? this.operations.find((o) => o.params.some((p) => p.name === 'combine_events')) : undefined;
		return taking && !this.steps.some((step) => step.again === taking.id || step.operation === taking.title) ? taking.id : (this.stages[this.stage]?.opensOn ?? '');
	}

	/** With no form open, the operation the derivation needs next at the stage, or else its first; at Sources, what the event lacks. */
	private openFirst(): void {
		const offered = this.operations;
		const needed = this.opensOn;
		// a form the stage opened by itself, with nothing typed, follows what is needed next
		const moved = this.byStage && !!needed && needed !== this.opId && (this.inUse ? this.asked() === this.settledAs : this.formParams.every((p) => this.values[p.name] === this.opened[p.name]));
		if (this.op && (offered.some((o) => o.id === this.opId) || (this.left && this.opId === RENAME)) && !moved) {
			this.keepForm();
			return;
		}
		const wanted = !this.event ? null : this.stage > 0 ? needed : !this.event.sources.length || this.records.length || this.moreToAdd ? ADD_SOURCE : START;
		const op = offered.find((o) => o.id === wanted) ?? offered[0];
		if (op) this.openOp(op.id);
		else this.opId = null;
		this.byStage = !!op;
	}

	/** A source was just added, and the project has another of its kind that is none yet. */
	private get moreToAdd(): boolean {
		if (!this.justAdded) return false;
		const held = new Set([...(this.event?.sources ?? []).map((each) => each.object), ...this.read.became.map((each) => each.object)]);
		const of = (name: string) => this.objects.find((o) => o.name === name)?.kind;
		const kinds = new Set((this.event?.sources ?? []).map((each) => of(each.object)));
		return this.objects.some((o) => !held.has(o.name) && kinds.has(o.kind) && !this.isMade(o.name));
	}
	private isMade(name: string): boolean {
		return this.steps.some((each) => each.makes.includes(name));
	}

	openOp(id: string, given: ParamValues = {}): void {
		this.stash();
		this.opId = id;
		this.formAt = this.here;
		this.byStage = false;
		this.tried = false;
		this.runError = null;
		this.awaitingRun = null;
		this.left = null;
		this.renamed = '';
		this.restored = false;
		this.knowing = false;
		this.open(given);
		if (!Object.keys(given).length) {
			this.openInUse();
			this.restore();
		}
		if (id === START) void this.readFollowed();
	}

	/** Open the form that starts the next revision, on the one issued last: a person asked for that by name. */
	startNext(): void {
		this.openAtSources(START);
	}
	/** An operation of the first stage, from the environment's own buttons. */
	openAtSources(id: string, given: ParamValues = id === START && this.issuedRecords.length ? { revises: this.issuedRecords[0].name } : {}): void {
		this.stage = 0;
		this.openOp(id, given);
	}

	/**
	 * A form whose operation was run in the open derivation shows the values in use there, those of its
	 * last step, and not the defaults: but where it opens on nothing that step read, which is another
	 * piece of work. What was made since of a source the step did not read is ticked with the rest.
	 */
	private openInUse(): void {
		const step = this.openRecord && this.opId !== ADD_STEP && this.opId !== APPLY_ACTION && this.op?.params.some(asksWhere) ? this.steps.findLast((each) => each.again === this.opId && each.stage === this.stages[this.stage]?.name) : undefined;
		if (!step || !this.redoable(step.number)) return;
		const opens = this.readsSeveral ? this.picked : [String(this.values.source ?? '')].filter(Boolean);
		const rests = new Map((this.stale.get(step.number)?.rests ?? []).map((each) => [each.on, each.now]));
		const read = new Set(step.reads.flatMap((name) => [name, rests.get(name) ?? name]));
		if (opens.length && !opens.some((name) => read.has(name))) return;
		this.fillFrom(step);
		// a check is of what would be issued, and not of what an earlier revision ended in
		const ends = this.opId === CHECK ? this.toIssue.map((each) => each.specification) : [];
		if (ends.length && !ends.includes(String(this.values.specification ?? ''))) {
			this.values = { ...this.values, specification: ends.at(-1)! };
			this.settledAs = this.asked();
		}
		// where the step does not say what it read, or none of it is there to read, the form keeps what it opens on
		if (this.readsSeveral && !this.picked.length) {
			this.picked = this.openedOn = opens;
			this.tickedByApp = true;
			this.settledAs = this.asked();
		}
		const since = opens.filter((name) => !read.has(name) && (this.read.became.find((each) => each.object === name)?.step ?? 0) > Number(step.number));
		if (this.readsSeveral && since.length) {
			this.picked = this.openedOn = [...this.picked, ...since];
			this.tickedByApp = true;
			this.settledAs = this.asked();
		}
		this.inUse = true;
	}

	private open(given: ParamValues = {}): void {
		this.inUse = false;
		this.offers = null;
		this.suggested = {};
		this.again = null;
		this.held = new Set();
		this.newer = new Map();
		const fill: ParamValues = {};
		// a number of the same name (which marked event of a record) is not where the workspace is
		const names = new Set(this.params.filter((p) => p.type !== 'number' && p.type !== 'integer').map((p) => p.name));
		const put = (name: string, value: string | undefined) => {
			if (names.has(name) && value) fill[name] = value;
		};
		put('environment', this.environment?.name);
		// the event an Add Event names is a new one
		if (this.opId !== ADD_EVENT) put('event', this.event?.name);
		const step = this.op?.params.some(asksWhere);
		put('derivation', (step ? this.openRecord : this.record)?.name);
		put('stage', this.stageValue());
		this.filled = new Set(Object.keys(fill));

		this.picked = this.openedOn = this.readsSeveral ? this.usual() : [];
		this.builtFor = this.record?.name ?? '';
		// the empty objects Add Step has for none are no lines
		this.bare = { ...this.blank(), ...(this.opId === ADD_STEP ? { params: '', chosen: '' } : {}), ...fill };
		// what was read as kept for this form stays in it when the project changes under it
		if (this.kept_.of !== this.keptFor()) this.kept_ = { of: '', values: {} };
		const kept = Object.fromEntries(Object.entries(this.kept_.values).map(([name, each]) => [name, each.value]));
		this.opened = { ...this.bare, ...kept };
		// what it is opened with is kept like a typed value when the project changes under it
		this.values = { ...this.opened, ...this.standing(String(given.specification ?? this.opened.specification ?? '')), ...given };
		this.values = { ...this.values, ...this.carriedOn, ...given };
		this.edited = new Set();
		this.put = Object.fromEntries(Object.entries(this.putBy(given)).filter(([name]) => !(name in kept)));
		this.settledAs = this.asked();
	}

	/**
	 * The sources read unless a person says otherwise: what was measured, each as the last step that
	 * worked on it left it. A model's or a table's is added by hand. The service names them where
	 * it knows which belong together; the rest is for one that does not.
	 */
	private usual(): string[] {
		const named = this.read.opensWith[this.opId ?? ''];
		if (named) return named.filter((name) => this.readable.some((s) => s.object === name));
		const step = (name: string) => this.read.became.find((b) => b.object === name)?.step ?? 0;
		const root = (name: string) => this.read.became.find((b) => b.object === name)?.of ?? name;
		const measured = this.readable.filter((s) => s.class === 'field' || s.class === 'lab').map((s) => s.object);
		return measured.filter((name) => !measured.some((other) => root(other) === root(name) && step(other) > step(name)));
	}

	/** Every field as the form opens: its default, what the event says, or for a choice with no default, nothing. */
	private blank(): ParamValues {
		const out = defaultValues(this.params);
		const sources = this.event?.sources.map((s) => s.object) ?? [];
		// what the open derivation would issue comes first, the last made of it before the rest: a later step may stand on what an earlier revision issued
		const [own, read] = this.ofItself();
		const made = [...this.toIssue.map((each) => each.specification).reverse(), ...this.unreadBeside(read), ...this.steps.toReversed().flatMap((s) => s.makes), ...read].filter((name) => !own.has(name));
		// up to Combine an operation reads the sources; past it, what the last step made, but for one
		// that reads a record, which is a source at any stage
		const past = this.stage > this.stages.findIndex((s) => s.name === 'Combine');
		for (const p of this.params) {
			// a number the operation has no default for is a person's to type: one filled in would be recorded as theirs
			if ((p.type === 'number' || p.type === 'integer') && p.default === undefined) delete out[p.name];
			if (p.type !== 'enum' || p.default !== undefined) continue;
			const options = optionsFor(p).map((o) => o.value);
			const first = (names: string[]) => names.find((name) => options.includes(name));
			if (!p.options_from) out[p.name] = '';
			// which object is a source is a person's to say, but for one that has just come in while the event gathers its sources: any other may be of another event
			else if (this.opId === ADD_SOURCE && p.name === 'source') out[p.name] = (this.record && this.steps.length ? undefined : first(this.justIn)) ?? '';
			else if (p.name === 'source' || p.name === 'data') out[p.name] = (past && !objectKinds(p).includes('time_history') ? first([...made, ...sources]) : first([...this.usual(), ...made, ...sources])) ?? '';
			else if (p.issued) out[p.name] = first([...(this.planned.find((each) => each.event === this.event?.name)?.issued ?? []).map((each) => each.object)].reverse()) ?? '';
			// one made for another event is no start for this one: where this derivation made none, a person picks
			else out[p.name] = first(made) ?? '';
		}
		for (const name of this.signers) out[name] = this.app.person.name ?? '';
		// what issuing opens with, as the service says it
		if (this.opId === ISSUE) for (const [name, each] of Object.entries(this.read.asks)) if (typeof out[name] === 'string' && each.opens) out[name] = each.opens;
		// a next revision follows the last one issued
		if (this.opId === START && this.issuedRecords.length) out.revises = this.issuedRecords[0].name;
		return out;
	}

	/**
	 * What the operation of the form made in this derivation, with all that was made of that: to open on
	 * one would do its work twice, a margin on a margin. And what it read, the last first. An object it
	 * left under its own name, with a time stated on it say, is as good to open on as before.
	 */
	private ofItself(): [Set<string>, string[]] {
		const mine = this.steps.filter((step) => this.opId && [step.operation, step.again].includes(this.opId));
		const own = new Set(mine.flatMap((step) => step.makes.filter((name) => !step.reads.includes(name))));
		// a step made again can stand after what was made of it
		for (let size = -1; own.size !== size; ) {
			size = own.size;
			for (const step of this.steps) if (step.reads.some((name) => own.has(name))) for (const name of step.makes) own.add(name);
		}
		return [own, mine.flatMap((step) => step.reads).reverse()];
	}

	/** What one step made beside the object this operation read last, and it has not read: three spectra are banded one after another, in their order. */
	private unreadBeside(read: string[]): string[] {
		const step = this.steps.findLast((each) => each.makes.includes(read[0]));
		return (step?.makes ?? []).filter((name) => !read.includes(name));
	}

	private stageValue(): string | undefined {
		const label = this.stages[this.stage]?.name;
		const options = this.op?.params.find((p) => p.name === 'stage')?.options ?? [];
		return options.find((o) => o.label === label)?.value as string | undefined;
	}

	/** The project changed under an open form: what was typed stays, and an object that is gone does not. */
	private keepForm(): void {
		// one that only shows what is in use shows what is in use now
		if (this.inUse && !this.edited.size && this.asked() === this.settledAs) {
			this.open();
			this.openInUse();
			return;
		}
		const typed = Object.fromEntries(this.formParams.filter((p) => this.held.has(p.name) || ((this.values[p.name] !== this.opened[p.name] || this.edited.has(p.name)) && !validate(p, this.values[p.name], true))).map((p) => [p.name, this.values[p.name]]));
		const [picked, suggested, again, held, newer, offers, ran, builtFor, inUse] = [this.picked, this.suggested, this.again, this.held, this.newer, this.offers, this.asked() === this.settledAs, this.builtFor, this.inUse];
		const [put, edited, byApp] = [this.put, this.edited, this.pickedByApp];
		const opened = JSON.stringify(picked) === JSON.stringify(this.openedOn) && !edited.has('source');
		this.open();
		// a form with something typed for one derivation is not another's, though that is the one open now
		if (builtFor && Object.keys(typed).length) this.builtFor = builtFor;
		[this.suggested, this.again, this.held, this.newer, this.offers, this.inUse] = [suggested, again, held, newer, offers, inUse];
		this.values = { ...this.values, ...typed };
		this.edited = edited;
		this.putAsBefore(Object.keys(typed), put);
		// a form only opened reads what its sources have become since; one applied keeps what it was run on
		if (this.readsSeveral && !(opened && !again && !(ran && held.size))) this.picked = picked.filter((name) => this.readable.some((s) => s.object === name));
		if (byApp) this.openedOn = this.picked;
		if (ran) this.settledAs = this.asked();
	}

	/** The display system changed: what was typed is the same amount in the new units, and what was not is the default in them. */
	unitsChanged(ratio: number | null, ratios: Record<string, number>): void {
		const op = this.op;
		// what was typed in a form that is not on show is the same amount too
		for (const [at, draft] of this.drafts) {
			const params = this.app.catalog?.operations.find((o) => o.id === draft.op)?.params ?? [];
			this.drafts.set(at, { ...draft, values: rescaledQuantities(params, ratio === null ? draft.values : rescaled(params, draft.values, ratio), ratios) });
		}
		// what the service says of the derivation is said in the new units; an answer that only previewed is
		// asked for again, and one that was applied stays as it was answered, and says its units
		void this.refresh();
		if (!op) return;
		const previewed = !this.running && this.previewedAs !== '' && this.previewedAs === this.asked() && this.result?.title === `${op.title}, preview`;
		this.heard = null;
		this.offers = null;
		const typed = Object.keys(this.values).filter((name) => this.held.has(name) || this.edited.has(name) || this.values[name] !== this.opened[name]);
		const was = { ...this.values };
		let next = { ...was };
		if (ratio !== null) next = rescaled(op.params, next, ratio);
		next = rescaledQuantities(op.params, next, ratios);
		const [picked, openedOn, again, held, newer, put, edited, inUse] = [this.picked, this.openedOn, this.again, this.held, this.newer, this.put, this.edited, this.inUse];
		// they were read in the former units, and are read again
		this.kept_ = { of: '', values: {} };
		this.open();
		[this.picked, this.openedOn, this.again, this.held, this.newer, this.edited, this.inUse] = [picked, openedOn, again, held, newer, edited, inUse];
		this.putAsBefore(typed, Object.fromEntries(Object.keys(put).filter((name) => typed.includes(name) && put[name] === was[name]).map((name) => [name, next[name]])));
		this.values = { ...this.values, ...Object.fromEntries(typed.map((name) => [name, next[name]])) };
		if (previewed) void this.run(true);
	}

	reset(): void {
		this.tried = false;
		this.restored = false;
		this.runError = null;
		this.forget();
		this.open();
	}

	togglePicked(name: string): void {
		const on = this.picked.includes(name) ? this.picked.filter((n) => n !== name) : [...this.picked, name];
		// in the event's order, whichever was ticked first
		this.picked = this.readable.map((s) => s.object).filter((n) => on.includes(n));
		this.edit('source');
	}

	/** The workspace left: a file still being chosen for From a Run is not waited on. */
	leave(): void {
		this.awaitingRun = null;
	}

	// ---- the findings -------------------------------------------------------------------------

	/** What Apply Action takes for a finding of a screened record, by the value its form sends. */
	actionsFor(finding: Finding): { value: string; label: string }[] {
		const options = this.app.catalog?.operations.find((o) => o.id === APPLY_ACTION)?.params.find((p) => p.name === 'action')?.options ?? [];
		return finding.actions.flatMap((label) => options.filter((o) => o.label === label).map((o) => ({ value: String(o.value), label })));
	}

	/** The step a finding is of, when its operation can be run again at its stage. */
	stepOf(finding: Finding): Step | null {
		return this.redoable(stepNumber(finding));
	}

	/** The field of its step that clears a finding: the one the service names, or, where it names none, the one its advice quotes ("... under "Written at DOF""). */
	fieldOf(finding: Finding): { name: string; label: string } | null {
		const named = finding.field;
		const quoted = named ? undefined : /^Do the step again\b.* under "([^"]+)"/i.exec(finding.action)?.[1];
		const step = named || quoted ? this.stepOf(finding) : null;
		if (!step || (named && step.again !== named.operation)) return null;
		const field = this.app.catalog?.operations.find((o) => o.id === step.again)?.params.find((p) => (named ? p.name === named.param : p.label === quoted || /^(,| \()/.test(p.label.slice(quoted!.length)) && p.label.startsWith(quoted!)));
		return field ? { name: field.name, label: field.label.split(/, | \(/)[0] } : null;
	}

	/** The step of a number, when its operation can be run again at its stage. */
	private redoable(number: string): Step | null {
		const step = this.steps.find((s) => s.number === number);
		return step && this.stages.some((s) => s.name === step.stage && (s.operations.includes(step.again) || step.again === ADD_STEP)) ? step : null;
	}

	/** Every step of a finding that names several, and whether each can be run again. */
	stepsOf(finding: Finding): { number: string; step: Step | null; again: boolean }[] {
		return finding.steps.map((number) => ({ number, step: this.steps.find((s) => s.number === number) ?? null, again: !!this.redoable(number) }));
	}

	/** Whether a step can be done again from the record: it is open, and the step's operation is offered at its stage. */
	canDoAgain(number: string): boolean {
		return !!this.openRecord && !!this.redoable(number);
	}

	/** Open the form of a step a finding is of, to do it again: the one it was found by, or another it names. */
	doAgain(finding: Finding, number = stepNumber(finding)): void {
		this.doStepAgain(number, staleOf(finding));
	}

	/** Open the form of a step on the values it was run with, to do it again. */
	doStepAgain(number: string, stale: Stale | null = null): void {
		const step = this.redoable(number);
		if (!step) return;
		this.stash();
		this.stage = this.stages.findIndex((s) => s.name === step.stage);
		this.openOp(step.again);
		this.restored = false;
		this.open();
		this.again = step;
		if (step.again === ADD_STEP) {
			// what was recorded by hand is run now, with the values it says
			const params = JSON.stringify(Object.fromEntries(step.chosen.map((c) => [c.key || c.param, this.spoken(step, c)])));
			this.values = { ...this.values, operation: step.operation, params, reads: step.reads.join('\n'), produced: '', run: true };
			return;
		}
		this.fillFrom(step, stale);
	}

	/** Put the values a step was run with in the form of its operation, and what it read as that is called now. */
	private fillFrom(step: Step, stale: Stale | null = null): void {
		this.again = step;
		this.tickedByApp = false;
		const was = this.recall();
		// what it read and a later step has made again is read as it is now
		const rests = (stale?.step === step.number ? stale : this.stale.get(step.number))?.rests ?? [];
		this.newer = new Map([...this.read.readsNow.filter((each) => each.step === step.number), ...rests].map((each) => [each.on, each.now]));
		for (const [name, value] of Object.entries(was)) if (typeof value === 'string') was[name] = this.asNow(value);
		this.held = new Set(Object.keys(was));
		this.values = { ...this.values, ...Object.fromEntries(Object.entries(was).filter(([name]) => !this.filled.has(name) && !EACH_TIME[step.again]?.includes(name))) };
		// what the step was run with that nobody had chosen is still nobody's choice
		this.put = Object.fromEntries(Object.entries(was).filter(([name, value]) => this.choseAgain(name) === 'DEFAULT' && value !== '' && this.params.some((p) => p.name === name && (p.default === undefined || p.default !== value))));
		if (this.readsSeveral) this.picked = this.openedOn = this.readThen().filter((name) => this.readable.some((s) => s.object === name));
		this.settledAs = this.asked();
	}

	/** A value a step recorded, as JSON gives it to its operation: text where the operation takes text. */
	private spoken(step: Step, c: Chosen): unknown {
		const p = this.app.catalog?.operations.find((o) => o.id === step.operation || o.title === step.operation)?.params.find((o) => o.name === c.key);
		const typed = p && recorded(p, c.value);
		if (typed !== undefined) return typed;
		try {
			return JSON.parse(c.value);
		} catch {
			return c.value;
		}
	}

	/** What the stale step being done again read, and what each is now called. */
	private newer = $state.raw<ReadonlyMap<string, string>>(new Map());

	/** What the form reads in place of what the stale step read, each by its new name. */
	get replaced(): [string, string][] {
		return this.again ? [...this.newer].filter(([on, now]) => on !== now) : [];
	}

	/** A value that names objects a line each, with those made again by their new names. */
	private asNow(value: string): string {
		return value.split('\n').map((name) => this.newer.get(name) ?? name).join('\n');
	}

	/** The sources the step being done again read, in its order. */
	private readThen(): string[] {
		const was = this.recall();
		return [String(was.source ?? ''), ...String(was.more ?? '').split('\n')].map((name) => this.newer.get(name.trim()) ?? name.trim()).filter(Boolean);
	}

	/** Sources the step being done again read that the event no longer has to read. */
	get gone(): string[] {
		return this.again && this.readsSeveral ? this.readThen().filter((name) => !this.readable.some((s) => s.object === name)) : [];
	}

	/** The values of the step being done again, in the units the form shows; nothing for any other form. */
	private recall(): ParamValues {
		return this.again && this.op ? this.asShown(this.op, this.again.chosen) : {};
	}

	/** Values a step recorded, which are in SI, as a form of its operation shows them. */
	private asShown(op: OperationDescriptor, chosen: Chosen[]): ParamValues {
		const { quantities, length } = this.app.units;
		const shown = new Map(this.app.analyze.paramsOf(op).map((p) => [p.name, p]));
		const out: ParamValues = {};
		for (const p of op.params) {
			const each = chosen.find((c) => c.key === p.name);
			const value = each && recorded(p, each.value);
			if (value === undefined) continue;
			// a default is the form's own, which is a round number in its unit
			if (value === p.default) out[p.name] = (shown.get(p.name)?.default as ParamValue) ?? value;
			else {
				const lengths = p.length && length ? rescaled([p], { [p.name]: value }, 1 / length.to_si) : { [p.name]: value };
				Object.assign(out, rescaledQuantities([p], lengths, Object.fromEntries(Object.entries(quantities).map(([name, unit]) => [name, 1 / unit.to_si]))));
			}
		}
		return out;
	}

	/** A value of a step in words: a choice by its label, a switch as on or off, a number with its unit. */
	valueWords(step: Step, each: Chosen): string {
		if (each.shown) return each.shown.replaceAll('\n', ', ');
		const op = this.app.catalog?.operations.find((o) => o.id === step.operation);
		const p = op && this.app.analyze.paramsOf(op).find((one) => one.name === each.key);
		const value = op && this.asShown(op, [each])[each.key];
		if (!p || value === undefined || value === '') return each.value.replaceAll('\n', ', ') || 'blank';
		if (typeof value === 'boolean') return value ? 'on' : 'off';
		if (p.type === 'enum') return optionsFor(p).find((o) => o.value === value)?.label ?? String(value);
		return typeof value === 'number' ? `${value}${p.unit ? ` ${p.unit}` : ''}` : value.replaceAll('\n', ', ');
	}

	/** Whether Accept is offered on a finding: not on steps that are stale, which it would leave stale, but where one of them cannot be done again here. */
	takesAccept(finding: Finding): boolean {
		const stale = staleOf(finding);
		if (!finding.accepts || !(stale || bringsUp(finding))) return finding.accepts;
		const of = stale ? [stale.step] : finding.steps;
		return this.steps.some((step) => of.includes(step.number) && !!step.notAgain);
	}

	/** Whether a finding is of a source the project does not hold: the service offers to take it out, and a file can bring it back. */
	lacksSource(finding: Finding): boolean {
		return finding.opens.some((each) => each.operation === REMOVE_SOURCE);
	}

	/** Whether a finding is of values an agent chose, which Issue Revision approves. */
	approves(finding: Finding): boolean {
		return finding.finding.startsWith(APPROVAL) && this.stages.some((s) => s.operations.includes(ISSUE));
	}

	/** Open Issue Revision, where a person approves what an agent chose. */
	openIssue(): void {
		this.stage = this.stages.findIndex((s) => s.operations.includes(ISSUE));
		this.openOp(ISSUE);
	}

	/** What was accepted in the derivation, by whom and in their words, the last first. */
	get accepted(): Accepted[] {
		const held = this.record?.derives?.accepted ?? [];
		// in the units on show, once the stages are read with as many
		const read = this.read.accepted.length === held.length ? this.read.accepted : [];
		return acceptances(held.map((each, i) => (read[i] ? { ...each, shown: read[i] } : each)));
	}

	/** Make the specification sheet of one issued specification alone and open it in Report, where it is exported. */
	async makeSheet(specification: string): Promise<void> {
		if (this.sheetBusy) return;
		// each revision is an object of its own, and the sheet is of the object
		this.sheetBusy = specification;
		this.sheetError = null;
		await this.app.report.generate('specify_sheet', specification);
		this.sheetBusy = '';
		// a sheet that was refused is said here, where it was asked for
		if (this.app.report.error) this.sheetError = this.app.report.error;
		else this.app.go('report');
	}
	/** The specification whose sheet is being made; '' for none. */
	sheetBusy = $state('');
	sheetError = $state<string | null>(null);

	/** The operation that settles a finding by one of its actions, and whether it takes who did, and why. */
	private get asksWho(): boolean {
		return !!this.app.catalog?.operations.find((o) => o.id === APPLY_ACTION)?.params.some((p) => p.name === 'by');
	}

	/** Settle a finding of a screened record by one of the actions it takes; one that leaves it as it is asks who and why first, where the operation takes it. */
	async applyAction(finding: Finding, action: string): Promise<void> {
		if (action === ANOTHER_PAIR) return this.nameAnotherPair(finding);
		if (action === LEAVE && this.asksWho) return this.startAccept(finding, action);
		await this.settle(APPLY_ACTION, [{ data: finding.record, findings: finding.number, action }]);
	}

	/** Open Screen Data on the record, where the two channels with one signal are named. */
	private nameAnotherPair(finding: Finding): void {
		const step = this.steps.findLast((each) => each.operation === SCREEN_DATA && each.makes.includes(finding.record));
		if (step && this.canDoAgain(step.number)) return this.doStepAgain(step.number);
		const at = this.stages.findIndex((each) => each.operations.includes(SCREEN_DATA));
		if (at >= 0 && at !== this.stage) this.pickStage(at);
		this.openOp(SCREEN_DATA);
		const of = this.read.became.find((each) => each.object === finding.record)?.of;
		const read = this.readable.map((each) => each.object).filter((name) => name === finding.record || name === of);
		if (read.length) this.picked = read.slice(0, 1);
	}

	/** Every open finding of the kind of one that is settled as it is, itself among them. */
	alike(finding: Finding): Finding[] {
		const kind = byKind(this.allFindings).find((of) => of.some((f) => f.id === finding.id)) ?? [finding];
		return kind.filter((f) => f.accepts === finding.accepts && f.actions.join() === finding.actions.join());
	}

	/** The answer a person pressed on a finding, asked who chooses; null while a finding is accepted or left. */
	answering = $state.raw<Answer | null>(null);
	/** Whether what is offered keeps a reason with the name: removing a step takes the name alone. */
	get answerSaysWhy(): boolean {
		const op = this.answering?.operation;
		return !op || !!this.app.catalog?.operations.find((each) => each.id === op)?.params.some((p) => p.name === 'text');
	}

	startAnswer(finding: Finding, answer: Answer): void {
		this.startAccept(finding);
		this.answering = answer;
	}

	/** Ask who accepts or leaves a finding and why, or `every` one of its kind. */
	startAccept(finding: Finding | null, action = '', every = false): void {
		this.answering = null;
		this.accepting = finding?.id ?? null;
		this.acting = action;
		this.every = every;
		this.why = '';
		this.settledSaid = '';
		this.findingError = null;
	}

	/** Whether one act takes several findings, one to a line, and records each. */
	private get acceptsSeveral(): boolean {
		return !!this.app.catalog?.operations.find((o) => o.id === ACCEPT)?.params.find((p) => p.name === 'finding')?.multiline;
	}

	/** Accept the finding by name, or every one of its kind. The service takes it from a person alone, by the name given here. */
	async accept(): Promise<boolean> {
		const finding = this.allFindings.find((f) => f.id === this.accepting);
		if (!finding) return false;
		const by = this.by.trim();
		const text = this.why.trim();
		if (!by || (!text && !this.answering)) {
			this.findingError = !by ? 'Give the name of the person it is recorded for.' : 'Say why, in a few words: the record and the report print it.';
			return false;
		}
		if (this.answering) {
			const { operation, params, label } = this.answering;
			const done = await this.settle(operation, [{ ...params, by, ...(text && this.answerSaysWhy ? { text } : {}) }], label);
			const words = this.settledSaid;
			if (done) this.startAccept(null);
			this.settledSaid = words;
			return done;
		}
		const of = this.every ? this.alike(finding) : [finding];
		const done = this.acting ? await this.settle(APPLY_ACTION, of.map((f) => ({ data: f.record, findings: f.number, action: this.acting, by, text }))) : await this.settle(ACCEPT, this.acceptsSeveral ? [{ finding: of.map((f) => f.finding).join('\n'), by, text }] : of.map((f) => ({ finding: f.finding, by, text })), '', of.length);
		if (done) this.accepting = null;
		return done;
	}

	/** What a press outside the form is doing, in words; '' for nothing. */
	doing = $state('');
	/** Why the last such press did nothing. */
	notDone = $state<string | null>(null);

	private offered(id: string): boolean {
		return !!this.app.catalog?.operations.some((o) => o.id === id);
	}

	/** The steps Bring Up to Date would run again, in order; none hides its button. */
	get toRun(): Stages['toRun'] {
		return this.openRecord && this.offered(BRING_UP) ? this.read.toRun : [];
	}

	/** What stood in the record and does not any more, the last first. */
	get noLonger(): Stages['left'] {
		return [...this.read.left].reverse();
	}

	get canUndo(): boolean {
		return !!this.openRecord && (!!this.steps.length || !!this.read.undoes) && this.offered(UNDO);
	}
	/** What Undo will take back, in words. */
	get undoes(): string {
		return this.read.undoes || 'the last step';
	}
	/** What the Undo control says: what it will take back where the service names it, else Undo alone. */
	get undoLabel(): string {
		// of several records, how many: every name is in what the control says on hover
		const [done, ...names] = this.read.undoes.replace(/^(.*, \d+ records): .*$/, '$1').split(', ');
		return `Undo ${done}${names.length > 1 ? `, ${names.length} records` : names.length ? `, ${names[0]}` : ''}`.trim();
	}
	get canRemove(): boolean {
		return !!this.openRecord && this.offered(REMOVE_STEP);
	}
	get canWithdraw(): boolean {
		return !!this.openRecord && this.offered(WITHDRAW);
	}

	/** How many steps Bring Up to Date would run, as the service counts them. */
	get runsAgain(): string {
		return `${this.toRun.length} step${this.toRun.length === 1 ? '' : 's'}`;
	}
	/** The steps of those that it cannot run by itself: with one among them, it runs none. */
	get byHandFirst(): Stages['toRun'] {
		return this.toRun.filter((each) => each.why);
	}

	/** Run every stale step again on its own recorded values, and what comes after each. */
	bringUpToDate(): Promise<boolean> {
		return this.act(BRING_UP, {}, `Running ${this.runsAgain} again`);
	}

	/** Take back the last step: the service knows which it was, for one done again goes back to what it was. */
	undoLast(): Promise<boolean> {
		return this.act(UNDO, { by: this.app.person.name ?? '' }, `Undoing ${this.undoes}`);
	}

	/** The step a person is asked about before it is taken out; null for none. */
	removing = $state<string | null>(null);
	async removeStep(): Promise<boolean> {
		if (!this.removing) return false;
		const done = await this.act(REMOVE_STEP, { step: Number(this.removing), by: this.app.person.name ?? '' }, `Removing step ${this.removing}`);
		if (done) this.removing = null;
		return done;
	}

	/** The acceptance being withdrawn, by its finding; null for none. */
	withdrawing = $state<string | null>(null);
	/** Everyone who accepted the finding being withdrawn. */
	private get accepters(): string[] {
		return this.accepted.find((each) => each.finding === this.withdrawing)?.people.filter((one) => !one.void).map((one) => one.name) ?? [];
	}
	/** Whose acceptance a person picked, of several. */
	private whose = $state('');
	/** Whose acceptance is withdrawn: the only one there is, else the one picked, else the withdrawer's own; '' while nobody said. */
	get withdrawsOf(): string {
		if (this.accepters.length < 2) return this.accepters[0] ?? '';
		return [this.whose, this.by.trim()].find((name) => this.accepters.includes(name)) ?? '';
	}
	withdrawOf(name: string): void {
		this.whose = name;
		this.notDone = null;
	}
	startWithdraw(finding: string | null): void {
		if (finding) this.lineForm = null;
		this.withdrawing = finding;
		this.whose = '';
		this.notDone = null;
		this.why = '';
	}
	async withdraw(): Promise<boolean> {
		if (!this.withdrawing) return false;
		const by = this.by.trim();
		if (!by) {
			this.notDone = 'Give the name of the person who withdraws it.';
			return false;
		}
		const whose = this.withdrawsOf;
		if (!whose && this.accepters.length) {
			this.notDone = 'Pick whose acceptance is withdrawn: more than one person accepted this.';
			return false;
		}
		const done = await this.act(WITHDRAW, { finding: this.withdrawing, by, text: this.why.trim(), ...(whose ? { accepted_by: whose } : {}) }, 'Withdrawing the acceptance');
		if (done) this.withdrawing = null;
		return done;
	}

	/** What the sheet of the derivation lists as assumed or known to differ; null until it is read. */
	sheetLines = $state.raw<SheetLine[] | null>(null);
	linesError = $state<string | null>(null);
	private linesOf: unknown = null;
	/** Read the lines of the derivation as it stands now, once for each change of the project. It is asked for where the issue is, since it goes through every finding. */
	async readLines(): Promise<void> {
		const of = this.readOf;
		const record = this.record;
		if (!of || !record || of === this.linesOf || !this.app.catalog?.operations.some((o) => o.id === SHEET_LINES)) return;
		this.linesOf = of;
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: SHEET_LINES, params: { derivation: record.name } });
			if (this.linesOf !== of) return;
			this.sheetLines = readSheetLines(res.views);
			this.linesError = null;
		} catch (err) {
			if (this.linesOf !== of) return;
			this.sheetLines = null;
			this.linesError = message(err);
		}
	}
	get canAddLine(): boolean {
		return !!this.openRecord && this.offered(ADD_LINE);
	}
	/** The form open on the list: 'add', or the number of the line being taken back; null for none. */
	lineForm = $state<string | null>(null);
	lineSays = $state('');
	lineKnown = $state(false);
	openLine(form: string | null): void {
		if (form) this.withdrawing = null;
		this.lineForm = form;
		this.lineSays = '';
		this.lineKnown = false;
		this.notDone = null;
	}
	/** Add the line written, or take back the one picked, in the name given. */
	async settleLine(): Promise<boolean> {
		const form = this.lineForm;
		const by = this.by.trim();
		const text = this.lineSays.trim();
		if (!form) return false;
		if (form === 'add' && !text) this.notDone = 'Write the line, one sentence.';
		else if (!by) this.notDone = form === 'add' ? 'Give the name of the person who adds it.' : 'Give the name of the person who takes it back.';
		else {
			const done = form === 'add' ? await this.act(ADD_LINE, { text, kind: this.lineKnown ? 'known_difference' : 'assumption', by }, 'Adding the line') : await this.act(TAKE_BACK_LINE, { line: form, by }, 'Taking the line back');
			if (done) this.openLine(null);
			return done;
		}
		return false;
	}

	/** The steps as they stood before a press that took one back, took one out or ran several again, until the record is read again. */
	private stood: { op: string; steps: Step[] } | null = null;
	/** The form follows such a press: one that holds what a step was run with holds what it has now, and is no longer of a step that is gone. */
	private asInForce(): void {
		const stood = this.stood;
		this.stood = null;
		if (!stood || !this.op || !(this.held.size || this.again)) return;
		const alike = (a: Step, b: Step) => a.operation === b.operation && a.number === b.number;
		const values = (step: Step) => JSON.stringify(step.chosen.map((each) => [each.key, each.value]));
		const changed = stood.op === REMOVE_STEP ? [] : this.steps.filter((step) => step.again === this.opId && stood.steps.some((was) => alike(was, step) && values(was) !== values(step)));
		const back = changed.find((step) => step.number === this.again?.number) ?? changed.at(-1);
		// what was typed since it was run stays
		const untouched = this.asked() === this.settledAs;
		if (back && untouched) return this.doStepAgain(back.number);
		if (this.again) {
			const was = this.again;
			this.again = this.steps.find((step) => step.operation === was.operation && step.made === was.made) ?? null;
			// what a step that is gone was run with is not where the next one starts
			if (!this.again && untouched) {
				this.reset();
				if (stood.op !== REMOVE_STEP) this.openInUse();
			}
		}
	}

	/** Do what a person pressed to the open derivation, and show what the service answers. */
	private async act(op: string, params: ParamValues, doing: string): Promise<boolean> {
		const record = this.openRecord;
		if (this.settling || !record) return false;
		this.running = true;
		this.doing = doing;
		this.notDone = null;
		try {
			const res = await this.app.project.knowingly((more) => this.app.analysis.request<OpResult>('op.run', { op, params: { derivation: record.name, ...params }, ...more }));
			if (this.record?.name === record.name) {
				this.runError = null;
				this.settledSaid = '';
				this.closeFlow();
				if (op !== WITHDRAW && op !== ADD_LINE && op !== TAKE_BACK_LINE) this.stood = { op, steps: this.steps };
				const views = withoutRecord(res.views.filter((v) => !(v.view === 'reading' && v.title === UNDERSTOOD)));
				// the list a line was added to is on the page
				if (op !== ADD_LINE && op !== TAKE_BACK_LINE) this.result = views.length ? { title: this.app.catalog?.operations.find((o) => o.id === op)?.title ?? doing, views, units: this.app.units.name ?? undefined } : null;
			}
			if (res.project) this.app.project.apply(res.project);
			else {
				this.readOf = null;
				void this.refresh();
			}
			return true;
		} catch (err) {
			this.notDone = message(err);
			return false;
		} finally {
			this.ended();
			this.doing = '';
		}
	}

	/** Run `op` for each set of values, which settle `count` findings between them. */
	private async settle(op: string, each: ParamValues[], said = '', count = each.length): Promise<boolean> {
		const record = this.openRecord;
		if (this.settling || !record) return false;
		this.running = true;
		this.findingError = null;
		let res: OpResult | null = null;
		let settled = 0;
		// a screen on show lists what is settled here as waiting: each record's is drawn as the last action left it
		const shows = op === APPLY_ACTION && [SCREEN_DATA, SCREEN_FINDINGS, APPLY_ACTION].some((id) => this.result?.title === this.titleOf(id));
		const left = new Map<string, View[]>();
		try {
			for (const params of each) {
				if (each.length > 1) this.doing = `Recording ${settled + 1} of ${each.length} findings`;
				res = await this.app.project.knowingly((more) => this.app.analysis.request<OpResult>('op.run', { op, params: { ...params, derivation: record.name }, ...more }));
				settled++;
				left.set(String(params.data), res.views);
			}
			if (!res) return false;
			// what an operation was refused for may be what was just settled
			this.runError = null;
			// what is left open is in the list, which stays where it is: a result drawn over it would push it away
			const act = String(each[0].action ?? '');
			const label = this.app.catalog?.operations.find((o) => o.id === op)?.params.find((p) => p.name === 'action')?.options?.find((o) => o.value === act)?.label ?? 'Accepted';
			this.settledSaid = said ? `Done: ${said}.` : `${label}: ${count === 1 ? 'the finding is' : `${count} findings are`} settled.`;
			this.closeFlow();
			if (res.project) this.app.project.apply(res.project);
			else {
				this.readOf = null;
				void this.refresh();
			}
			return true;
		} catch (err) {
			this.findingError = settled ? `${settled} of ${each.length} were settled, and then: ${message(err)}` : message(err);
			if (res?.project) this.app.project.apply(res.project);
			return false;
		} finally {
			const views = [...left.values()].flat().filter((v) => !(v.view === 'reading' && v.title === UNDERSTOOD));
			if (shows && views.length) this.result = { title: this.titleOf(op), views, units: this.app.units.name ?? undefined };
			this.ended();
		}
	}

	private titleOf(op: string): string {
		return this.app.catalog?.operations.find((o) => o.id === op)?.title ?? '';
	}

	/** Ask a value for each field the service can suggest one for. What it gives stands beside the form for a person to take: nothing typed is replaced. */
	async suggest(): Promise<void> {
		const op = this.op;
		if (this.suggesting) return;
		this.suggesting = true;
		this.offers = null;
		const offers: Offer[] = [];
		let see: string | null = null;
		const asked = JSON.stringify(this.readsSeveral ? this.picked : []);
		try {
			for (const p of this.formParams.filter((each) => each.suggest)) {
				// cancelled between two of them: nothing was in work to stop
				if (this.cancelling) return;
				this.suggestAsked = p.suggest!;
				if (!this.running) this.progress = null;
				const res = await this.app.analysis.request<{ value: number | string | null; suggested?: number | string | null; reason?: string; places?: Place[]; see?: string }>(p.suggest!, Object.fromEntries(Object.entries({ ...this.values, ...this.sourcesRead() }).filter(([name, value]) => name !== p.name || value !== '')));
				// another form was opened, or other sources ticked, while it was worked out
				if (this.op !== op || asked !== JSON.stringify(this.readsSeveral ? this.picked : [])) return;
				// what the data says, and not what a choice made by hand is kept at: it is offered, and taken by a press
				const value = (res.suggested !== undefined ? res.suggested : res.value) ?? null;
				see = res.see ?? see;
				if (value === null && !res.reason) continue;
				const now = this.values[p.name];
				if (value !== null && now === value) this.suggested = { ...this.suggested, [p.name]: { value, reason: res.reason ?? '' } };
				offers.push({ name: p.name, label: p.label.replace(/ \(.*\)$/, ''), value, shown: value === null ? '' : shownValue(p, value), now: holdsNothing(now) ? 'a blank' : shownValue(p, now), reason: res.reason ?? '', places: (res.places ?? []).map((each) => placeSaid(each, this.app.units.length)) });
			}
			this.offers = offers;
			this.offersSee = see && this.app.catalog?.operations.some((o) => o.id === see) ? see : null;
			this.runError = null;
		} catch (err) {
			if (this.op === op) this.refuse(err);
		} finally {
			this.suggesting = false;
			this.suggestAsked = '';
			if (!this.running) this.ended();
		}
	}

	/** A suggested value is another than the form runs with now: a blank field runs with its default. */
	changes(each: Pick<Offer, 'name' | 'value'>): boolean {
		if (each.value === null) return false;
		const p = this.formParams.find((one) => one.name === each.name);
		const now = this.values[each.name];
		const runs = (holdsNothing(now) ? p?.default : now) ?? '';
		return String(runs) !== String(each.value);
	}
	/** Put what was suggested in the form: one field's, or all of it. */
	take(name?: string): void {
		const taken = (this.offers ?? []).filter((each): each is Offer & { value: number | string } => each.value !== null && (!name || each.name === name));
		this.values = { ...this.values, ...Object.fromEntries(taken.map((each) => [each.name, each.value])) };
		for (const each of taken) this.edit(each.name);
		this.suggested = { ...this.suggested, ...Object.fromEntries(taken.map((each) => [each.name, { value: each.value, reason: each.reason }])) };
		const left = (this.offers ?? []).filter((each) => !taken.some((one) => one === each));
		this.offers = left.length ? left : null;
	}

	/** The bands a preview of Make Map suggests, a line each as they are typed; '' where the form takes none. Of two routes of one band, the first is the one suggested. */
	get bandsShown(): string {
		if (this.opId !== MAKE_MAP || !this.result) return '';
		const bands = Map.groupBy(rowsWith(this.result.views, 'Band', 'Route', 'As Typed'), (row) => row.Band);
		return [...bands.values()].map(([first]) => first['As Typed']).join('\n');
	}
	/** Put them in the form, to be changed there. */
	takeBands(): void {
		const value = this.bandsShown;
		if (!value) return;
		this.values = { ...this.values, bands: value };
		this.edit('bands');
		this.suggested = { ...this.suggested, bands: { value, reason: 'Change a line to change its band or its route, and Preview shows what that gives.' } };
	}

	private refuse(err: unknown): void {
		this.runError = clockSaid(faultSaid(err, 'This could not be done, for a fault inside the program. The project is as it was. The log of the analysis service has the details.'));
		this.refusedOf = { detail: err instanceof RequestError ? err.detail : undefined, values: { ...this.values } };
		this.refused = this.asked();
	}

	/** The steps of the revision the next one follows, for a person to say which are kept; every one is until they do. */
	get kept(): { steps: Step[]; out: ReadonlySet<string> } | null {
		const steps = this.opId === START && this.follows && this.follows.record === this.values.revises ? this.follows.steps : null;
		return steps && { steps, out: new Set(steps.map((each) => each.number).filter((number) => this.leftOut.includes(number))) };
	}

	async readFollowed(): Promise<void> {
		const record = String(this.values.revises ?? '');
		if (this.opId !== START || !record || this.follows?.record === record) return;
		try {
			const steps = record === this.record?.name ? this.steps : readStages((await this.app.analysis.request<OpResult>('op.run', { op: 'project.derivation_stages', params: { derivation: record } })).views, new Set(this.objects.map((o) => o.name))).steps;
			if (this.opId !== START || this.values.revises !== record) return;
			this.follows = { record, steps };
			this.leftOut = [];
			this.values = { ...this.values, steps_kept: 'all' };
		} catch (err) {
			this.refuse(err);
		}
	}

	/** The steps a person leaves out of the next revision, by number. */
	private leftOut = $state<string[]>([]);
	/** Keep a step, or leave it out: what rests on one left out is stale in the next revision. */
	keepStep(number: string, keep: boolean): void {
		const steps = this.kept?.steps ?? [];
		this.leftOut = keep ? this.leftOut.filter((each) => each !== number) : [...this.leftOut, number];
		const kept = steps.map((each) => each.number).filter((each) => !this.leftOut.includes(each));
		this.values = { ...this.values, steps_kept: kept.length === steps.length ? 'all' : kept.length ? numbersSaid(kept.map(Number)) : 'none' };
	}

	/** The sources ticked, as the operation takes them; nothing for one that reads no list. What Add Source adds beside the one picked goes the same way. */
	private sourcesRead(): ParamValues {
		if (this.adding.length) return { more: this.adding.join('\n') };
		if (!this.readsSeveral || !this.picked.length) return {};
		// events are combined whole: the matrices the app ticked beside them are not asked for as well
		if (this.combinesEvents && this.pickedByApp) return {};
		// one source is what the operation reads by default
		return { source: this.picked[0], ...(this.picked.length > 1 ? { more: this.picked.slice(1).join('\n') } : {}) };
	}

	/** What the step done again was run with that this form does not ask, but for a default. */
	private unasked(shown: ParamDescriptor[]): ParamValues {
		const was = this.recall();
		const kept = this.params.filter(
			(p) =>
				p.name in was &&
				!shown.some((each) => each.name === p.name) &&
				!asksWhere(p) &&
				p.name !== this.op?.commits &&
				!(this.readsSeveral && ['source', 'more'].includes(p.name)) &&
				belongs(p, this.values, this.params) &&
				(was[p.name] !== p.default || this.again?.chosen.find((c) => c.key === p.name)?.by === 'PERSON')
		);
		return Object.fromEntries(kept.map((p) => [p.name, was[p.name]]));
	}

	/** Of the values sent, the ones the program chose and no person touched: the record says so of each. A step recorded by hand is all a person's. */
	private nobodys(sent: ParamValues): string[] {
		if (this.opId === ADD_STEP) return [];
		const asked = new Set(this.formParams.map((p) => p.name));
		const unasked = Object.keys(sent).filter((name) => !asked.has(name) && !['source', 'more'].includes(name) && this.choseAgain(name) === 'DEFAULT');
		const kept = Object.keys(this.kept_.values).filter((name) => this.asKept(name) && !['PERSON', 'APPROVED'].includes(this.choseAgain(name) ?? ''));
		return [...new Set([...this.preselected, ...kept, ...unasked, ...(this.pickedByApp ? ['source', 'more'] : [])])].filter((name) => name in sent);
	}

	/** The answer that lists what each count of breakpoints costs, and the values it was worked out for, the count aside. */
	private countsListed = $state.raw<{ op: string; answer: unknown; values: ParamValues; picked: string } | null>(null);
	/** The form as it was last run or previewed, whatever came of it. */
	private lastAsked = '';
	/** The preview on show, and the form as it was asked for. */
	private previewShown = $state.raw<{ op: string; answer: unknown; of: string } | null>(null);
	/** The preview on show is for other values than the form holds now: `asks`, of a list of counts, where a choice was changed, for which it is asked again by itself. */
	get listOld(): { asks: boolean } | null {
		const listed = this.countsListed;
		if (!listed || listed.op !== this.opId || listed.answer !== this.result) {
			const shown = this.previewShown;
			return shown && shown.op === this.opId && shown.answer === this.result && shown.of !== this.asked() ? { asks: false } : null;
		}
		const sources = listed.picked !== JSON.stringify(this.picked);
		const changed = this.formParams.filter((p) => !asksCount(p) && !Object.is(listed.values[p.name], this.values[p.name]));
		if (!sources && !changed.length) return null;
		return { asks: sources || changed.some((p) => p.type === 'enum' || p.type === 'boolean') };
	}
	/** Ask for the list again, for the choices in the form now; once for each, for the service may refuse them. */
	async listAgain(): Promise<void> {
		if (this.listOld?.asks && !this.running && this.lastAsked !== this.asked()) await this.run(true);
	}

	/** The form as it was last previewed: some are run only once what they would make was seen. */
	private previewedAs = $state('');
	/** The form asks for a preview before it is run: the rigid misfit at the gauges is given there. */
	get previewFirst(): boolean {
		return this.canPreview && this.params.some((p) => p.name === 'level_x') && this.previewedAs !== this.asked();
	}

	/** The step that Apply would run again and replace, by its number, while the form is as it was when the service asked; '' for none. */
	private replaces = $state('');
	/** The form a person said may replace the step. */
	private replaceSaid = '';
	get replacing(): string {
		return this.runError && !this.refusedBefore ? this.replaces : '';
	}
	/** Run the step again in place of the one before. */
	replaceStep(): Promise<void> {
		this.replaceSaid = this.asked();
		return this.run();
	}

	/** The service asks a person before a signature is left not standing: what it said, while the form is as it was. */
	private voids = $state(false);
	get asksVoid(): boolean {
		return this.voids && !!this.runError && !this.refusedBefore;
	}

	/** The objects an agent imported whose signatures and acceptances wait for a person, those of one file and one agent together. */
	get broughtIn(): BroughtIn[] {
		return broughtTogether(this.objects);
	}
	confirmImport(each: BroughtIn): void {
		this.openOp(CONFIRM_IMPORT, { object: each.names[0], whole_file: each.names.length > 1 });
	}

	/** The result that only read the project, and what the project held then. */
	private accountOf = $state.raw<{ result: unknown; objects: string }>({ result: null, objects: '' });
	private print(objects: ProjectObject[]): string {
		return JSON.stringify(objects);
	}
	/** The result on show is an account of the project, and the project has changed since. */
	get resultOld(): boolean {
		return !!this.result && this.accountOf.result === this.result && this.accountOf.objects !== this.print(this.objects);
	}
	async run(preview = false, goOn = false): Promise<void> {
		const op = this.op;
		if (!op || this.running || this.notYet || this.waitsForStages || this.issuedAlready || (preview && !this.canPreview)) return;
		this.tried = true;
		this.keeping = !preview;
		this.lastAsked = this.asked();
		if (Object.keys(this.errors).length) {
			this.runError = null;
			return;
		}
		if (this.openAtIssue.length && !this.knowing) {
			this.runError = null;
			return;
		}
		if (this.readsSeveral && !this.picked.length && !this.combinesEvents) {
			this.refuse('Pick at least one source.');
			return;
		}
		const shown = [...this.formParams, ...this.params.filter((p) => this.filled.has(p.name) || (this.kept && p.name === 'steps_kept'))];
		// what a person stated when the step was run is said again as a person's, a default's own value included
		const stated = new Set([...this.filled, ...this.edited, ...(this.again?.chosen ?? []).filter((c) => c.by === 'PERSON' || c.by === 'APPROVED').map((c) => c.key)]);
		// what is kept is the step's own to keep: only what a person makes of it here is sent
		const sending = shown.filter((p) => !this.asKept(p.name) || stated.has(p.name) || (p.default === undefined && !p.optional && !this.kept_.values[p.name].differ));
		const cleared = Object.fromEntries(shown.filter((p) => p.name in this.kept_.values && this.edited.has(p.name) && holdsNothing(this.values[p.name])).map((p) => [p.name, holdsNothing(this.bare[p.name]) ? (null as unknown as ParamValue) : this.bare[p.name]]));
		const params: ParamValues = withUnitsSent(this.params, { ...this.unasked(shown), ...sentParams(sending, this.opened, this.values, stated), ...cleared, ...this.sourcesRead() });
		if (op.id === ADD_STEP) Object.assign(params, handSent(params, op.params));
		if (op.id === ISSUE && this.openAtIssue.length && op.params.some((p) => p.name === 'with_open')) params.with_open = this.knowing;
		if (op.commits) params[op.commits] = !preview;
		const preselected = this.nobodys(params);
		const of = this.asked();
		const was = { values: { ...this.values }, picked: JSON.stringify(this.picked) };
		// issued, a derivation is not the open one any more, and the screen stays on it all the same
		if (op.id === ISSUE && !preview) this.recordName = this.record?.name ?? null;
		const where = this.place(op.id);
		if (!preview && this.previewFirst) return;
		// a step opened to be done again, and one a person has just said may be replaced, are not asked of
		const asksReplace = !preview && (!this.again || this.inUse) && !!this.openRecord && op.params.some(asksWhere) && this.replaceSaid !== of;
		this.running = true;
		this.runningOp = op.id;
		this.settledSaid = '';
		this.runError = null;
		this.voids = false;
		this.replaces = '';
		this.made = null;
		this.madeAll = [];
		this.ranOn = null;
		try {
			const before = new Set(this.objects.map((o) => o.name));
			const res = await this.app.analysis.request<OpResult>('op.run', { op: op.id, params, ...(preselected.length ? { preselected } : {}), ...(this.builtFor && this.record ? { derivation: { built_for: this.builtFor, open: this.record.name } } : {}), ...(goOn ? { void_signatures: true } : {}), ...(asksReplace ? { ask_replace: true } : {}), ...(preview && op.previews && !op.commits ? { preview: true } : {}) });
			// another event or derivation was picked while it ran: what it answered is not of that one
			if (where !== this.place(op.id)) {
				if (res.project) this.app.project.apply(res.project);
				return;
			}
			this.tried = false;
			const said = res.views.find((v): v is ReadingView => v.view === 'reading' && v.title === UNDERSTOOD);
			const views = withoutRecord(op.id === REPLAY ? replayMarked(res.views) : res.views.filter((v) => v !== said));
			this.heard = said ? { rows: said.rows, preview, of } : null;
			this.result = views.length ? { title: preview ? `${op.title}, preview` : op.title, views: views.map((v) => damageAsked(v, op.params, params)), read: this.readsSeveral ? [...this.picked] : [], uncut: op.id === SIGN_SERIES, module: moduleFor(op.id), issued: moduleFor(op.id) ? String(this.values.specification ?? '') : undefined, units: this.app.units.name ?? undefined } : null;
			// one that made and recorded nothing is an account of the project as it stands now
			if (preview || !res.project || this.print(res.project.objects) === this.print(this.objects)) this.accountOf = { result: this.result, objects: this.print(this.objects) };
			if (preview) {
				this.previewedAs = of;
				this.previewShown = { op: op.id, answer: this.result, of };
				if (this.formParams.some(asksCount)) this.countsListed = { op: op.id, answer: this.result, ...was };
				return;
			}
			this.forget();
			// what was refused before may be settled by this: it is said again where it is not
			this.notDone = null;
			this.restored = false;
			this.justAdded = op.id === ADD_SOURCE;
			if (op.id === ADD_SOURCE) this.carriedFrom = this.kindOf(this.values.source);
			if (op.id === ADD_SOURCE) this.carried = Object.fromEntries(['source_class', 'origin'].filter((name) => !holdsNothing(this.values[name])).map((name) => [name, this.values[name]]));
			this.closeFlow();
			// what was made or named is what the workspace is on next
			const added = (res.project?.objects ?? []).filter((o) => !before.has(o.name));
			const life = added.find((o) => o.kind === 'environment');
			const record = added.find((o) => o.derives);
			this.madeAll = added.filter((o) => this.isMatrix(o)).map((o) => o.name);
			if (this.madeAll.length) void this.drawMade(this.madeAll[0]);
			else this.ranOn = { op: op.id, read: this.readsSeveral ? [...this.picked] : [String(params.source ?? '')] };
			if (life) {
				// an object drawn beside the environment left would head the page of the new one
				if (life.name !== this.environment?.name) this.app.project.clearSelection();
				this.environmentName = life.name;
			}
			if (op.id === ADD_EVENT) {
				this.app.project.clearSelection();
				this.eventName = String(params.event).trim();
			}
			if (record) this.recordName = record.name;
			if (op.id === RENAME && this.left) {
				const back = this.left.name;
				this.backToForm();
				this.renamed = `Record ${params.source_records || ''} of ${params.source} is now ${params.new}. ${this.madeUnder ? `${this.madeUnder.object} was made from it under the old name: do step ${this.madeUnder.step} again, and then ${back}.` : `${back} is as you left it: Apply runs it again.`}`;
				if (res.project) this.app.project.apply(res.project);
				return;
			}
			// the form keeps what it was run with, on the same objects, so Apply again is the same step
			// again; at Sources it opens on what the event still lacks, and past an issue on what is next
			if (op.id === ACCEPT || op.id === ISSUE || (this.stage === 0 && !OF_COMPONENT.has(op.id) && res.project && JSON.stringify(res.project.objects) !== JSON.stringify(this.objects))) this.opId = null;
			else if (this.op === op) this.held = new Set(this.formParams.map((p) => p.name));
			const anew = EACH_TIME[op.id];
			if (anew && this.op === op) {
				this.values = { ...this.values, ...Object.fromEntries(anew.map((name) => [name, ''])) };
				this.edited = new Set([...this.edited].filter((name) => !anew.includes(name)));
				if (this.heard) this.heard = { ...this.heard, of: this.asked() };
			}
			// issued, a specification is called by its revision: one on show stays on show under that name
			const [onShow] = this.app.project.selection.objects;
			const renamed = op.id === ISSUE && onShow && before.has(onShow) && !(res.project?.objects ?? this.objects).some((o) => o.name === onShow) ? added.find((o) => ISSUED_KINDS.has(o.kind))?.name : undefined;
			// another form opened while it ran is not one that was run
			if (this.op === op || !this.op) this.settledAs = this.asked();
			this.replaceSaid = '';
			// what a stage opens on is for the moment it is opened: the form a person has just applied stays
			this.byStage = false;
			const screen = op.id === START ? this.stages.findIndex((each) => each.operations.includes(SCREEN_DATA) || each.name === 'Screen') : -1;
			if (screen > 0) [this.stage, this.opId] = [screen, null];
			// the component's own environment has its records mapped already: what is next is the limit over them
			const combine = op.id === DERIVE_COMPONENT && life ? this.stages.findIndex((each) => each.operations.includes(SINGLE_AXIS)) : -1;
			if (combine > 0) [this.stage, this.opId] = [combine, null];
			if (res.project) this.app.project.apply(res.project);
			else void this.refresh();
			if (renamed) this.app.project.clickObject(renamed, this.objects.map((o) => o.name));
		} catch (err) {
			if (where !== this.place(op.id)) return;
			this.refuse(err);
			// the picture of the preview before is of other values
			if (preview && this.result?.title === `${op.title}, preview`) this.result = null;
			this.replaces = err instanceof RequestError && (err.reason as string) === 'replaces_step' ? String(err.detail?.step ?? '') : '';
			this.voids = err instanceof RequestError && [err.code, err.reason].includes('voids_signature' as never);
			if (ORDER_ASKED.test(this.runError ?? '')) this.orderless = this.withoutOrder();
		} finally {
			this.ended();
		}
	}

	// ---- every stage by its rules -------------------------------------------------------------

	/** The findings Run All Stages stopped at: each while it is open, and what a preview would find, which is not open yet. */
	get flowFindings(): { finding: Finding; open: boolean }[] {
		if (!this.flow) return [];
		const { found, finding, preview } = this.flow;
		if (!found.length) return this.allFindings.filter((f) => finding && f.finding === finding).slice(0, 1).map((each) => ({ finding: each, open: true }));
		return found.flatMap((each): { finding: Finding; open: boolean }[] => {
			const held = this.allFindings.find((f) => f.id === each.id);
			return held ? [{ finding: held, open: true }] : preview ? [{ finding: each, open: false }] : [];
		});
	}

	closeFlow(): void {
		this.flow = null;
		this.flowError = null;
	}

	/** Run each stage left by its own suggestions, or list what that would run. It goes to the stage it stopped at. */
	async runAll(preview = false): Promise<void> {
		const record = this.openRecord;
		if (this.running || !record) return;
		this.running = this.runningAll = true;
		this.settledSaid = '';
		this.closeFlow();
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: RUN_ALL, params: { derivation: record.name, keep: !preview } });
			// another derivation was picked while it ran; the project it changed is still applied
			if (this.record?.name === record.name) {
				this.flow = readFlow(res.views, preview);
				this.flowOf = this.app.project.summary;
				if (!preview) {
					this.result = null;
					const at = this.stages.findIndex((each) => each.name === this.flow?.stopped);
					if (at >= 0) this.pickStage(at);
				}
			}
			// a file can have changed on the disk since the stages were read, which the preview says and they would not
			if (res.project && !preview) this.app.project.apply(res.project);
			else void this.refresh();
		} catch (err) {
			this.flowError = message(err);
		} finally {
			this.ended();
			this.runningAll = false;
		}
	}

	// ---- from a run -------------------------------------------------------------------------

	/** Ask for a run's folder or file as Import does; what comes in is then offered as a source. */
	async fromRun(): Promise<void> {
		this.awaitingRun = new Set(this.objects.map((o) => o.name));
		await this.app.project.fileAct('import');
	}

	private offerRun(): void {
		const before = this.awaitingRun;
		if (!before) return;
		const kinds = objectKinds(this.app.catalog?.operations.find((o) => o.id === ADD_SOURCE)?.params.find((p) => p.name === 'source') ?? ({} as ParamDescriptor));
		const came = this.objects.find((o) => !before.has(o.name) && kinds.includes(o.kind));
		if (came) this.openAtSources(ADD_SOURCE, { source: came.name });
	}
}
