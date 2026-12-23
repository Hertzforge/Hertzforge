/**
 * The Specify workspace: which environment, event and derivation it is on, where the derivation
 * stands, and the form of the operation chosen at the current stage. The service says what the
 * stages are, what each offers and what waits; nothing of a derivation is worked out here.
 */
import { objectKinds, optionsFor, defaultValues, rescaled, rescaledQuantities, validate, validateAll, type ParamValues } from '$lib/forms/params';
import type { LifeEvent, OperationDescriptor, OpResult, ParamDescriptor, ProjectObject, View } from '$lib/protocol/types';
import type { AppState } from './state.svelte';
import { readStages, type Finding, type Stage, type Stages, type Step } from './specifyStages';

const NEW_ENVIRONMENT = 'project.new_environment';
const ADD_EVENT = 'project.add_environment_event';
const ADD_SOURCE = 'project.add_environment_source';
const START = 'project.start_derivation';
const ACCEPT = 'project.accept_derivation_finding';

const message = (err: unknown): string => (err instanceof Error ? err.message : String(err));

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
			.map((p) => [p.name, values[p.name]])
	);
}

/** The derivation a step is recorded in: the workspace's, so never asked. */
const asksWhere = (p: ParamDescriptor): boolean => p.name === 'derivation' && p.default === '';

export class SpecifyState {
	private environmentName = $state<string | null>(null);
	private eventName = $state<string | null>(null);
	private recordName = $state<string | null>(null);
	/** The stage on show, from 0. */
	stage = $state(0);
	private read = $state.raw<Stages>({ stages: [], findings: [], steps: [] });
	stagesError = $state<string | null>(null);
	private stagesSeq = 0;
	/** The environment and event the form was opened at. */
	private at = '';

	opId = $state<string | null>(null);
	values = $state<ParamValues>({});
	/** What the form opened on. */
	private opened: ParamValues = {};
	/** Params the workspace fills from where it is, and does not ask. */
	private filled = $state.raw<ReadonlySet<string>>(new Set());
	/** The event's sources an operation that reads several is run on. */
	picked = $state<string[]>([]);
	tried = $state(false);
	running = $state(false);
	runError = $state<string | null>(null);
	/** What the last operation answered, until something else is shown. */
	result = $state.raw<{ title: string; views: View[] } | null>(null);
	/** The project's objects when From a Run asked for a file: the first that comes in is offered as a source. */
	private awaitingRun: Set<string> | null = null;

	constructor(private readonly app: AppState) {}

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

	/** What waits for a person at the stage on show. */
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
		return !!this.op?.params.some((p) => p.name === 'more') && !!this.op.params.some((p) => p.name === 'source');
	}

	/** The event's sources the operation can read. */
	get readable(): LifeEvent['sources'] {
		const kinds = this.op?.params.find((p) => p.name === 'source');
		const taken = kinds ? objectKinds(kinds) : [];
		return (this.event?.sources ?? []).filter((s) => taken.includes(this.objects.find((o) => o.name === s.object)?.kind ?? ''));
	}

	get formParams(): ParamDescriptor[] {
		const several = this.readsSeveral ? ['source', 'more', 'more_records'] : [];
		return this.params.filter((p) => !this.filled.has(p.name) && !several.includes(p.name) && !p.in_view && !asksWhere(p) && p.name !== this.op?.commits && (!p.shown_with || this.values[p.shown_with[0]] === p.shown_with[1]));
	}

	get errors(): Record<string, string> {
		return validateAll(this.formParams, this.values);
	}

	/** An operation says what it would do without doing it, or it does not. */
	get canPreview(): boolean {
		return !!this.op?.previews || !!this.op?.commits;
	}

	/** Some field of the form has a value the service can suggest. */
	get canSuggest(): boolean {
		return this.formParams.some((p) => p.suggest);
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
		this.environmentName = name;
		this.pickEvent(null);
	}

	pickEvent(name: string | null): void {
		this.eventName = name;
		this.recordName = null;
		this.result = null;
		this.opId = null;
	}

	pickRecord(name: string): void {
		this.recordName = name;
		this.opId = null;
	}

	pickStage(index: number): void {
		this.stage = index;
		this.opId = null;
		this.openFirst();
	}

	/** A source clicked: it is selected in the project, which shows it as Analysis does. */
	showObject(name: string): void {
		this.result = null;
		this.app.project.clickObject(name, this.objects.map((o) => o.name));
	}

	/** Ask where the derivation stands; dropped when a later question overtakes it. */
	async refresh(): Promise<void> {
		const seq = ++this.stagesSeq;
		if (!this.app.project.summary) return;
		const [life, event, record] = [this.environment, this.event, this.record];
		const at = JSON.stringify([life?.name, event?.name]);
		// a form opened at another event, or in a project since closed, is not this one's
		if (at !== this.at) this.opId = null;
		this.at = at;
		if (!life || !event) {
			this.read = { stages: [], findings: [], steps: [] };
			this.stagesError = null;
			this.openFirst();
			return;
		}
		const params = record ? { derivation: record.name } : { environment: life.name, event: event.name };
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: 'project.derivation_stages', params });
			if (seq !== this.stagesSeq) return;
			this.read = readStages(res.views);
			this.stagesError = null;
			this.offerRun();
			this.openFirst();
		} catch (err) {
			if (seq === this.stagesSeq) this.stagesError = message(err);
		}
	}

	// ---- the form ---------------------------------------------------------------------------

	/** With no form open, the stage's first operation; at Sources, what the event lacks. */
	private openFirst(): void {
		const offered = this.operations;
		if (this.op && offered.some((o) => o.id === this.opId)) {
			this.keepForm();
			return;
		}
		const wanted = this.stage > 0 || !this.event ? null : !this.event.sources.length || this.records.length ? ADD_SOURCE : START;
		const op = offered.find((o) => o.id === wanted) ?? offered[0];
		if (op) this.openOp(op.id);
		else this.opId = null;
	}

	openOp(id: string, given: ParamValues = {}): void {
		this.opId = id;
		this.tried = false;
		this.runError = null;
		this.awaitingRun = null;
		this.open(given);
	}

	/** An operation of the first stage, from the environment's own buttons. */
	openAtSources(id: string, given: ParamValues = {}): void {
		this.stage = 0;
		this.openOp(id, given);
	}

	private open(given: ParamValues = {}): void {
		const fill: ParamValues = {};
		const names = new Set(this.params.map((p) => p.name));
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

		this.picked = this.readsSeveral ? this.usual() : [];
		this.opened = { ...this.blank(), ...fill };
		// what it is opened with is kept like a typed value when the project changes under it
		this.values = { ...this.opened, ...given };
	}

	/** The sources read unless a person says otherwise: what was measured. A model's or a table's is added by hand. */
	private usual(): string[] {
		return this.readable.filter((s) => s.class === 'field' || s.class === 'lab').map((s) => s.object);
	}

	/** Every field as the form opens: its default, what the event says, or for a choice with no default, nothing. */
	private blank(): ParamValues {
		const out = defaultValues(this.params);
		const sources = this.event?.sources.map((s) => s.object) ?? [];
		const made = this.steps.map((s) => s.made).filter(Boolean).reverse();
		for (const p of this.params) {
			if (p.type !== 'enum' || p.default !== undefined) continue;
			const options = optionsFor(p).map((o) => o.value);
			const first = (names: string[]) => names.find((name) => options.includes(name));
			if (!p.options_from) out[p.name] = '';
			else if (this.opId === ADD_SOURCE && p.name === 'source') out[p.name] = options.find((name) => !sources.includes(String(name))) ?? '';
			else if (p.name === 'source') out[p.name] = first(sources) ?? '';
			else if (p.name === 'specification') out[p.name] = first(made) ?? '';
		}
		return out;
	}

	private stageValue(): string | undefined {
		const label = this.stages[this.stage]?.name;
		const options = this.op?.params.find((p) => p.name === 'stage')?.options ?? [];
		return options.find((o) => o.label === label)?.value as string | undefined;
	}

	/** The project changed under an open form: what was typed stays, and an object that is gone does not. */
	private keepForm(): void {
		const typed = Object.fromEntries(this.formParams.filter((p) => this.values[p.name] !== this.opened[p.name] && !validate(p, this.values[p.name])).map((p) => [p.name, this.values[p.name]]));
		const picked = this.picked;
		this.open();
		this.values = { ...this.values, ...typed };
		if (this.readsSeveral) this.picked = picked.filter((name) => this.readable.some((s) => s.object === name));
	}

	/** The display system changed: what was typed is the same amount in the new units, and what was not is the default in them. */
	unitsChanged(ratio: number | null, ratios: Record<string, number>): void {
		const op = this.op;
		if (!op) return;
		const typed = Object.keys(this.values).filter((name) => this.values[name] !== this.opened[name]);
		let next = { ...this.values };
		if (ratio !== null) next = rescaled(op.params, next, ratio);
		next = rescaledQuantities(op.params, next, ratios);
		const picked = this.picked;
		this.open();
		this.picked = picked;
		this.values = { ...this.values, ...Object.fromEntries(typed.map((name) => [name, next[name]])) };
	}

	reset(): void {
		this.tried = false;
		this.runError = null;
		this.open();
	}

	togglePicked(name: string): void {
		const on = this.picked.includes(name) ? this.picked.filter((n) => n !== name) : [...this.picked, name];
		// in the event's order, whichever was ticked first
		this.picked = this.readable.map((s) => s.object).filter((n) => on.includes(n));
	}

	/** The workspace left: a file still being chosen for From a Run is not waited on. */
	leave(): void {
		this.awaitingRun = null;
	}

	/** Open Accept a Finding on one that waits. */
	acceptFinding(finding: string): void {
		this.stage = Math.max(0, this.stages.findIndex((s) => s.operations.includes(ACCEPT)));
		this.openOp(ACCEPT, { finding });
	}

	/** Fill each field the service can suggest a value for. */
	async suggest(): Promise<void> {
		for (const p of this.formParams.filter((each) => each.suggest)) {
			try {
				const res = await this.app.analysis.request<{ value: number }>(p.suggest!, { ...this.values });
				this.values = { ...this.values, [p.name]: res.value };
				this.runError = null;
			} catch (err) {
				this.runError = message(err);
				return;
			}
		}
	}

	async run(preview = false): Promise<void> {
		const op = this.op;
		if (!op || this.running || (preview && !this.canPreview)) return;
		this.tried = true;
		if (Object.keys(this.errors).length) return;
		if (this.readsSeveral && !this.picked.length) {
			this.runError = 'Pick at least one source.';
			return;
		}
		const shown = [...this.formParams, ...this.params.filter((p) => this.filled.has(p.name))];
		const params = sentParams(shown, this.opened, this.values, this.filled);
		if (this.readsSeveral) {
			params.source = this.picked[0];
			// one source is what the operation reads by default
			if (this.picked.length > 1) params.more = this.picked.slice(1).join('\n');
		}
		if (op.commits) params[op.commits] = !preview;
		this.running = true;
		this.runError = null;
		try {
			const before = new Set(this.objects.map((o) => o.name));
			const res = await this.app.analysis.request<OpResult>('op.run', { op: op.id, params, ...(preview && op.previews && !op.commits ? { preview: true } : {}) });
			this.tried = false;
			this.result = res.views.length ? { title: preview ? `${op.title}, preview` : op.title, views: res.views } : null;
			if (preview) return;
			// what was made or named is what the workspace is on next
			const added = (res.project?.objects ?? []).filter((o) => !before.has(o.name));
			const life = added.find((o) => o.kind === 'environment');
			const record = added.find((o) => o.derives);
			if (life) this.environmentName = life.name;
			if (op.id === ADD_EVENT) this.eventName = String(params.event).trim();
			if (record) this.recordName = record.name;
			// a reading keeps its form as it was typed; after a change the stage opens again, at
			// Sources on what the event still lacks
			if (op.id === ACCEPT || (res.project && JSON.stringify(res.project.objects) !== JSON.stringify(this.objects))) {
				if (this.stage === 0 || op.id === ACCEPT) this.opId = null;
				else this.openOp(op.id);
			}
			if (res.project) this.app.project.apply(res.project);
			else void this.refresh();
		} catch (err) {
			this.runError = message(err);
		} finally {
			this.running = false;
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
