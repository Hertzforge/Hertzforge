/**
 * Shell state: the two service clients, the catalog, and each live workspace's working state.
 * Workspace components mount and unmount as the user moves; their state lives here so nothing
 * is lost on the way back.
 */

import { TestFrom } from '$lib/acquire/setupFiles/testFrom.svelte';
import { standNow } from '$lib/acquire/setupFiles/setupFilesOf';
import { ProjectTests } from './projectTests.svelte';
import { nameSaid } from '$lib/project/runNames';
import type { SetupModule } from '$lib/acquire/setupFiles/setupFile';
import { setEntryUnits } from '$lib/acquire/entryUnits.svelte';
import { SERIES_RUN, type RunStores } from './liveRun';
import { untrack } from 'svelte';
import { DisplayState } from '$lib/acquire/display/display.svelte';
import { syncWithRetry, type Syncable } from '$lib/acquire/syncRetry';
import { pairsText, togglePick } from '$lib/viz/macBars';
import { setSpanAsker } from '$lib/viz/spanSource';
import { askToReplace, chooseFiles, chooseFolder, chooseObjectFile, chooseSavePath, confirmFirst as askFirst, discardUnsaved, hasFileMenu, hasNativeFiles, openingOrder, opensOnDrop, pastedFiles, sendFile, startDragOut } from '$lib/project/files';
import { fileIn, forgetProject, recentProjects, rememberProject, savedUnits, type Recent } from '$lib/project/recent';
import { projectName } from '$lib/project/names';
import { MOCK_RECENTS } from '$lib/protocol/mock/project';
import { deletionQuestion, restsInSummary, saidToRest, type RestsOn } from '$lib/project/restsOn';
import { StationPerson } from './station.svelte';
import { labelsToPaste, pasteParams, pickedDofs } from '$lib/project/dofLabels';
import { panes, PANES_KEY } from '$lib/shell/pane/panes.svelte';
import { EMPTY, clickGroup, clickObject, clickPart, clickRecord, clickRecords, partForService, pruned, renamed, type Modifiers, type Selection } from '$lib/project/selection';
import { AcquireState } from '$lib/acquire/store.svelte';
import { RunOpen } from '$lib/acquire/runOpen.svelte';
import { RunFiles } from './runFiles.svelte';
import { MimoState } from '$lib/acquire/mimo/mimoStore.svelte';
import { notesOf } from '$lib/project/importNotes';
import { MimoViewsState } from '$lib/acquire/mimo/views/mimoViews.svelte';
import { ShockStore } from '$lib/acquire/shock/shockStore.svelte';
import { ShockViewsState } from '$lib/acquire/shock/shockViews.svelte';
import { MimoShockStore } from '$lib/acquire/mimoshock/msStore.svelte';
import { MsViewsState } from '$lib/acquire/mimoshock/msViews.svelte';
import { MimoSineStore } from '$lib/acquire/mimosine/msineStore.svelte';
import { MsineViewsState } from '$lib/acquire/mimosine/msineViews.svelte';
import { MimoMixedStore } from '$lib/acquire/mimomixed/mmixStore.svelte';
import { MmixViewsState } from '$lib/acquire/mimomixed/mmixViews.svelte';
import { HeldMimoState } from '$lib/acquire/series/heldMimo.svelte';
import { SeriesStore } from '$lib/acquire/series/seriesStore.svelte';
import { MimoTwrStore } from '$lib/acquire/mimotwr/mtwrStore.svelte';
import { MtwrViewsState } from '$lib/acquire/mimotwr/mtwrViews.svelte';
import { SrsStore } from '$lib/acquire/srs/srsStore.svelte';
import { SrsViewsState } from '$lib/acquire/srs/srsViews.svelte';
import { SineStore } from '$lib/acquire/sine/sineStore.svelte';
import { SineViewsState } from '$lib/acquire/sine/sineViews.svelte';
import { MixedStore } from '$lib/acquire/mixed/mixedStore.svelte';
import { MixedViewsState } from '$lib/acquire/mixed/mixedViews.svelte';
import { floorBand } from '$lib/acquire/mixed/mixedBand';
import { TwrStore } from '$lib/acquire/twr/twrStore.svelte';
import { TwrViewsState } from '$lib/acquire/twr/twrViews.svelte';
import { ExplorerStore } from '$lib/acquire/explorer/explorerStore.svelte';
import { ExplorerViewsState } from '$lib/acquire/explorer/explorerViews.svelte';
import { RecorderStore } from '$lib/acquire/recorder/recorderStore.svelte';
import { RecorderViewsState } from '$lib/acquire/recorder/recorderViews.svelte';
import { PlaybackStore } from '$lib/acquire/playback/playbackStore.svelte';
import { PlaybackViewsState } from '$lib/acquire/playback/playbackViews.svelte';
import { ModalTestStore } from '$lib/acquire/modal_test/modalTestStore.svelte';
import { ModelFinderStore } from '$lib/acquire/modelfinder/finderStore.svelte';
import { CalibrateStore } from '$lib/acquire/calibrate/calibrateStore.svelte';
import { SensorCalibrateStore } from '$lib/acquire/calibrate/sensorCalibrateStore.svelte';
import { draggedEdges, gridFigures } from '$lib/viz/keptSpan';
import { liveTestOf, TestTypeView, type LiveTest, type TestTypeId } from '$lib/acquire/testTypes.svelte';
import { RequestError, ServiceClient } from '$lib/protocol/client.svelte';
import { createAnalysisServer } from '$lib/protocol/mock/analysis';
import { createControlServer } from '$lib/protocol/mock/control';
import { openerMock, shareMock } from '$lib/protocol/mock/shared';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { ActionRow, Actions, ElementColors, ElementMax, ExportFormat, Region, ShapeView, ProjectChildren, ShowPrefs, Shown,
	Catalog,
	OperationDescriptor,
	OpResult,
	ParamDescriptor,
	ParamOption,
	FitStateView,
	ProjectProgress,
	UnitsTables,
	DescribedFile,
	ProjectDetails,
	ProjectSummary,
	ImportAnswer,
	ImportQuestion,
	ReportEditor,
	ReportPageData,
	ReportTemplates,
	TableEdit,
	TableView,
	View,
	AddedRun, SeatRequest, Workspace, MatrixView } from '$lib/protocol/types';
import { asSentence, putRight, refusedFields } from '$lib/forms/told';
import { defaultValues, hasObjectsFor, holdsNothing, objectKinds, objectVerb, reconcile, sendable, shownNow, rescaled, rescaledQuantities, validateAll, waitsFor, withFieldWords, withDisplayLengths, withDisplayQuantities, withObjects, withSettings, withUnitsSent, type DisplayUnit, type ParamValues } from '$lib/forms/params';
import { baseName, confirmFirst, desktopRunFiles, printsInBrowser } from '$lib/project/files';
import { RunLogState } from '$lib/runlog/store.svelte';
import { ownStorage } from './frameStorage';
import { pageSession } from './pageSession';
import { tell } from '$lib/shell/ask.svelte';
import { LandingState, startsAtLanding } from './landing.svelte';
import { addressOf, isMove, placeAt, type Place } from './places';
import { readConfig, type ShellConfig } from './config';
import { askMatrix } from '$lib/viz/askMatrix';
import type { SpecMatrix } from '$lib/viz/specMatrix';
import { ANALYSIS, canOpen, moduleOf, offeredIn, shownWorkspaces, SPECIFY, STUDIES, workspaceInfo, type WorkspaceInfo } from './workspaces';
import { SpecifyState } from './specify.svelte';
import { asksCount, COUNT_WORDS, needed, withBlanks } from './specifyForm';
import { keepSpecifyShown, specifyShown } from './specifySetting';

/** The options a row offers by name for a param that has none of its own, valued as the param is typed. */
export function offered(param: ParamDescriptor, words: Record<string, string>): ParamOption[] {
	const numeric = param.type === 'integer' || param.type === 'number';
	return Object.entries(words).map(([value, label]) => ({ value: numeric ? Number(value) : value, label }));
}

function message(err: unknown): string {
	if (err instanceof RequestError) return err.message;
	if (err instanceof Error) return err.message;
	return String(err);
}

/** Which objects are picked, in whatever order they were picked. */
function objectsKey(objects: string[]): string {
	return JSON.stringify([...objects].sort());
}

/**
 * Whether a row holds a param so that its form does not ask it: an object the tree's selection
 * names, a field the row leaves out, the solid a form that applies as it goes is editing. A row's
 * `roles` are asked: the objects are picked, and which plays which part is not.
 */
function heldByRow(row: ActionRow | null, p: ParamDescriptor): boolean {
	if (!row || row.roles?.includes(p.name)) return false;
	return (!!p.options_from && !!row.fill && p.name in row.fill) || (!!row.live && p.name === 'solid') || !!row.omit?.includes(p.name);
}

// ---------------------------------------------------------------------------------------------

class AnalyzeState {
	opId = $state<string | null>(null);
	/** Form values per operation id, kept while the project stays open. */
	values = $state<Record<string, ParamValues>>({});
	/** Why each suggested value is what it is, by operation and field, held with the value it was given for. */
	private suggested = $state.raw<Record<string, Record<string, { value: unknown; reason: string }>>>({});
	triedRun = $state(false);
	/** How many times Apply or Preview was stopped by a field: each brings the first of them into view. */
	stops = $state(0);
	running = $state(false);
	/** How far the running operation has got (`op.progress`): a total of -1 is a stage that cannot count itself. */
	opProgress = $state<{ done: number; total: number } | null>(null);
	/** The request a Suggest waits for, which reports how far it has got under that name; null with none in work. */
	suggestAsked = $state<string | null>(null);
	/** Cancel was asked of the running operation, which stops at its next report. */
	cancelling = $state(false);
	runError = $state<string | null>(null);
	/** What the tree's selection shows, in place of a result run by hand; null with nothing selected. */
	shown = $state.raw<Shown | null>(null);
	/** An element shape set's colors by the choice made on its drawing, over the ones `shown` came with: the model is not sent again and keeps moving. */
	elementColors = $state.raw<ElementColors | null>(null);
	private elementSeq = 0;
	/** The bar's choices, remembered across launches. */
	prefs = $state<ShowPrefs>(readPrefs());
	/** The tables folded down to their headers, by what they list ('Nodes', 'Solids'), so the
	 * 3-D view beside them has the frame; remembered across launches. */
	folded = $state<string[]>(readFolded());
	/** The frequency the stage's shape is read at, from the plot's cursor; null for the loudest line. */
	line = $state<number | null>(null);
	private lineTimer: ReturnType<typeof setTimeout> | null = null;
	private lineFor = '';
	/** The MAC pair the selection's stage animates, and every picked square; Add Matches keeps the picks. */
	pair = $state<{ row: number; column: number } | null>(null);
	picks = $state<{ row: number; column: number }[]>([]);
	showError = $state<string | null>(null);
	/** The selection read as the matrix of its channels, where the service says it opens as one (`offers.opens_as`). */
	matrix = $state.raw<{ name: string; held: SpecMatrix } | null>(null);
	matrixRead = $state.raw<'reading' | 'failed' | null>(null);
	/** The matrix is what is drawn, until 3D or 2D is asked for; every selection opens on it again. */
	asMatrix = $state(true);
	/** A reading run on the selection, drawn in place of what the selection shows until Back. */
	reading = $state.raw<{ title: string; views: View[]; /** The object it was run on. */ of?: string } | null>(null);
	/** What the selection can take, as the service last answered; null while nothing is selected. */
	actions = $state.raw<Actions | null>(null);
	/** Why the service could not say what the selection can take, so the table says so and does not wait. */
	actionsError = $state<string | null>(null);
	/** The operation's form is open in the action column, in place of the table. */
	formOpen = $state(false);
	/** The table's row the open form came from; null when it came from elsewhere. */
	formRow = $state<ActionRow | null>(null);
	/** The objects picked when the form opened: picking others in the tree returns to the table. */
	private formFor: string | null = null;
	/** Which of a lone shape set's views a verb asked for; null, the one selecting it shows. */
	shapeView = $state<ShapeView | null>(null);
	/** The reading drawn in place of what the selection shows, by its row's id. */
	readingId = $state<string | null>(null);
	/** The row to run once the selection it is for has been answered: a shape just added, whose form opens on it. */
	private joined: string | null = null;
	private showSeq = 0;
	private actionSeq = 0;
	/** The selection a row that `opens` was last opened for: closed with Back, it stays closed until the selection changes. */
	private openedFor: string | null = null;

	constructor(private readonly app: AppState) {
		app.analysis.on('op.progress', (data) => {
			const d = data as unknown as { op: string; done: number; total: number };
			if ((this.running && d.op === this.opId) || (this.suggestAsked !== null && d.op === this.suggestAsked)) this.opProgress = { done: d.done, total: d.total };
		});
	}

	/** Tools follow the data: only the operations with an object in the project to run on. */
	get tools(): OperationDescriptor[] {
		if (!this.onProject) return [];
		return (this.app.catalog?.operations ?? []).filter((o) => hasObjectsFor(this.paramsOf(o)));
	}

	get op(): OperationDescriptor | null {
		return this.tools.find((o) => o.id === this.opId) ?? null;
	}

	/** Whether there is a project to work on. */
	get onProject(): boolean {
		return this.app.project.summary !== null;
	}

	/** The service's descriptors say which numbers may be left blank. */
	private get saysBlank(): boolean {
		return !!this.app.catalog?.operations.some((o) => o.params.some((p) => p.blank_ok));
	}

	/** An operation's params as the form shows them: object params list the project's objects. */
	paramsOf(op: OperationDescriptor): ParamDescriptor[] {
		let params = withObjects(withBlanks(op.id, op.params, this.saysBlank), this.app.project.summary?.objects ?? []);
		if (op.params.some((p) => p.quantity)) params = withDisplayQuantities(params, this.app.units.quantities);
		const length = this.app.units.length;
		if (!length || !op.params.some((p) => p.length)) return params;
		return withDisplayLengths(params, this.undefinedGeometry(op) ? null : length.unit);
	}

	/**
	 * Whether the geometry an operation's lengths are typed on has no units, its numbers its own: the
	 * form's geometry, or else the one the first object it names is drawn on, as the service takes them.
	 */
	private undefinedGeometry(op: OperationDescriptor): boolean {
		const summary = this.app.project.summary;
		const objects = summary?.objects ?? [];
		const values = this.values[op.id] ?? {};
		const named = 'geometry' in values ? [values.geometry] : op.params.filter((p) => p.options_from).map((p) => values[p.name]);
		for (const name of named) {
			const obj = objects.find((o) => o.name === name);
			if (!obj) continue;
			const geometry =
				obj.kind === 'geometry' ? obj : (objects.find((o) => o.kind === 'geometry' && o.groups.some((g) => obj.groups.includes(g))) ?? objects.find((o) => o.name === summary?.active_geometry));
			if (geometry) return geometry.units_defined === false;
		}
		return false;
	}

	/**
	 * The display system changed: each form holds the same lengths, and the same amount of each
	 * quantity, in the new units (`ratio` and `ratios`: the old unit in the new), and what is
	 * drawn is drawn again in them.
	 */
	unitsChanged(ratio: number | null, ratios: Record<string, number>): void {
		const next = { ...this.values };
		for (const op of this.app.catalog?.operations ?? []) {
			if (!next[op.id]) continue;
			// a geometry with no units has lengths of its own, and nothing else
			if (ratio !== null && !this.undefinedGeometry(op) && op.params.some((p) => p.length)) {
				// a field that is an angle for what the form holds keeps its number, in a closed form too
				next[op.id] = rescaled(withFieldWords(op.params, this.fieldsOf[op.id], next[op.id]), next[op.id], ratio);
			}
			if (op.params.some((p) => p.quantity)) next[op.id] = rescaledQuantities(op.params, next[op.id], ratios);
		}
		this.values = next;
		// the same selection is read again, so its line, picks and Projection stay; a reading that
		// was applied stays as it was answered, since running it again could change the project,
		// but a preview only reads a copy and is asked for again
		void this.showSelection(true, true);
		if (this.reading && this.reading === this.previewDrawn) {
			this.forgetPreview();
			this.followPreview();
		}
	}

	get params(): ParamDescriptor[] {
		return this.op ? this.paramsOf(this.op) : [];
	}

	/** What the form asks: not the objects the selection already filled, and of a format only those the object can be written in. */
	/** The open form's name: a solid's Add, opened on a solid already made, is its Edit. */
	get formTitle(): string {
		const title = this.op?.title ?? '';
		return this.formRow?.live ? title.replace(/^Add /, 'Edit ') : title;
	}

	/**
	 * Whether the form has a Preview button: an operation that waits to be told to go ahead,
	 * unless it opened on its preview and asks nothing that could change it.
	 */
	get previewButton(): boolean {
		const op = this.op;
		return !!op?.commits && (!op.opens_previewed || this.formParams.length > 0);
	}

	get formParams(): ParamDescriptor[] {
		const row = this.formRow;
		const values = this.currentValues;
		return withFieldWords(this.params, row?.fields, values)
			.filter((p) => shownNow(p, values, this.params))
			.filter((p) => p.name !== this.op?.commits)
			.filter((p) => !p.in_view && !heldByRow(row, p))
			.map((p) => (row?.roles?.includes(p.name) ? this.amongPicked(p) : p))
			.map((p) => (p.name === 'format' && row?.formats ? { ...p, options: row.formats.map(({ value, label }) => ({ value, label })) } : p))
			.map((p) => {
				// the row's own words for a param's options, and the options it offers: DOF Mapping's
				// ways name the two objects, and a geometry is never the one moved
				const words = row?.labels?.[p.name];
				if (words && !p.options) return { ...p, type: 'enum' as const, options: offered(p, words) };
				return words && p.options ? { ...p, options: p.options.filter((o) => String(o.value) in words).map((o) => ({ ...o, label: words[String(o.value)] })) } : p;
			});
	}

	/** An object param that takes one of the objects picked, or none: a form lists no object that is not picked. */
	private amongPicked(p: ParamDescriptor): ParamDescriptor {
		const picked = this.app.project.selection.objects;
		return { ...p, options: (p.options ?? []).filter((o) => o.value === '' || picked.includes(String(o.value))) };
	}

	get currentValues(): ParamValues {
		return (this.opId && this.values[this.opId]) || {};
	}

	/** Under each field of the form: why its value was suggested, until the value is changed. */
	get notes(): Record<string, { lead: string; text: string }> {
		const out: Record<string, { lead: string; text: string }> = {};
		for (const [name, each] of Object.entries(this.suggested[this.opId ?? ''] ?? {})) if (this.currentValues[name] === each.value && each.reason) out[name] = { lead: 'Suggested.', text: each.reason };
		return out;
	}

	/** The last run refused: the form as it was, and what the refusal names. */
	private refusedRun = $state.raw<{ of: string; words: string; detail?: Record<string, unknown> } | null>(null);
	private asRun(): string {
		return JSON.stringify([this.opId, this.currentValues]);
	}

	/** What the service refused of the form as it stands, at the fields it named. */
	get refusals(): Record<string, string> {
		const last = this.refusedRun;
		return last && this.runError === last.words && last.of === this.asRun() ? refusedFields(last.detail, this.formParams, asSentence(last.words), this.currentValues) : {};
	}

	get errors(): Record<string, string> {
		const op = this.op;
		if (!op) return {};
		return { ...this.problems, ...validateAll(this.paramsOf(op), this.currentValues) };
	}

	/** What the form cannot be sent without and does not hold yet, in words. */
	get waiting(): string | null {
		return waitsFor(this.formParams, this.currentValues, this.required);
	}

	/** The fields the form cannot run without, marked by a word before it is tried. */
	get required(): string[] {
		return this.formParams.filter(needed).map((p) => p.name);
	}

	/** Why the last press ran nothing, by the fields to put right, for the words beside the buttons; null where it ran. */
	get stopped(): string | null {
		if (!this.triedRun || this.running) return null;
		const wrong = this.errors;
		return putRight(this.formParams.filter((p) => p.name in wrong));
	}

	/** The fields the service refused, by their labels: what is wrong with each is under it. Null where the refusal names none. */
	get refusedAt(): string | null {
		const at = this.refusals;
		return putRight(this.formParams.filter((p) => p.name in at));
	}

	/** What was pressed last was Apply, and not Preview, which takes a count left blank. */
	private keeping = $state(false);

	/** What stops Apply and not Preview: how many breakpoints is a person's to say, having seen what each count costs. */
	get problems(): Record<string, string> {
		if (!this.triedRun || !this.keeping) return {};
		return Object.fromEntries(this.params.filter((p) => asksCount(p) && holdsNothing(this.currentValues[p.name])).map((p) => [p.name, COUNT_WORDS]));
	}

	/** The values as they are sent: a number left blank is not, and a field out of sight holds a value it can take. */
	private sent(op: OperationDescriptor, values: ParamValues): ParamValues {
		return withUnitsSent(this.paramsOf(op), Object.fromEntries(Object.entries(sendable(this.paramsOf(op), values)).filter(([, value]) => !holdsNothing(value))));
	}

	/** A project was opened: its tools take its objects. */
	selectProject(): void {
		this.projectChanged();
	}

	/** Per operation, its row's `fields` when its form was last filled: a closed form keeps its values, and what they are. */
	private fieldsOf: Record<string, ActionRow['fields']> = {};

	/** Per operation, the source and its settings its form was last filled from. */
	private filledFrom: Record<string, string> = {};

	/**
	 * Open the current form on its source object's settings: each `setting` param takes the value
	 * the object holds. Done again only when the source, or its settings, change, so a value typed
	 * after it stays.
	 */
	followSource(): void {
		const op = this.op;
		if (!op || !this.onProject || !op.params.some((p) => p.setting)) return;
		const values = this.currentValues;
		const source = this.app.project.summary?.objects.find((o) => o.name === values.source);
		const key = `${values.source}\u0000${JSON.stringify(source?.settings ?? {})}`;
		if (this.filledFrom[op.id] === key) return;
		this.filledFrom[op.id] = key;
		this.values = { ...this.values, [op.id]: withSettings(this.paramsOf(op), values, source) };
	}

	/** The project's objects changed: every form's object choices follow. */
	projectChanged(): void {
		if (!this.onProject) return;
		const next = { ...this.values };
		for (const op of this.tools) next[op.id] = reconcile(this.paramsOf(op), this.values[op.id]);
		this.values = next;
	}

	/** The selection changed while no workspace on show drew it. */
	private behind = false;

	/** Who draws what the tree has selected: Analysis and Specify all of it, Report what it can take, and no other workspace any of it. */
	private get readBy(): 'analysis' | 'report' | 'nobody' {
		const { workspace } = this.app;
		if (workspace === 'report') return 'report';
		return STUDIES.has(workspace) ? 'analysis' : 'nobody';
	}

	/** Another workspace is on show: read the selection made while none drew it. */
	catchUp(): void {
		if (this.behind && this.readBy !== 'nobody') void this.showSelection(false, this.reading !== null);
	}

	/**
	 * The tree's selection changed: ask the service what it shows, dropping answers overtaken by
	 * later picks. `keepReading` redraws the selection under a reading without ending it.
	 */
	async showSelection(redraw = false, keepReading = false): Promise<void> {
		const selection = this.app.project.selection;
		const seq = ++this.showSeq;
		// other objects picked return the pane to the table at once, without waiting on what
		// the service says they can take
		if (this.formOpen && !this.formFollows()) this.closeForm();
		// an open form that previews follows the selection itself (Expand, as modes are picked):
		// its preview stays until the next one is drawn, or the form closes when the selection
		// can no longer take it
		const following = this.formOpen && this.reading !== null && this.reading === this.previewDrawn;
		if (!keepReading && !following) {
			this.reading = null;
			this.readingId = null;
		}
		if (this.lineFor !== selection.objects.join('\u0000')) {
			this.lineFor = selection.objects.join('\u0000');
			this.line = null;
			this.pair = null;
			this.picks = [];
			this.shapeView = null;
			this.asMatrix = true;
			this.matrix = null;
			this.matrixRead = null;
			// each selection opens as it is: Projection is asked for again, not carried over
			if (this.prefs.projection) this.prefs = { ...this.prefs, projection: false };
			// a scale typed for one set's stress is not another's
			if (this.prefs.element_max) this.prefs = { ...this.prefs, element_max: null };
		}
		const readBy = this.readBy;
		this.behind = false;
		if (readBy !== 'analysis') {
			// drawn nowhere now: `catchUp` reads it when a workspace that draws it is on show
			this.behind = true;
			this.shown = null;
			this.showError = null;
			if (readBy === 'nobody') {
				this.actionSeq++;
				this.actions = null;
				return;
			}
		}
		// a redraw of the same selection (the Averaging form typed into) offers what it did
		if (!redraw) void this.loadActions();
		if (readBy !== 'analysis') return;
		if (!selection.objects.length || !this.app.project.summary) {
			this.shown = null;
			this.showError = null;
			return;
		}
		const coloring = this.elementPrefs;
		try {
			const res = await this.app.analysis.request<Shown>(
				'project.show',
				{
					objects: selection.objects,
					records: selection.records,
					part: partForService(selection),
					prefs: {
						flat: this.prefs.flat,
						component: this.prefs.component,
						line: this.line,
						projection: this.prefs.projection,
						limits: this.prefs.limits,
						shape_view: this.shapeView,
						values_dofs: this.prefs.values_dofs,
						values_form: this.prefs.values_form,
						arrows: this.prefs.arrows,
						arrow_role: this.prefs.arrow_role,
						drive: this.prefs.drive,
						sensors: this.prefs.sensors,
						environment: this.prefs.environment,
						table_view: this.prefs.table_view,
						tone: this.prefs.tone,
						sine_reading: this.prefs.sine_reading,
						coherence_reading: this.prefs.coherence_reading,
						quantity: this.prefs.quantity,
						...coloring,
						averaging: this.draftFor('averaging'),
						truncation: this.draftFor('truncation')
					}
				}
			);
			if (seq !== this.showSeq) return;
			this.shown = res;
			void this.readMatrix(seq);
			this.elementSeq++;
			this.elementColors = null;
			// another color chosen while this was on its way
			if (JSON.stringify(coloring) !== JSON.stringify(this.elementPrefs)) void this.drawElementColors();
			// two sets on two geometries: both are seen moving from the start, on the pair the
			// service opens on; it is shown, not picked, so Add Matches keeps only what was clicked
			const compared = res.views.find((v): v is MatrixView => v.view === 'matrix' && v.selects === 'shape3d');
			if (compared?.opens && !this.pair) this.pair = { row: compared.opens[0], column: compared.opens[1] };
			// the views bring the setting's regions themselves
			this.settingRegions = null;
			this.showError = null;
		} catch (err) {
			if (seq !== this.showSeq) return;
			this.shown = null;
			this.showError = message(err);
		}
	}

	/**
	 * What the form of a setting the history's own plot draws (`ON_PLOT`: Averaging, Truncation)
	 * holds while it is open on the one time history selected, which the service draws on that
	 * history's plot (`prefs.averaging`, `prefs.truncation`); null otherwise.
	 */
	get settingDraft(): { pref: PlotSetting; values: Record<string, unknown> } | null {
		const drawn = this.opId ? ON_PLOT[this.opId] : undefined;
		const objects = this.app.project.selection.objects;
		const values = this.currentValues;
		if (!drawn || !this.formOpen || objects.length !== 1 || values.source !== objects[0]) return null;
		const draft: Record<string, unknown> = {};
		for (const key of drawn.fields) {
			const value = values[key];
			// a field cleared, or holding no number, is left out: the service draws the history's own
			if (value === undefined || value === null || value === '' || (typeof value === 'number' && !Number.isFinite(value))) continue;
			draft[key] = value;
		}
		return { pref: drawn.pref, values: draft };
	}

	/** What `project.show` is sent for one of those settings: the open form's fields, or null when it is not the one open. */
	private draftFor(pref: PlotSetting): Record<string, unknown> | null {
		const draft = this.settingDraft;
		return draft?.pref === pref ? draft.values : null;
	}

	/**
	 * The open setting's regions drawn over the views the selection already shows, in place of the
	 * views' own regions: asked for alone as the form is typed into (`project.averaging`,
	 * `project.truncation`), so the plot is not sent or built again. Null while the views' own
	 * regions stand.
	 */
	settingRegions = $state.raw<Region[] | null>(null);
	private settingKey = 'null';
	/** The form's values as last stored on the history, so a field left unchanged stores nothing. */
	private settingStored = '';
	private settingSeq = 0;
	private settingTimer: ReturnType<typeof setTimeout> | null = null;

	/** Such a form opened, closed or typed into: once the typing rests, its regions are drawn again on the plot that is there. */
	followSetting(): void {
		const draft = this.settingDraft;
		const key = JSON.stringify(draft);
		if (key === this.settingKey) return;
		const opening = this.settingKey === 'null';
		// the form opens on what the history holds
		if (opening) this.settingStored = JSON.stringify(this.currentValues);
		this.settingKey = key;
		if (this.settingTimer) clearTimeout(this.settingTimer);
		if (draft === null) {
			// the form closed: its regions go
			this.settingSeq++;
			if (this.shown) {
				this.settingRegions = [];
				this.shown = { ...this.shown, note: '' };
			}
			return;
		}
		this.settingTimer = setTimeout(() => void this.drawSetting(), opening ? 0 : 250);
	}

	/** The regions of what the open setting's form holds, drawn over the plot that is there; the whole selection read when nothing is shown yet. */
	async drawSetting(): Promise<void> {
		const draft = this.settingDraft;
		const name = this.app.project.selection.objects[0];
		if (!draft || !name) return;
		if (!this.shown) return this.showSelection(true);
		const seq = ++this.settingSeq;
		try {
			const res = await this.app.analysis.request<{ regions: Region[]; note: string }>(`project.${draft.pref}`, { name, [draft.pref]: draft.values });
			if (seq !== this.settingSeq || !this.shown) return;
			this.settingRegions = res.regions;
			this.shown = { ...this.shown, note: res.note };
		} catch (err) {
			if (seq === this.settingSeq) this.runError = message(err);
		}
	}

	/** A draggable span on what the selection shows let go at new edges: its operation runs with them, and what it stored is drawn. */
	async spanOnSelection(drag: NonNullable<Region['drag']>, x0: number, x1: number): Promise<void> {
		this.runError = null;
		// a field being typed in keeps its own text; let go of it, so it shows what the drag stores
		if (typeof document !== 'undefined' && document.activeElement instanceof HTMLInputElement) document.activeElement.blur();
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: drag.op, params: { ...drag.params, ...draggedEdges(drag, x0, x1) } });
			// the plot is the same records: only the regions over it are drawn again, below
			if (res.project) this.app.project.apply(res.project, !this.settingDraft);
		} catch (err) {
			this.runError = message(err);
		}
		// the form takes up what the drag stored, and its regions are drawn once: a drag that was
		// refused goes back to where it was
		this.followSource();
		if (this.settingDraft) {
			this.settingKey = JSON.stringify(this.settingDraft);
			if (!this.runError) this.settingStored = JSON.stringify(this.currentValues);
			if (this.settingTimer) clearTimeout(this.settingTimer);
			const refused = this.runError;
			await this.drawSetting();
			if (refused) this.runError = refused;
		}
	}

	/** The row of the action table that runs the operation `id` on the selection, when it offers one. */
	private rowOf(id: string): ActionRow | null {
		return this.actions?.table.rows.find((r) => r.id === id) ?? null;
	}

	/** What the selection can take; the current tool stays when it still applies, else the first reading. */
	async loadActions(): Promise<void> {
		const seq = ++this.actionSeq;
		if (!this.app.project.summary || !this.app.analysis.isOpen) {
			this.actions = null;
			this.actionsError = null;
			return;
		}
		const selection = this.app.project.selection;
		try {
			const res = await this.app.analysis.request<Actions>(
				'project.actions',
				{ objects: selection.objects, records: selection.records, part: partForService(selection) }
			);
			if (seq !== this.actionSeq) return;
			this.actions = res;
			this.actionsError = null;
			if (!this.onProject) return;
			const rows = res.table.rows;
			if (this.joined) {
				const row = rows.find((r) => r.id === this.joined);
				this.joined = null;
				if (row?.ready) void this.perform(row);
				return;
			}
			// an open form follows picks under the objects it opened on (records, modes, parts;
			// `showSelection` closes it when others are picked) while the selection can still take
			// it; only what the selection now fills differently is filled again, so a value typed stays
			if (this.formOpen) {
				const row = rows.find((r) => r.id === this.opId && r.ready);
				if (row) this.followRow(row);
				else this.closeForm();
			}
			// a form that opens with its object (a comparison's Scores) is opened once per selection,
			// so the views come with their settings beside them and Back is not undone by a pick
			const picked = JSON.stringify(selection.objects);
			if (picked !== this.openedFor) {
				this.openedFor = picked;
				const opens = rows.find((r) => r.opens && r.ready && offeredIn(r, this.app.workspace));
				if (opens && !this.formOpen) void this.perform(opens);
			}
		} catch (err) {
			if (seq !== this.actionSeq) return;
			this.actions = null;
			this.actionsError = message(err);
		}
	}

	/** One of a lone shape set's views takes the frame; null is the one selecting it shows. */
	private showShapeView(view: ShapeView | null): void {
		this.shapeView = view;
		this.pair = null;
		this.picks = [];
		void this.showSelection();
	}

	/** A row of the action table, clicked. */
	async perform(row: ActionRow): Promise<void> {
		if (!row.ready) return;
		if (row.picks) {
			// an act that picks (Drive Points): what it picks is shown, and stays picked; one that
			// also draws a reading of them (Reciprocal Pairs) goes on to open it
			this.app.project.pickRecords(row.picks);
			if (!row.shows) return;
		}
		if (row.instant && row.part && row.fill?.geometry) {
			await this.addThenEdit(row);
			return;
		}
		if (row.instant) {
			// made at once with its defaults; what it adds is picked in the tree
			this.openRow(row);
			await this.run();
			return;
		}
		if (row.kind === 'default') {
			this.endReading();
			if (this.shapeView) this.showShapeView(null);
			return;
		}
		if (row.id.startsWith('show.')) {
			this.showShapeView(row.id.slice('show.'.length) as ShapeView);
			return;
		}
		if (row.kind === 'self') {
			await this.app.project.ownAct(row.id);
			return;
		}
		if (row.formats && hasNativeFiles()) {
			await this.exportObject(row, row.formats);
			return;
		}
		this.openRow(row);
		const op = this.op;
		if (!op) return;
		// a field the row fills is asked for nothing only when the form hides it: an object, or
		// one the row omits. A value it opens on, such as a projection's distance, is still asked
		const fill = row.fill ?? {};
		const asks = this.paramsOf(op).filter((p) => !p.in_view && !(p.name in fill && !row.roles?.includes(p.name) && (p.options_from || row.omit?.includes(p.name))));
		// a form that applies as it goes is filled in full and opens all the same
		if (asks.length || row.live) this.openForm();
		else await this.run();
		// a reading with no Apply is drawn as its form opens
		if (this.formOpen && row.shows) await this.run();
		// a preview that is quick and asks nothing is shown as the form opens
		if (this.formOpen && op.commits && op.opens_previewed) await this.run(true);
	}

	/** A row's operation, filled from the selection, with a format the object can be written in. */
	private openRow(row: ActionRow): void {
		this.fillFrom(row, row.fill ?? {});
		this.holdRow(row);
	}

	private holdRow(row: ActionRow): void {
		this.formRow = row;
		this.fieldsOf[row.id] = row.fields;
	}

	/** A row's operation takes `fill`, and holds a format the row's object can be written in. */
	private fillFrom(row: ActionRow, fill: Record<string, string>): void {
		this.pickAction({ id: row.id, fill });
		const formats = row.formats;
		if (formats && !formats.some((f) => f.value === this.currentValues.format)) {
			this.pickAction({ id: row.id, fill: { format: formats[0].value } });
		}
	}

	/**
	 * A choice the row offers by name holds one of them: where the form holds none of them, `fill`
	 * takes the one the row fills, or else the first it offers.
	 */
	private keepOffered(row: ActionRow, fill: Record<string, string>): void {
		for (const [key, words] of Object.entries(row.labels ?? {})) {
			const param = this.op?.params.find((p) => p.name === key);
			if (param && !param.options && !(String(this.currentValues[key]) in words) && !(key in fill)) fill[key] = row.fill?.[key] ?? Object.keys(words)[0];
		}
	}

	/**
	 * The open form's row as the actions now give it: the fields it fills differently from before
	 * are filled, so a value typed stays; and every field it fills when it reads another object
	 * of those picked, so the Averaging form shows the frames of the history it now reads and not
	 * a value typed for the last one.
	 */
	private followRow(row: ActionRow): void {
		const was = this.formRow?.id === row.id ? (this.formRow.fill ?? {}) : {};
		const given = row.fill ?? {};
		const moved = (this.op?.params ?? []).some((p) => p.options_from?.startsWith('objects:') && p.name in given && was[p.name] !== given[p.name]);
		const fill = moved ? { ...given } : Object.fromEntries(Object.entries(given).filter(([key, text]) => was[key] !== text));
		// a record no longer picked gives way to the first that is
		this.keepOffered(row, fill);
		const before = JSON.stringify(this.currentValues);
		this.pickAction({ id: row.id, fill });
		this.holdRow(row);
		// a reading with no Apply follows the picks: drawn again when they change what it reads
		if (row.shows && JSON.stringify(this.currentValues) !== before) void this.run();
	}

	/** Export in the desktop app: the native save window says where and in which format. */
	private async exportObject(row: ActionRow, formats: ExportFormat[]): Promise<void> {
		this.runError = null;
		try {
			const chosen = await chooseObjectFile(row.fill?.object ?? '', formats);
			if (!chosen) return;
			this.pickAction({ id: row.id, fill: { ...row.fill, format: chosen.format, path: chosen.path, units: 'display', creator: '' } });
			await this.run();
		} catch (err) {
			this.runError = message(err);
		}
	}

	/**
	 * A shape added at once with what its row is filled with, then picked in the tree with its
	 * form open, which edits it from then on (Brandon, 2026-11-10: adding and editing are one).
	 */
	private async addThenEdit(row: ActionRow): Promise<void> {
		const p = this.app.project;
		const geometry = row.fill?.geometry;
		if (!geometry) return;
		const ids = (): number[] => {
			const held = p.children[geometry];
			return held?.kind === 'geometry' ? held.solids.map((s) => s.id) : [];
		};
		const before = new Set(ids());
		this.runError = null;
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: row.id, params: row.fill ?? {} });
			if (res.project) p.apply(res.project);
			await p.loadChildren(geometry);
		} catch (err) {
			this.runError = message(err);
			return;
		}
		const made = ids().find((id) => !before.has(id));
		if (made === undefined) return;
		this.joined = row.id;
		p.clickPart(geometry, 'solid', made);
	}

	/** A form that applies as it goes (`live`): what it holds now is run, and it is filled again from what the change left. */
	async applyLive(): Promise<void> {
		if (this.opId && this.opId in ON_PLOT) {
			// the setting is stored as it stands, and drawn on the plot that is there. An operation
			// that also makes something (Truncation) stores it when run without its go-ahead
			const now = JSON.stringify(this.currentValues);
			if (now === this.settingStored) return;
			await this.run(!!this.op?.commits);
			if (!this.runError && !Object.keys(this.errors).length) this.settingStored = JSON.stringify(this.currentValues);
			return;
		}
		await this.run();
		await this.loadActions();
	}

	/** The current operation's form takes the action pane, on the objects picked now. */
	openForm(): void {
		this.formOpen = true;
		this.formFor = objectsKey(this.app.project.selection.objects);
	}

	/**
	 * Whether the objects picked are still those the open form opened on. Picks under them
	 * (records, modes, parts) keep it; any other object picked, added or left out returns the
	 * pane to the table, so it always offers what the selection can take. Element groups picked
	 * beside the objects bring their geometry into the selection, and that keeps it too:
	 * `loadActions` closes a form whose operation takes no groups.
	 */
	private formFollows(): boolean {
		const { objects, part } = this.app.project.selection;
		if (this.formFor === objectsKey(objects)) return true;
		return part?.kind === 'group' && this.formFor === objectsKey(objects.filter((name) => name !== part.name));
	}

	/** Back from a form to the table; a preview it had drawn goes with it, since nothing ran. */
	closeForm(): void {
		this.formOpen = false;
		this.formFor = null;
		this.formRow = null;
		this.runError = null;
		this.triedRun = false;
		this.forgetPreview();
		this.dropPreview();
	}

	/** A row chosen in the action table: its tool, with the selection filled into its params. */
	pickAction(entry: { id: string; fill: Record<string, string> }): void {
		if (this.opId !== entry.id) this.selectOp(entry.id);
		const op = this.op;
		if (!op) return;
		const values = { ...this.currentValues };
		let changed = false;
		for (const [key, text] of Object.entries(entry.fill)) {
			const type = op.params.find((p) => p.name === key)?.type;
			// a row fills its params as text: a number's digits, a boolean's 'true' or 'false'
			const value = type === 'integer' || type === 'number' ? Number(text) : type === 'boolean' ? text === 'true' : text;
			if (values[key] !== value) {
				values[key] = value;
				changed = true;
			}
		}
		if (changed) this.values = { ...this.values, [op.id]: values };
	}

	/**
	 * The frequency line on the plot beside a stage that reads at a line, dragged or clicked to
	 * `frequency`: the line moves at once and the stage follows once it rests. It stays where it
	 * was put when the pointer leaves the plot; following the hover moved it on the way out.
	 */
	moveLine(frequency: number): void {
		if (this.line === frequency) return;
		this.line = frequency;
		if (this.lineTimer) clearTimeout(this.lineTimer);
		this.lineTimer = setTimeout(() => {
			this.lineTimer = null;
			void this.showSelection();
		}, 150);
	}

	/** Where the frequency line beside a stage that reads at a line stands: where it was put, or the line the stage was drawn at. */
	get stageLine(): number | null {
		return this.line ?? this.shownLine();
	}

	/** The frequency the stage that reads at the cursor's line is drawn at; null with no such stage. */
	private shownLine(): number | null {
		for (const view of this.shown?.views ?? []) {
			if (view.view === 'shape3d' && view.cursor === 'frequency') return view.modes[0]?.frequency_hz ?? null;
		}
		return null;
	}

	private get elementPrefs(): Pick<ShowPrefs, 'element_color' | 'element_max'> {
		return { element_color: this.prefs.element_color, element_max: this.prefs.element_max };
	}

	/** Color the elements drawn by another stress or strain: kept for the next set too. A scale typed for the last one goes, since it is another quantity's. */
	colorElements(choice: string): void {
		this.prefs = { ...this.prefs, element_color: choice, element_max: null };
		this.keepPrefs();
		void this.drawElementColors();
	}

	/** The top of the elements' color scale, typed beside it; null for the largest value shown. */
	scaleElements(max: ElementMax): void {
		this.prefs = { ...this.prefs, element_max: max };
		void this.drawElementColors();
	}

	/** The elements' colors by what is chosen now, put on the drawing that is there (`project.element_values`). */
	private async drawElementColors(): Promise<void> {
		const selection = this.app.project.selection;
		const seq = ++this.elementSeq;
		try {
			const res = await this.app.analysis.request<{ element_values: ElementColors }>('project.element_values', {
				objects: selection.objects,
				records: selection.records,
				part: partForService(selection),
				prefs: this.elementPrefs
			});
			if (seq === this.elementSeq) this.elementColors = res.element_values;
		} catch {
			// objects drawn each on its own (two sets, or a set and a history it cannot play) have
			// no one set of colors to ask for: the selection is drawn again by the new choice,
			// which also says why a scale typed was refused
			if (seq === this.elementSeq) void this.showSelection();
		}
	}

	private keepPrefs(): void {
		try {
			localStorage.setItem(PREFS_KEY, JSON.stringify(this.prefs));
		} catch {
			// kept for this session only
		}
	}

	/** Read the selection as the matrix the service says it opens as; one that cannot be is drawn as its records. */
	private async readMatrix(seq: number): Promise<void> {
		const name = this.app.project.selection.objects[0];
		if (this.shown?.offers?.opens_as !== 'matrix_grid') {
			this.matrix = null;
			this.matrixRead = null;
			return;
		}
		if (this.matrix?.name !== name) this.matrixRead = 'reading';
		try {
			const held = await askMatrix((method, params) => this.app.analysis.request(method, params), name);
			if (seq !== this.showSeq) return;
			this.matrix = held && { name, held };
			this.matrixRead = held ? null : 'failed';
		} catch {
			if (seq !== this.showSeq) return;
			this.matrix = null;
			this.matrixRead = 'failed';
		}
	}

	/** How a selection is drawn: its matrix, its records in depth, or flat. */
	drawAs(form: 'matrix' | '3d' | 'flat'): void {
		this.asMatrix = form === 'matrix';
		if (form !== 'matrix' && this.prefs.flat !== (form === 'flat')) this.setPref('flat', form === 'flat');
	}

	/** One of the bar's choices changed: kept, and the selection read again. */
	setPref<K extends keyof ShowPrefs>(key: K, value: ShowPrefs[K]): void {
		// moving the force is the same question asked of another point: the line shown is kept,
		// where a cursor never moved would leave each force at its own strongest line
		if (key === 'drive' && this.line === null) this.line = this.shownLine();
		this.prefs = { ...this.prefs, [key]: value };
		this.keepPrefs();
		// the shell's own choices redraw what is already here; the rest are the service's to answer.
		// A reading on show stays: its own 3D/2D toggle sets `flat` too
		if (key !== 'bars') void this.showSelection(false, this.reading !== null);
	}

	/** A MAC square clicked: picked alone, or toggled among the picks with the modifier; the last picked animates. */
	pickCell(cell: { row: number; column: number }, extend = false): void {
		const next = togglePick(this.picks, cell, extend);
		this.picks = next.picks;
		this.pair = next.active;
	}

	/** The matrix the selection shows, when it compares two sets. */
	get comparison(): MatrixView | null {
		const m = this.shown?.views.find((v): v is MatrixView => v.view === 'matrix' && v.selects === 'shape3d' && v.rows.label !== v.columns.label);
		return m ?? null;
	}

	/** The picked squares kept as matched modes of the two sets (`project.add_matches`); the marks follow. */
	async addMatches(): Promise<void> {
		const m = this.comparison;
		if (!m || !this.picks.length) return;
		const done = await this.app.project.act('Adding matches', 'project.add_matches', {
			first: m.rows.label,
			second: m.columns.label.replace(/, projected$/, ''),
			pairs: pairsText(this.picks, m.rows.indices, m.columns.indices)
		});
		if (done) void this.showSelection();
	}

	/** Back from a reading to what the selection shows. */
	endReading(): void {
		this.reading = null;
		this.readingId = null;
	}

	/** A reading's own control changed (a waterfall's quantity): run it again with the patch. */
	async rerunReading(patch: ParamValues): Promise<void> {
		const op = this.op;
		if (!op || !this.reading) return;
		this.values = { ...this.values, [op.id]: { ...this.currentValues, ...patch } };
		await this.run();
	}

	/**
	 * A span on a reading's plot let go at new edges (a band dragged on a preview): the form's fields
	 * the span names take them, and the reading is drawn again from them. An operation that commits
	 * is previewed, never applied, by a drag. A span of another operation than the one open (a shock
	 * window on the Shocks reading, moved by Mark Shock) has no fields here to take the edges: that
	 * operation is run with them, and the views it answers with take the reading's place. It is left
	 * on the reading of an operation that waits to be told, which may be a preview: what a preview
	 * shows is not stored, and a span run from it would be.
	 */
	async spanOnReading(drag: NonNullable<Region['drag']>, x0: number, x1: number, grid?: Region['grid']): Promise<void> {
		const op = this.op;
		if (!this.reading) return;
		if (drag.op !== op?.id) {
			if (!op?.commits) await this.pickInReading({ op: drag.op, params: drag.params }, draggedEdges(drag, x0, x1));
			return;
		}
		// the span is let go: what was asked for while it moved is not drawn over the answer
		this.liveSeq++;
		this.liveNext = null;
		// four figures: an edge let go on a plot is not known closer, and the field shows what was
		// sent; an edge on a grid of lines keeps as many more as stay between the same two lines
		const edge = (x: number) => (grid ? gridFigures(grid, x) : Number(x.toPrecision(4)));
		const patch = { ...drag.params, ...draggedEdges(drag, edge(x0), edge(x1)) } as ParamValues;
		this.values = { ...this.values, [op.id]: { ...this.currentValues, ...patch } };
		await this.run(!!op.commits);
		// a form that previews as it is typed has now drawn what it holds: the same preview is not
		// asked for again, and Back takes it off the stage as it does any preview
		if (op.previews && this.reading && !this.runError) {
			this.stopPreview();
			this.previewKey = `${op.id}\u0000${JSON.stringify(this.currentValues)}`;
			this.previewDrawn = this.reading;
		}
	}

	/** The span last reported moving, while the reading asked for it is still out. */
	private liveNext: { view: number; drag: NonNullable<Region['drag']>; x0: number; x1: number } | null = null;
	private liveBusy = false;
	private liveSeq = 0;

	/**
	 * A span on a reading's plot moved, still held, over the view at `view` in the reading: when
	 * the span names a reading to draw while it moves (`drag.live`), that reading is run with the
	 * edges as they stand and its curves are drawn in place of the view's, whose axes and regions
	 * stay. One request is out at a time, and the newest edges go next, so the curves keep up
	 * with the pointer however fast it moves.
	 */
	spanMovingOnReading(view: number, drag: NonNullable<Region['drag']>, x0: number, x1: number): void {
		if (!drag.live || !this.reading) return;
		this.liveNext = { view, drag, x0, x1 };
		if (!this.liveBusy) void this.drawLive();
	}

	private async drawLive(): Promise<void> {
		this.liveBusy = true;
		try {
			while (this.liveNext) {
				const { view, drag, x0, x1 } = this.liveNext;
				this.liveNext = null;
				const seq = this.liveSeq;
				try {
					const res = await this.app.analysis.request<OpResult>('op.run', { op: drag.live!.op, params: { ...drag.live!.params, ...draggedEdges(drag, x0, x1) } });
					const got = res.views.find((v) => v.view === 'spectrum');
					const was = this.reading;
					const at = was?.views[view];
					if (seq !== this.liveSeq || !got || got.view !== 'spectrum' || !was || at?.view !== 'spectrum') continue;
					this.reading = { ...was, views: was.views.map((v, i) => (i === view ? { ...at, series: got.series } : v)) };
					if (was === this.previewDrawn) this.previewDrawn = this.reading;
				} catch {
					// an edge passing through a place the reading refuses: the curves stay until it moves on
				}
			}
		} finally {
			this.liveBusy = false;
		}
	}

	private previewTimer: ReturnType<typeof setTimeout> | null = null;
	private previewKey = '';
	private previewSeq = 0;
	/** The reading that is a preview, while it is the one drawn. */
	private previewDrawn: AnalyzeState['reading'] = null;

	/** Nothing still to come from a preview asked for. */
	private stopPreview(): void {
		if (this.previewTimer) clearTimeout(this.previewTimer);
		this.previewTimer = null;
		this.previewSeq++;
	}

	/** As `stopPreview`, and the same values typed again preview again. */
	private forgetPreview(): void {
		this.stopPreview();
		this.previewKey = '';
	}

	private dropPreview(): void {
		if (this.reading && this.reading === this.previewDrawn) this.endReading();
		this.previewDrawn = null;
	}

	/** Every field the form asks still holds what it opened on: what its row filled in, or else its default. */
	private untouched(op: OperationDescriptor, values: ParamValues): boolean {
		const defaults = defaultValues(this.paramsOf(op));
		const filled = this.formRow?.fill ?? {};
		// a filled field changed is typed into, as any other: Project's direction turned the way that cannot be made says why
		return this.formParams.every((p) => (p.name in filled ? String(values[p.name]) === filled[p.name] : Object.is(values[p.name], defaults[p.name])));
	}

	/** A form that previews, typed into: once the typing rests, what it would do is drawn, on a copy. */
	followPreview(): void {
		const open = this.formOpen;
		const op = this.op;
		const values = this.currentValues;
		if (!open || !op?.previews || !this.onProject || Object.keys(this.errors).length) {
			this.forgetPreview();
			return;
		}
		const key = `${op.id}\u0000${JSON.stringify(values)}`;
		if (key === this.previewKey) return;
		this.previewKey = key;
		const params = this.sent(op, values);
		if (op.commits) params[op.commits] = false;
		this.stopPreview();
		const seq = this.previewSeq;
		this.previewTimer = setTimeout(async () => {
			try {
				const res = await this.app.analysis.request<OpResult>('op.run', { op: op.id, params, preview: true });
				if (seq !== this.previewSeq || this.opId !== op.id) return;
				this.reading = { title: `${this.formTitle}, preview`, views: res.views, of: this.ranOn(op, params) };
				this.previewDrawn = this.reading;
				this.readingId = op.id;
				this.runError = null;
			} catch (err) {
				if (seq !== this.previewSeq || this.opId !== op.id) return;
				this.dropPreview();
				// a form that waits for typing is refused as it opens: it has said nothing wrong yet
				const waiting = err instanceof RequestError && err.code === 'refused' && this.untouched(op, values);
				this.runError = waiting ? null : message(err);
			}
		}, 300);
	}

	/** A click in the reading's 3-D view: runs the view's operation with what was clicked, and the form holds what it left. */
	async pickInReading(pick: { op: string; params: Record<string, unknown> }, patch: Record<string, unknown>): Promise<void> {
		const title = this.reading?.title ?? '';
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: pick.op, params: { ...pick.params, ...patch } });
			if (res.project) this.app.project.apply(res.project);
			this.reading = { title, views: res.views, of: this.reading?.of };
			// a form that applies as it goes holds what the gimbal left
			if (this.formRow?.live) void this.loadActions();
			this.holdPicked(pick.op, res.views);
		} catch (err) {
			this.runError = message(err);
			this.redrawReading();
		}
	}

	/** A click in the 3-D view of what the selection shows (a station on a time comparison's geometry): its operation runs with what was clicked, and the views answered take the selection's. */
	async pickInShown(pick: { op: string; params: Record<string, unknown> }, patch: Record<string, unknown>): Promise<void> {
		const was = this.shown;
		if (!was) return;
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: pick.op, params: { ...pick.params, ...patch } });
			if (this.shown !== was) return;
			this.shown = { ...was, views: res.views };
		} catch (err) {
			this.runError = message(err);
		}
	}

	/**
	 * The gimbal on what the selection shows (a solid picked in the tree) let go: its operation
	 * runs, and the selection is shown again, the gimbal where the solid now is.
	 */
	async dragOnSelection(act: { op: string; params: Record<string, unknown> }, patch: Record<string, unknown>): Promise<void> {
		this.runError = null;
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: act.op, params: { ...act.params, ...patch } });
			if (res.project) this.app.project.apply(res.project);
			const geometry = act.params.geometry;
			if (typeof geometry === 'string') void this.app.project.loadChildren(geometry);
		} catch (err) {
			this.runError = message(err);
		}
		void this.showSelection();
	}

	/** No new view is coming: the same ones again, so a handle let go where it was refused goes back. */
	private redrawReading(): void {
		const was = this.reading;
		if (!was) return;
		this.reading = { ...was, views: was.views.map((v) => ({ ...v })) };
		if (was === this.previewDrawn) this.previewDrawn = this.reading;
	}

	/**
	 * An object selected in the tree: the current tool's first object param that takes its kind
	 * (or whose verb it answers to) is set to it, so picking in the tree is picking the source.
	 */
	followSelection(name: string): void {
		const op = this.op;
		const obj = this.app.project.summary?.objects.find((o) => o.name === name);
		if (!op || !this.onProject || !obj) return;
		for (const p of this.paramsOf(op)) {
			const kinds = objectKinds(p);
			const verb = objectVerb(p);
			if ((kinds.length && kinds.includes(obj.kind)) || (verb && obj.verbs?.includes(verb))) {
				if (this.currentValues[p.name] === name) return;
				this.values = { ...this.values, [op.id]: { ...this.currentValues, [p.name]: name } };
				return;
			}
		}
	}

	selectOp(id: string | null): void {
		this.opId = id;
		this.runError = null;
		this.triedRun = false;
		const op = this.op;
		if (op && !this.values[op.id]) this.values[op.id] = defaultValues(this.paramsOf(op));
	}

	/**
	 * Defaults: every field the form asks goes back to the operation's default. What its row holds
	 * without asking stays as the tree's selection filled it (the objects, records and parts
	 * picked), so the form is still on what is picked and not on the first object of the kind; a
	 * choice the row offers by name holds one it offers, and a format one the object can be written in.
	 */
	resetParams(): void {
		const op = this.op;
		if (!op) return;
		const params = this.paramsOf(op);
		this.values[op.id] = defaultValues(params);
		this.triedRun = false;
		const row = this.formRow;
		if (!row) return;
		const fill = Object.fromEntries(Object.entries(row.fill ?? {}).filter(([key]) => params.some((p) => p.name === key && heldByRow(row, p))));
		this.keepOffered(row, fill);
		this.fillFrom(row, fill);
	}

	/**
	 * Apply the form. An operation that `commits` is sent its go-ahead param: false for Preview,
	 * which only shows what it would do, true for Apply, which does it.
	 */
	async run(preview = false, replace = false): Promise<void> {
		const op = this.op;
		if (!op || !this.onProject || this.running) return;
		if (preview && !op.commits) return;
		this.triedRun = true;
		this.keeping = !preview;
		if (Object.keys(this.errors).length) {
			this.stops++;
			return;
		}
		const params = this.sent(op, this.currentValues);
		if (op.commits) params[op.commits] = !preview;
		this.running = true;
		this.opProgress = null;
		this.cancelling = false;
		this.runError = null;
		// what is typed now is run, so its preview must not land on top of the answer
		this.stopPreview();
		let again = false;
		try {
			const before = new Set(this.app.project.summary?.objects.map((o) => o.name) ?? []);
			// a step of the derivation done before is replaced only once the person says so
			const asksReplace = !!params.derivation && !preview && !replace;
			const res = await this.app.analysis.request<OpResult>('op.run', { op: op.id, params, ...(asksReplace ? { ask_replace: true } : {}) });
			// a setting stored from the history's own plot leaves the plot as it is: only its regions are drawn again
			const stores = op.id in ON_PLOT && (op.commits ? preview : !preview);
			const sameplot = stores && !!this.shown && this.app.project.selection.objects.length === 1 && params.source === this.app.project.selection.objects[0];
			if (res.project) this.app.project.apply(res.project, !sameplot);
			// an act's result joins the tree and is selected; a reading
			// takes the view until Back
			const added = (res.project?.objects ?? []).map((o) => o.name).filter((n) => !before.has(n));
			const selected = this.app.project.selection.objects;
			const onPlot = selected.length === 1 && params.source === selected[0] && !!this.shown;
			if (added.length) {
				// the object takes the view, so what was said of the file read is kept with the files' notes
				if (op.id.startsWith('project.import_')) this.app.project.noted({ notes: notesOf(res.views, added[0]) });
				const order = (res.project?.objects ?? []).map((o) => o.name);
				// the form closes first: what selecting the result shows is not drawn with a form's span on it
				this.closeForm();
				this.app.project.clickObject(added[0], order);
			} else if (stores && onPlot) {
				// the setting is on the history's own plot: it stays, with the form, and draws what was stored
				this.followSource();
				this.settingKey = JSON.stringify(this.settingDraft);
				await this.drawSetting();
			} else if (!preview && onPlot && op.id === 'project.detect_averaging' && this.rowOf('project.set_averaging')) {
				// what was found is shown where it can be seen and changed: the Averaging form, on the plot
				this.openRow(this.rowOf('project.set_averaging')!);
				this.openForm();
				this.followSource();
			} else if (res.views.length) {
				this.reading = { title: preview ? `${this.formTitle}, preview` : this.formTitle, views: res.views, of: this.ranOn(op, params) };
				this.readingId = op.id;
			} else {
				this.closeForm();
			}
			this.triedRun = false;
		} catch (err) {
			this.runError = message(err);
			this.refusedRun = { of: this.asRun(), words: this.runError, detail: err instanceof RequestError ? err.detail : undefined };
			if (this.refusedAt) this.stops++;
			again = err instanceof RequestError && (err.reason as string) === 'replaces_step' && (await askFirst(err.message, 'Run It Again'));
		} finally {
			this.running = false;
			this.opProgress = null;
			this.cancelling = false;
		}
		if (again) await this.run(preview, true);
	}

	/** The object an operation was run on: the first its form names, whatever the tree has picked. */
	private ranOn(op: OperationDescriptor, params: ParamValues): string {
		return String(op.params.filter((p) => p.options_from?.startsWith('objects:')).map((p) => params[p.name]).find((name) => typeof name === 'string' && name) ?? '');
	}

	/** Stop the running operation at its next report of progress (`op.cancel`). */
	async cancel(): Promise<void> {
		if (!(this.running || this.suggestAsked) || this.cancelling) return;
		this.cancelling = true;
		try {
			await this.app.analysis.request('op.cancel', {});
		} catch (err) {
			this.runError = message(err);
			this.cancelling = false;
		}
	}

	/** A field's value asked for by its request (`suggest`), with the form's values; null, and the reason said, when refused. */
	async suggest(p: ParamDescriptor): Promise<number | string | null> {
		const opId = this.opId;
		if (!p.suggest || !opId) return null;
		this.suggestAsked = p.suggest;
		try {
			const res = await this.app.analysis.request<{ value: number | string; suggested?: number | string | null; reason?: string }>(p.suggest, { ...this.currentValues });
			// another form was opened while it was worked out
			if (this.opId !== opId) return null;
			this.suggested = { ...this.suggested, [opId]: { ...this.suggested[opId], [p.name]: { value: res.suggested === null ? this.currentValues[p.name] : res.value, reason: res.reason ?? '' } } };
			this.runError = null;
			// nothing to suggest: the reason is shown, and what the field holds stays
			return res.suggested === null ? null : res.value;
		} catch (err) {
			this.runError = message(err);
			return null;
		} finally {
			this.suggestAsked = null;
			if (!this.running) [this.opProgress, this.cancelling] = [null, false];
		}
	}

	/** More rows of a long table that sent only its first ones (`view.more`). */
	async moreRows(more: { method: string; params: Record<string, unknown> }, start: number, count: number): Promise<string[][]> {
		const res = await this.app.analysis.request<{ rows: string[][] }>(more.method, { ...more.params, start, count });
		return res.rows;
	}

	/** A table folded to its header, or opened again. */
	toggleFolded(key: string): void {
		this.folded = this.folded.includes(key) ? this.folded.filter((k) => k !== key) : [...this.folded, key];
		try {
			localStorage.setItem(FOLDED_KEY, JSON.stringify(this.folded));
		} catch {
			// a private window keeps it for the session only
		}
	}

	/** Rows of a table of entities deleted (`edit.remove`): the project, the tree's counts and the tables follow. */
	async removeShownRows(remove: NonNullable<TableEdit['remove']>, ids: string[]): Promise<string | null> {
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: remove.op, params: { ...remove.params, ids: ids.join(', ') } });
			if (res.project) this.app.project.apply(res.project);
			const geometry = remove.params.geometry;
			if (typeof geometry === 'string') void this.app.project.loadChildren(geometry);
			void this.showSelection();
			return null;
		} catch (err) {
			return message(err);
		}
	}

	/**
	 * A cell typed into in an action's table (a part's Edit): the edit runs, and the views it answers
	 * with take the reading's place, so the model drawn beside the table follows what was typed.
	 */
	async editReadingCell(edit: TableEdit, row: number, column: string, value: string): Promise<string | null> {
		const title = this.reading?.title ?? '';
		// a preview typed into is still the preview: closing its form takes it away
		const previewed = this.reading !== null && this.reading === this.previewDrawn;
		try {
			const res = await this.app.analysis.request<OpResult>(
				'op.run',
				{ op: edit.op, params: { ...edit.params, row: edit.rows ? edit.rows[row] : row + 1, column, value: inSi(edit, column, value) } }
			);
			if (res.project) this.app.project.apply(res.project);
			this.reading = { title, views: res.views, of: this.reading?.of };
			if (previewed) this.previewDrawn = this.reading;
			const geometry = edit.params.geometry;
			if (typeof geometry === 'string') void this.app.project.loadChildren(geometry);
			return null;
		} catch (err) {
			return message(err);
		}
	}

	/** Rows of an action's table of entities deleted: the views answered take the reading's place. */
	async removeReadingRows(remove: NonNullable<TableEdit['remove']>, ids: string[]): Promise<string | null> {
		const title = this.reading?.title ?? '';
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: remove.op, params: { ...remove.params, ids: ids.join(', ') } });
			if (res.project) this.app.project.apply(res.project);
			// a deletion may answer with a reading of what it kept: the drawn views and the table are what is edited
			this.reading = { title, views: res.views.filter((v) => v.view !== 'reading') };
			const geometry = remove.params.geometry;
			if (typeof geometry === 'string') void this.app.project.loadChildren(geometry);
			return null;
		} catch (err) {
			return message(err);
		}
	}

	/**
	 * One row picked in an action's table that says what a row picked does (`select`): its operation
	 * runs with the row's id and the params the table adds (`more`: the rows riding with it), and the views answered that are not tables take the places of the ones
	 * beside the table, which stays as it is with its selection.
	 */
	async pickReadingRow(select: NonNullable<TableView['select']>, id: string, more: Record<string, unknown> = {}): Promise<void> {
		const was = this.reading;
		if (!was) return;
		const number = Number(id);
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: select.op, params: { ...select.params, ...more, [select.param]: Number.isFinite(number) ? number : id } });
			if (this.reading !== was) return;
			const others = res.views.filter((v) => v.view !== 'table');
			let k = 0;
			this.reading = { ...was, views: was.views.map((v) => (v.view === 'table' ? v : (others[k++] ?? v))) };
			this.holdPicked(select.op, res.views);
		} catch (err) {
			this.runError = message(err);
		}
	}

	/** The form holds what a 3-D view of `op` answered says is picked, so the form run again keeps it. */
	private holdPicked(op: string, views: OpResult['views']): void {
		const next = views.find((v) => v.view === 'shape3d' && v.pick?.op === op);
		if (next?.view === 'shape3d' && next.pick && this.values[op]) {
			this.values = { ...this.values, [op]: { ...this.values[op], ...(next.pick.params as ParamValues) } };
		}
	}

	/** A row picked in a table the selection shows (a time comparison's scores): its `select` runs, and the views answered that are not tables take the places of the ones beside the table. */
	async pickShownRow(select: NonNullable<TableView['select']>, id: string, more: Record<string, unknown> = {}): Promise<void> {
		const was = this.shown;
		if (!was) return;
		const number = Number(id);
		try {
			const res = await this.app.analysis.request<OpResult>('op.run', { op: select.op, params: { ...select.params, ...more, [select.param]: Number.isFinite(number) ? number : id } });
			if (this.shown !== was) return;
			const others = res.views.filter((v) => v.view !== 'table');
			let k = 0;
			this.shown = { ...was, views: was.views.map((v) => (v.view === 'table' ? v : (others[k++] ?? v))) };
		} catch (err) {
			this.runError = message(err);
		}
	}

	/** A cell typed into in what the selection shows: the edit runs, and the table it answers with takes the view's place. */
	async editShownCell(viewIndex: number, edit: TableEdit, row: number, column: string, value: string): Promise<string | null> {
		try {
			const res = await this.app.analysis.request<OpResult>(
				'op.run',
				{ op: edit.op, params: { ...edit.params, row: edit.rows ? edit.rows[row] : row + 1, column, value: inSi(edit, column, value) } }
			);
			if (res.project) this.app.project.apply(res.project);
			const table = res.views.find((v) => v.view === 'table');
			// a table showing a pick of its rows is shown again, since the one that comes back has them all
			if (edit.rows) void this.showSelection();
			else if (table && this.shown) this.shown = { ...this.shown, views: this.shown.views.map((v, i) => (i === viewIndex ? table : v)) };
			return null;
		} catch (err) {
			return message(err);
		}
	}
}

const FOLDED_KEY = 'hertzforge.foldedTables';

function readFolded(): string[] {
	try {
		const held = JSON.parse(localStorage.getItem(FOLDED_KEY) ?? '[]');
		return Array.isArray(held) ? held.filter((k): k is string => typeof k === 'string') : [];
	} catch {
		return [];
	}
}

/** What a table lists, the part of its title before " of ": the key it is folded by. */
export function foldKey(title: string): string {
	return title.split(' of ')[0];
}

/** The key a pane is folded by: the name the service gives it (`pane`), or what its title lists. */
export function paneKey(view: View): string {
	return 'pane' in view && view.pane ? view.pane : foldKey(view.title);
}

/** A value typed into a column shown in the display units, taken back to SI as the column's `to_si` says. */
export function inSi(edit: TableEdit, column: string, value: string): string {
	const change = edit.to_si?.[column];
	const number = Number(value);
	if (!change || value.trim() === '' || !Number.isFinite(number)) return value;
	return String(number * change[0] + change[1]);
}

/** The operation Delete runs for each part of a geometry it deletes, and the part in words. */
const PART_DELETES: Record<string, { op: string; param: string; words: string }> = {
	solid: { op: 'project.delete_solids', param: 'solids', words: 'solid' },
	group: { op: 'project.delete_element_groups', param: 'groups', words: 'element group' },
	mate: { op: 'project.delete_mated_surfaces', param: 'mates', words: 'mated surface' }
};

/** A setting of a time history that its own plot draws: `project.show`'s pref for it, and the request that answers its regions alone (`project.<pref>`). */
type PlotSetting = 'averaging' | 'truncation';
/** The operations that set one, each with the fields of its form the plot draws. */
const ON_PLOT: Record<string, { pref: PlotSetting; fields: string[] }> = {
	'project.set_averaging': { pref: 'averaging', fields: ['frame_length', 'overlap', 'window', 'frames', 'start', 'detrend'] },
	'project.set_truncation': { pref: 'truncation', fields: ['start', 'stop'] }
};

// ---------------------------------------------------------------------------------------------

/**
 * The mode fit under way on the project (`fit.*`): the fitting loop, one mode at a time
 * on the residual. The x range on screen is the search band Find Mode reads.
 */
export class FitState {
	state = $state.raw<FitStateView | null>(null);
	busy = $state<string | null>(null);
	error = $state<string | null>(null);
	/** The frequencies on screen, [low, high] Hz, or null for the whole range. */
	range: [number, number] | null = null;

	constructor(private readonly app: AppState) {}

	start(frf: string, shapes?: string, coherence?: string): Promise<boolean> {
		this.range = null;
		// records picked in the tree limit the fit; an Edit Fit takes its set's own
		const records = shapes ? [] : (this.app.project.selection.records[frf] ?? []);
		return this.step('Starting the fit', 'fit.start', { frf, ...(shapes ? { shapes } : {}), ...(coherence ? { coherence } : {}), ...(records.length ? { records } : {}) });
	}

	find(): Promise<boolean> {
		return this.step('Finding a mode', 'fit.find', this.range ? { low: this.range[0], high: this.range[1] } : {});
	}

	/** `quiet` while a drag sends: no busy line flickering under the hand. */
	move(frequency: number, quiet = false): Promise<boolean> {
		return this.step('Moving the cursor', 'fit.move', { frequency }, quiet);
	}

	holdDamping(damping: number, quiet = false): Promise<boolean> {
		return this.step('Holding the damping', 'fit.damping', { damping }, quiet);
	}

	fit(quiet = false): Promise<boolean> {
		return this.step('Fitting the mode', 'fit.fit', {}, quiet);
	}

	confirm(description?: string): Promise<boolean> {
		return this.step('Confirming the mode', 'fit.confirm', description ? { description } : {});
	}

	refine(): Promise<boolean> {
		return this.step('Refining the residues', 'fit.refine', {});
	}

	/** Take confirmed modes back, by their index in `modes`. */
	remove(modes: number[]): Promise<boolean> {
		return this.step(`Taking back mode ${modes.map((k) => k + 1).join(', ')}`, 'fit.delete', { modes });
	}

	/** Type a confirmed mode's damping (a fraction of critical) or description into its row. */
	edit(mode: number, change: { damping?: number; description?: string }): Promise<boolean> {
		return this.step(`Editing mode ${mode + 1}`, 'fit.edit', { mode, ...change });
	}

	/** Take these modes' published scale from one reference, or from every record with ''. */
	scale(modes: number[], reference: string): Promise<boolean> {
		const which = modes.map((k) => k + 1).join(', ');
		return this.step(`Scaling mode ${which} ${reference ? `from ${reference}` : 'by every record'}`, 'fit.scale', { modes, reference });
	}

	showResidual(show: boolean): Promise<boolean> {
		return this.step(show ? 'Drawing the residual' : 'Hiding the residual', 'fit.residual', { show });
	}

	/** Draw what the saved set gives on its own, beside the fit (`fit.saved_set`). */
	showSavedSet(show: boolean): Promise<boolean> {
		return this.step(show ? 'Drawing the saved set' : 'Hiding the saved set', 'fit.saved_set', { show });
	}

	/** Draw, search and read Q on the CMIF or the QMIF (`fit.indicator`). */
	showIndicator(indicator: 'cmif' | 'qmif'): Promise<boolean> {
		return this.step(`Drawing the ${indicator.toUpperCase()}`, 'fit.indicator', { indicator });
	}

	/** Fit complex modes or real normal modes (`fit.complex`); refused while modes are confirmed. */
	fitComplex(complex: boolean): Promise<boolean> {
		return this.step(complex ? 'Fitting complex modes' : 'Fitting real modes', 'fit.complex', { complex });
	}

	async publish(name?: string): Promise<boolean> {
		this.busy = 'Publishing';
		this.error = null;
		try {
			const res = await this.app.analysis.request<{ name: string; project: ProjectSummary; fit: FitStateView }>(
				'fit.publish',
				name ? { name } : {}
			);
			this.state = res.fit;
			this.app.project.apply(res.project);
			return true;
		} catch (err) {
			this.error = message(err);
			return false;
		} finally {
			this.busy = null;
		}
	}

	async end(): Promise<void> {
		this.state = null;
		this.error = null;
		try {
			await this.app.analysis.request('fit.end', {});
		} catch {
			// the fit is gone either way
		}
	}

	private async step(doing: string, method: string, params: Record<string, unknown>, quiet = false): Promise<boolean> {
		if (!quiet) this.busy = doing;
		this.error = null;
		try {
			const res = await this.app.analysis.request<{ fit: FitStateView; project?: ProjectSummary }>(method, params);
			this.state = res.fit;
			// the fit is kept in the project as it goes: the tree shows the set as modes are confirmed
			if (res.project) this.app.project.apply(res.project);
			return true;
		} catch (err) {
			this.error = message(err);
			return false;
		} finally {
			if (!quiet) this.busy = null;
		}
	}
}

/**
 * The project's reports (`report.*`): the report, generated from a starter template and
 * shown as the page the core writes.
 */
export class ReportState {
	/** The report shown. */
	name = $state<string | null>(null);
	busy = $state<string | null>(null);
	error = $state<string | null>(null);
	/** Where the last export went, and what the page left out and the check found. */
	exported = $state<string | null>(null);
	exportedNote = $state('');
	/**
	 * What an export, a print or an issue is held on before a report leaves the project: the
	 * sections still owed and the indexed files that do not match; the person says anyway or lets
	 * it be.
	 */
	held = $state<{ act: 'export' | 'print' | 'issue'; path?: string; owed: string[]; index: { name: string; status: string }[] } | null>(null);
	/** The editor's pane for the selection, from the last `report.editor`. */
	editor = $state.raw<ReportEditor | null>(null);
	/** The report drawn by the shell's own viewers, from the last `report.views`. */
	page = $state.raw<ReportPageData | null>(null);

	constructor(private readonly app: AppState) {}

	/** The starter templates, and the one to start from after `module` and, from Acquire & Control, `test`. */
	async templates(module: Workspace | null, test: string | null): Promise<ReportTemplates | null> {
		let got: ReportTemplates | null = null;
		await this.act('Reading the templates', async () => {
			got = await this.app.analysis.request<ReportTemplates>('report.templates', { module, test: module === 'acquire' ? test : null });
		});
		return got;
	}

	/** Why the report asked for last was not made: said by the button and on the stage, in place of the report shown before. */
	refused = $state<string | null>(null);

	/** The run chosen to report since the report shown was made, by its label: that report is off the stage until one is made or shown again. */
	awaited = $state<string | null>(null);

	/**
	 * The report shown is left. Another run is chosen to report, called `label` (null: none is): it is
	 * of the run before. With nothing given, another project is open: nothing of the last one's stays.
	 */
	leave(label?: string | null): void {
		if (label === undefined) {
			[this.name, this.editor, this.page, this.held, this.printing, this.issuing, this.issued, this.awaited] = [null, null, null, null, null, null, null, null];
			[this.error, this.refused, this.exported, this.exportedNote, this.printedNote, this.issuedFiles] = [null, null, null, '', '', []];
			return;
		}
		this.awaited = this.name ? label : null;
		if (this.awaited) this.refused = null;
	}

	/** A report from a starter template; `specification` for one that is of one specification, `run` for one of the project's runs. */
	async generate(template: string, specification?: string, run?: string): Promise<void> {
		this.refused = null;
		let made = false;
		await this.act('Generating the report', async () => {
			const res = await this.app.analysis.request<{ name: string; project: ProjectSummary }>(
				'report.generate',
				{ template, ...(specification ? { specification } : {}), ...(run ? { run } : {}) }
			);
			made = true;
			this.app.project.apply(res.project);
			await this.load(res.name);
		});
		if (!made) this.refused = this.error;
	}

	/** A test series' report, made from its folder `path` into the project; why it was not, or null. */
	async ofSeries(path: string): Promise<string | null> {
		await this.act('Generating the report', async () => {
			const before = new Set(this.app.project.summary?.objects.map((o) => o.name) ?? []);
			const res = await this.app.analysis.request<OpResult>('op.run', { op: 'project.series_report', params: { path } });
			if (!res.project) return;
			this.app.project.apply(res.project);
			// Its curves are put into the project before it.
			const made = res.project.objects.find((o) => o.kind === 'report' && !before.has(o.name));
			if (made) await this.load(made.name);
		});
		return this.error;
	}

	/** Show the report `name`. */
	async show(name: string): Promise<void> {
		await this.act(`Opening ${name}`, () => this.load(name));
	}

	async export(path: string, anyway = false): Promise<void> {
		const name = this.name;
		if (!name) return;
		this.held = null;
		await this.act('Saving the page', async () => {
			const res = await this.app.analysis.request<{ path: string | null; owed: string[]; index: { name: string; status: string }[]; note?: string }>(
				'report.export',
				{ name, path, ...(anyway ? { anyway } : {}) }
			);
			if (res.path === null) this.held = { act: 'export', path, owed: res.owed, index: res.index };
			else {
				this.exported = res.path;
				this.exportedNote = res.note ?? '';
			}
		});
	}

	/** The held export, print or issue, done anyway. */
	async anyway(): Promise<void> {
		const held = this.held;
		if (!held) return;
		if (held.act === 'export' && held.path) await this.export(held.path, true);
		else if (held.act === 'print') await this.print(true);
		else await this.issue('begin', undefined, true);
	}

	/** The page being printed, in a frame of its own that asks for the print dialog. */
	printing = $state<string | null>(null);
	/** What the service says of the page printed last: a file it names that a print does not write, a specification superseded. */
	printedNote = $state('');
	/** An issue under way: the page that says issued is printed; the PDF is named next, which issues it. */
	issuing = $state<string | null>(null);
	/** The last issue recorded. */
	issued = $state<Record<string, string> | null>(null);
	/** The files the last issue wrote beside the PDF: the points of a specification with more than a report prints. */
	issuedFiles = $state<string[]>([]);
	/** Those files by name, in words; '' for none. An export's note says it of its own. */
	get issuedBeside(): string {
		const names = this.issuedFiles.map((path) => path.split(/[\\/]/).pop());
		return names.length ? `Its points are in ${names.join(' and ')}, beside the PDF.` : '';
	}

	/**
	 * Whether Print is offered: in a browser, which prints the page in place and saves it as a PDF
	 * from its dialog. The desktop app's web view does not print, so there the page would only be
	 * opened in the browser to be printed; the saved HTML file does the same, opened there by hand.
	 */
	get canPrint(): boolean {
		return !printsInBrowser();
	}

	/** Print the reader's page; the print dialog saves it as a PDF. */
	async print(anyway = false): Promise<void> {
		const name = this.name;
		if (!name || !this.canPrint) return;
		this.held = null;
		await this.act('Preparing the page to print', async () => {
			const res = await this.app.analysis.request<{ html: string | null; owed: string[]; index: { name: string; status: string }[]; note?: string }>(
				'report.print',
				{ name, ...(anyway ? { anyway } : {}) }
			);
			if (res.html === null) this.held = { act: 'print', owed: res.owed, index: res.index };
			else [this.printing, this.printedNote] = [res.html, res.note ?? ''];
		});
	}

	/** Begin, record or cancel an issue (`report.issue`). */
	async issue(step: 'begin' | 'record' | 'cancel', path?: string, anyway = false): Promise<void> {
		const name = this.name;
		if (!name) return;
		this.held = null;
		const doing = { begin: 'Preparing the page to issue', record: 'Recording the issue', cancel: 'Canceling the issue' }[step];
		await this.act(doing, async () => {
			const res = await this.app.analysis.request<{ html?: string; opened?: string; status?: string; entry?: Record<string, string>; files?: string[]; index?: { name: string; status: string }[]; project: ProjectSummary }>(
				'report.issue',
				{ name, step, ...(path ? { path } : {}), ...(anyway ? { anyway } : {}), ...(step === 'begin' && printsInBrowser() ? { browser: true } : {}) }
			);
			this.app.project.apply(res.project);
			if (step === 'begin' && res.index) {
				this.held = { act: 'issue', owed: [], index: res.index };
			} else if (step === 'begin') {
				this.issuing = res.status ?? 'issued';
				this.issued = null;
				this.printing = res.opened ? null : (res.html ?? null);
			} else {
				this.issuing = null;
				if (res.entry) [this.issued, this.issuedFiles] = [res.entry, res.files ?? []];
				await this.load(name);
			}
		});
	}

	/** Select a block on the page (null for the report itself); its pane follows. */
	async select(at: number | null): Promise<void> {
		const name = this.name;
		if (!name || at === (this.editor?.selected ?? null)) return;
		await this.act('Selecting', async () => {
			this.editor = await this.request('report.editor', { name, selected: at });
		});
	}

	/** One of the editor's operations (`report.operate`); the page and pane follow. */
	async operate(op: string, params: Record<string, unknown> = {}): Promise<boolean> {
		const name = this.name;
		if (!name) return false;
		let ok = false;
		await this.act('Editing the report', async () => {
			const res = await this.request('report.operate', { name, op, selected: this.editor?.selected ?? null, ...params });
			if (res.project) this.app.project.apply(res.project);
			this.editor = res;
			await this.draw(name);
			ok = true;
		});
		return ok;
	}

	private request(method: string, params: Record<string, unknown>): Promise<ReportEditor> {
		return this.app.analysis.request<ReportEditor>(method, params);
	}

	private async load(name: string): Promise<void> {
		this.refused = null;
		this.awaited = null;
		const keep = this.name === name ? (this.editor?.selected ?? null) : null;
		const res = await this.request('report.editor', { name, selected: keep });
		this.name = name;
		this.editor = res;
		await this.draw(name);
		this.exported = null;
		this.printedNote = '';
	}

	/** The report `name` as the shell's own page draws it, in this connection's units. */
	private async draw(name: string): Promise<void> {
		this.page = await this.app.analysis.request<ReportPageData>('report.views', { name });
	}

	private async act(doing: string, work: () => Promise<void>): Promise<void> {
		this.busy = doing;
		this.error = null;
		try {
			await work();
		} catch (err) {
			this.error = message(err);
		} finally {
			this.busy = null;
		}
	}
}

/** A unit system's length unit, and what takes it to meters. */
type LengthUnit = DisplayUnit;

/** What `units.system` answers. */
interface UnitsAnswer {
	name: string;
	systems: string[];
	length?: LengthUnit;
	quantities?: Record<string, DisplayUnit>;
}

/** Where the chosen unit system is kept between launches. */
const UNITS_KEY = 'hertzforge.units';

/**
 * The display unit system (`units.system`): every plot and reading the analysis service sends is
 * in it. Remembered between launches and
 * told to the service each time it connects; a change draws the results on screen again.
 */
export class UnitsState {
	name = $state<string | null>(null);
	systems = $state<string[]>([]);
	/** The system's length unit, and what takes it to meters: what a solid's form is typed in. */
	length = $state.raw<LengthUnit | null>(null);
	/** The system's unit for each quantity a param is typed in (`force/length`), and what takes it to SI. */
	quantities = $state.raw<Record<string, DisplayUnit>>({});

	constructor(private readonly app: AppState) {}

	private stored(): string | null {
		try {
			return localStorage.getItem(UNITS_KEY);
		} catch {
			return null;
		}
	}

	/** The service connected: tell it the system chosen before, or learn its own. */
	async sync(): Promise<void> {
		const wanted = this.stored();
		try {
			const res = await this.app.analysis.request<UnitsAnswer>('units.system', {});
			this.systems = res.systems;
			const set = wanted && wanted !== res.name && res.systems.includes(wanted) ? await this.app.analysis.request<UnitsAnswer>('units.system', { name: wanted }) : res;
			this.name = set.name;
			this.length = set.length ?? null;
			this.quantities = set.quantities ?? {};
			setEntryUnits(this.quantities);
		} catch {
			// an older service without units: its own SI stands
		}
	}

	async choose(name: string): Promise<void> {
		if (name === this.name) return;
		const res = await this.app.analysis.request<UnitsAnswer>('units.system', { name });
		this.name = res.name;
		const before = this.length;
		const beforeQuantities = this.quantities;
		this.length = res.length ?? null;
		this.quantities = res.quantities ?? {};
		setEntryUnits(this.quantities);
		const ratios: Record<string, number> = {};
		for (const [q, now] of Object.entries(this.quantities)) if (beforeQuantities[q]) ratios[q] = beforeQuantities[q].to_si / now.to_si;
		this.app.analyze.unitsChanged(before && this.length ? before.to_si / this.length.to_si : null, ratios);
		this.app.specify.unitsChanged(before && this.length ? before.to_si / this.length.to_si : null, ratios);
		try {
			localStorage.setItem(UNITS_KEY, res.name);
		} catch {
			// not kept between launches; this session still uses it
		}
		// what is on screen was drawn in the old system: draw it again
		if (this.app.report.name) void this.app.report.show(this.app.report.name);
	}
}

/**
 * The connection's own project (`project.*`): what it holds, and the file work under way. Opening
 * or importing switches Analyze to it.
 */
const PREFS_KEY = 'hertzforge.show.prefs';

function readPrefs(): ShowPrefs {
	const prefs: ShowPrefs = {
		flat: false,
		component: 'magnitude',
		projection: false,
		limits: true,
		bars: true,
		values_dofs: 'all',
		values_form: 'shapes',
		arrows: false,
		arrow_role: 'all',
		drive: null,
		sensors: true,
		environment: null,
		table_view: 'channels',
		tone: null,
		sine_reading: 'curves',
		coherence_reading: 'curves',
		quantity: null,
		element_color: 'stress:von_mises',
		element_max: null
	};
	try {
		const kept = JSON.parse(localStorage.getItem(PREFS_KEY) ?? '{}') as Partial<ShowPrefs>;
		if (typeof kept.flat === 'boolean') prefs.flat = kept.flat;
		// Projection is not kept: left on, two sets on two geometries open drawn on one of them
		for (const key of ['bars', 'arrows', 'sensors'] as const) {
			if (typeof kept[key] === 'boolean') prefs[key] = kept[key];
		}
		if (kept.values_form && ['shapes', 'response', 'reference'].includes(kept.values_form)) prefs.values_form = kept.values_form;
		if (typeof kept.element_color === 'string' && /^(stress|strain):\w+$/.test(kept.element_color)) prefs.element_color = kept.element_color;
		if (kept.arrow_role && ['all', 'control', 'reference', 'response', 'monitor'].includes(kept.arrow_role)) prefs.arrow_role = kept.arrow_role;
		if (kept.component && ['magnitude', 'real', 'imag', 'phase'].includes(kept.component)) prefs.component = kept.component;
		if (kept.coherence_reading && ['curves', 'map'].includes(kept.coherence_reading)) prefs.coherence_reading = kept.coherence_reading;
	} catch {
		// nothing kept, or no storage
	}
	return prefs;
}

/** What is renamed on its own row under an object in the tree. */
export type SubName = 'group' | 'solid' | 'mate' | 'mode' | 'channel';
const SUB_WORDS = { group: 'element group', solid: 'solid', mate: 'mated surfaces', mode: 'mode' } as const;

/** This page's name to the analysis service, the same across its reconnects and its reloads (`ProjectState.connected`). */
export const PAGE_SESSION: string = pageSession(typeof window === 'undefined' ? null : window);

const UNSAID: Bringing = { title: '', doing: '', unsaved: false, waited: 0 };

const STILL = 'is still being brought back, and nothing can be opened in its place until it is here. Nothing was done.';

/** The work a service kept from a session that ended without a save (`project.recovery`). */
export interface Recovery {
	id: string;
	title: string;
	/** The project file it was opened from or saved to; blank for none. */
	file: string;
	/** When the copy was written, as the service writes a time: "2026-03-04 12:02 UTC". */
	at: string;
	/** Which opening of a project it is of (`ProjectSummary.opened`); blank where it does not say. */
	opened?: string;
	/** The agent whose changes it holds; blank for a person's work. */
	agent?: string;
	/** The person whose work it is, where they gave a name. */
	by?: string;
	/** The step done last in it; blank for none. */
	last_step?: string;
	/** When its file was saved after the copy was kept; blank where it was not. */
	saved_since?: string;
	/** The whole of it in a sentence. */
	said: string;
}

/** What the project form gives (`ProjectForm`): everything but the name may be blank. */
export interface ProjectGiven {
	title: string;
	/** The folder its file is made in; blank for none yet. */
	folder: string;
	units: string | null;
	details: Omit<ProjectDetails, 'article_said'>;
}

/** Why a form of the project's was refused, and the file that is there already where that is why. */
export interface FormRefused {
	words: string;
	taken?: string;
}

/** A project the service has yet to give back to this page: what is still running on it is finished first. */
export interface Bringing {
	/** Its name; blank until the service says that it waits. */
	title: string;
	/** What it waits for, as the service names it ("Import"); blank where that has no name. */
	doing: string;
	unsaved: boolean;
	/** How long this page has waited, in seconds, by the half second. */
	waited: number;
}

/** How long a save waits to be told what its file is before it, to judge by where its answer does not come. */
const LOOK_BEFORE_MS = 1_500;
/** How long after a look that did not find the file written it is looked at once more. */
export const LOOK_AGAIN_MS = 10_000;

export class ProjectState {
	summary = $state.raw<ProjectSummary | null>(null);
	/** How many times another project took the place of the one open: two may name everything alike. */
	replaced = 0;
	/** What is being done, in words ("Importing modal.nc4"), or null. */
	get busy(): string | null {
		return this.doing ?? (this.bringing ? (this.bringing.title ? `Bringing back ${this.bringing.title}` : 'Looking for the project of this page') : null);
	}
	set busy(doing: string | null) {
		this.doing = doing;
	}
	private doing = $state<string | null>(null);
	/**
	 * Set from the page's start until the service says what project it has (`connected`), and again on
	 * each new connection: nothing opens or is added until then, for it would take the place of work
	 * this page does not show, or go with a project that is about to be replaced. The one state of it:
	 * the landing page, the file acts, the notice and the runs that wait all go by it.
	 */
	get bringing(): Bringing | null {
		// a connection this page has not named itself on yet
		return this.claim ?? (this.claimedOn >= 0 && this.app.analysis.isOpen && this.claimedOn !== this.app.analysis.opens ? UNSAID : null);
	}
	private claim = $state.raw<Bringing | null>(null);
	private broughtOrNot: (() => void)[] = [];
	private withoutIt = false;
	progress = $state.raw<ProjectProgress | null>(null);
	error = $state<string | null>(null);
	/** The object whose units are being declared, and its tables. */
	units = $state.raw<UnitsTables | null>(null);
	/** What the tree has selected: objects, records within them, a part of a geometry. */
	selection = $state.raw<Selection>(EMPTY);
	/** The connection (`Client.opens`) the page last named itself on (`connected`). */
	private claimedOn = -1;
	/** The objects whose rows are open in the tree. */
	expanded = $state.raw<Set<string>>(new Set());
	/** What each open object holds, as the service last answered. */
	children = $state.raw<Record<string, ProjectChildren>>({});
	/** The object being renamed in the tree, or null. */
	renaming = $state<string | null>(null);
	/** The photo being renamed in place: its object and index, or null. */
	renamingPart = $state<{ name: string; index: number } | null>(null);
	/** The sub-item being renamed in place: its object, what it is and its id (a mode's number, a channel's row), or null. */
	renamingSub = $state<{ name: string; kind: SubName; id: number } | null>(null);
	/** The group being named from the action table: the member it is reached by, or null. */
	namingGroup = $state<string | null>(null);
	/** The path a browser is asking for in the top bar, and what it is for. */
	asking = $state<'open' | 'import' | 'save' | null>(null);
	/** What an import asks before it reads a file (`project.import`'s `ask`), and the file it is about; the project panel shows it. */
	question = $state.raw<{ ask: ImportQuestion; file: string; refused?: string; typed?: number | string } | null>(null);
	/** What the service said of the files brought in, a sentence each. */
	importNotes = $state.raw<string[]>([]);
	/** What the last save said of a file that is not the project's own, until the next one: a `note` that stays true, and what is so only while the project is `unsaved`. */
	exportNote = $state.raw<{ note: string; unsaved?: string } | null>(null);
	/** What a double-click in the tree did not do, and why, until the next pick. */
	notOpened = $state<string | null>(null);
	/** The test picked in the tree, by its id: its actions are its row's. */
	testPicked = $state<string | null>(null);
	/** The objects the last import brought in, by name. */
	cameIn = $state.raw<string[]>([]);
	/** Where a new name typed in the tree was refused: what was being renamed, and why, said beside its field. */
	renameError = $state<string | null>(null);
	/** The projects opened or saved lately, newest first. */
	recent = $state.raw<Recent[]>(recentProjects());
	/** The project the service held before the connection broke and does not hold now. */
	lost = $state.raw<{ title: string; file: string | null; unsaved: boolean } | null>(null);
	/** The project came back whole after the connection broke. */
	kept = $state<string | null>(null);
	/** The agent whose unsaved changes were restored and are open, until they are saved or something else is opened. */
	fromAgent = $state<string | null>(null);
	/** Work the service kept from sessions that ended without a save, the latest first. */
	recovery = $state.raw<Recovery[]>([]);
	/** The copies a person put off answering, by id, until the page is opened again. */
	putOff = $state.raw<string[]>([]);
	/** A save refused because the file changed under the project, because (`without`) its format does not hold all the project does, or because another file is `there`: its ways on. `seen` is that file as it was then. */
	changedFile = $state.raw<{ path: string; key?: string; words: string; without?: boolean; there?: boolean; ask?: boolean; seen?: string } | null>(null);
	/** A save whose answer did not come: which file it was to, what that was `before` where that is known, and what is known of it, looked up once the service is back. `exported` to a file that is not the project's own. */
	unsure = $state.raw<{ path: string; before?: DescribedFile; exported: boolean; words: string; written: 'asking' | 'yes' | 'no' | 'unknown' } | null>(null);
	/** The project's form on show: a new project's, this one's details, or the name a first save asks for. */
	form = $state<'new' | 'details' | 'name' | null>(null);
	/** Why the form was refused, said in it. */
	formRefused = $state.raw<FormRefused | null>(null);
	/** The first run of a project nobody named has ended: the frame asks for a name, over nothing. */
	askName = $state(false);
	/** The name was asked for after a run of this project: once is enough. */
	private nameAsked = false;
	/** A save asked for during a live run, of a project with no name: it is asked for when the run has ended. */
	private saveWaits = false;
	private answered: ((value: number | string | null) => void) | null = null;
	/** The analysis service said it shows no file dialogs (`files.choose`): the top bar asks for a path. */
	private noDialogs = $state(false);
	/** The last record clicked in each object's grid, where a Shift extension starts. */
	private anchorRecord: Record<string, number> = {};
	private childSeq = 0;

	constructor(private readonly app: AppState) {
		app.analysis.on('project.progress', (data) => {
			if (this.busy) this.progress = data as unknown as ProjectProgress;
		});
		app.analysis.on('project.waiting', (data) => {
			if (this.claim) this.claim = { ...this.claim, ...(data as unknown as Omit<Bringing, 'waited'>) };
		});
	}

	/** The page is about to ask for its project: until it is told, it has none to show and offers no other. */
	expect(): void {
		this.claim = UNSAID;
	}

	/** Return once the page has the project it works on. */
	async back(): Promise<void> {
		if (this.bringing) await new Promise<void>((resolve) => this.broughtOrNot.push(resolve));
	}

	/** `back`, before `method` puts something in the project. A service that is away is said at once: what waits in the client is sent as the connection opens, before the page has its project back. */
	async here(method: string): Promise<void> {
		if (this.app.analysis.isOpen) await this.back();
		if (!this.app.analysis.isOpen) throw new RequestError('offline', 'The analysis service is not connected.', method);
	}

	/** Whether a file act has to wait for the project of this page, which is then said. */
	private heldUp(): boolean {
		if (!this.bringing) return false;
		this.error = `${this.bringing.title || 'The project of this page'} ${STILL}`;
		return true;
	}

	/** A new summary from the service: the tree and Analyze's object choices follow. */
	apply(summary: ProjectSummary, show = true): void {
		this.summary = summary;
		if (this.units && !summary.objects.some((o) => o.name === this.units?.name)) this.units = null;
		const names = summary.objects.map((o) => o.name);
		this.selection = pruned(this.selection, names);
		if (this.renaming && !names.includes(this.renaming)) this.renaming = null;
		// what an open row holds may have changed: ask again, and forget rows that are gone
		const kept = new Set([...this.expanded].filter((n) => names.includes(n)));
		this.expanded = kept;
		const children: Record<string, ProjectChildren> = {};
		for (const name of kept) if (this.children[name]) children[name] = this.children[name];
		this.children = children;
		for (const name of kept) void this.loadChildren(name);
		this.app.analyze.projectChanged();
		// a change that leaves what is shown as it was (an averaging stored) does not read it again
		if (show) void this.app.analyze.showSelection();
		void this.app.console.sync();
	}

	/** Records picked by an act (Drive Points), by object: each object is selected with them and its row opens on them. */
	pickRecords(picks: Record<string, number[]>): void {
		const names = Object.keys(picks);
		const open = new Set(this.expanded);
		for (const name of names) {
			if (open.has(name)) continue;
			open.add(name);
			void this.loadChildren(name);
		}
		this.expanded = open;
		const objects = [...this.selection.objects, ...names.filter((n) => !this.selection.objects.includes(n))];
		this.selected({ ...this.selection, objects, records: { ...this.selection.records, ...picks }, part: null });
	}

	/** Open or close an object's row; opening asks what it holds. */
	toggleExpanded(name: string): void {
		const next = new Set(this.expanded);
		if (next.has(name)) next.delete(name);
		else {
			next.add(name);
			void this.loadChildren(name);
		}
		this.expanded = next;
	}

	async loadChildren(name: string): Promise<void> {
		const seq = ++this.childSeq;
		try {
			const held = await this.app.analysis.request<ProjectChildren>('project.children', { name });
			if (!this.expanded.has(name) || !this.summary?.objects.some((o) => o.name === name)) return;
			this.children = { ...this.children, [name]: held };
		} catch (err) {
			if (seq === this.childSeq) this.error = message(err);
		}
	}

	private selected(next: Selection): void {
		this.selection = next;
		this.testPicked = null;
		this.notOpened = null;
		this.renaming = null;
		this.renamingPart = null;
		this.renamingSub = null;
		this.namingGroup = null;
		this.units = null;
		if (next.objects.length === 1) this.app.analyze.followSelection(next.objects[0]);
		void this.app.analyze.showSelection();
	}

	/** An object's row clicked, with the modifiers held; `order` is the tree's rows. */
	clickObject(name: string, order: string[], mods: Modifiers = {}): void {
		this.selected(clickObject(this.selection, name, order, mods));
	}

	/** A group's row clicked in the tree: its members, with the modifiers held. */
	clickGroup(members: string[], mods: Modifiers = {}): void {
		this.selected(clickGroup(this.selection, members, mods));
	}

	/** A cell of `name`'s grid clicked: its record; Shift takes the block from the last cell clicked. */
	clickRecord(name: string, index: number, mods: Modifiers = {}, grid?: number[][]): void {
		const from = this.anchorRecord[name];
		const block = mods.extend && grid && from !== undefined ? { from, to: index, grid } : undefined;
		if (!mods.extend) this.anchorRecord[name] = index;
		this.selected(clickRecord(this.selection, name, index, mods, block));
	}

	/** A row or column header of `name`'s grid clicked: every record under it. */
	clickRecords(name: string, indices: number[], mods: Modifiers = {}): void {
		const first = indices.find((i) => i >= 0);
		if (!mods.extend && first !== undefined) this.anchorRecord[name] = first;
		this.selected(clickRecords(this.selection, name, indices, mods));
	}

	clickPart(name: string, kind: string, id: string | number, mods: Modifiers = {}, order: (string | number)[] = []): void {
		this.selected(clickPart(this.selection, name, kind, id, mods, order));
	}

	clearSelection(): void {
		this.selected(EMPTY);
	}

	/** Whether `name`, or one of its records, is selected. */
	isSelected(name: string): boolean {
		return this.selection.objects.includes(name);
	}

	/**
	 * Open or import each path, as File > Open or the operating system gives them: the first project
	 * file opens (replacing the project, after asking when that loses work), and everything else is
	 * imported into it. Stops at the first refusal and says why.
	 */
	async openPaths(paths: string[]): Promise<void> {
		if (this.heldUp()) return;
		await this.openInOrder(openingOrder(paths));
	}

	/**
	 * Open or import each path dropped on the window or pasted, as `openPaths` does, except that only
	 * what `opensOnDrop` names opens: a data file is added to the project already open.
	 */
	async dropPaths(paths: string[]): Promise<void> {
		if (this.heldUp()) return;
		const empty = this.empty;
		await this.openInOrder(openingOrder(paths, (path) => opensOnDrop(path, empty)));
	}

	private async openInOrder({ opens, imports }: { opens: string | null; imports: string[] }): Promise<void> {
		if (opens && !(await this.open(opens))) return;
		await this.importPaths(imports);
	}

	/** Why no file act can be done now, or null. */
	get fileOff(): string | null {
		return !this.app.analysis.isOpen ? 'The analysis service is not connected.' : this.bringing ? 'The project of this page is still being brought back.' : this.busy !== null ? 'The project is busy.' : null;
	}

	/** Whether the project holds nothing yet: no file and no objects, so a file can open in its place. */
	get empty(): boolean {
		const s = this.summary;
		return !s || (!s.file && s.objects.length === 0 && !s.tests?.length);
	}

	/**
	 * Open or import each file a browser dropped, as `dropPaths` takes paths: each is sent by its
	 * contents (`sendFile`) and the service reads its copy. Stops at the first refusal and says why.
	 */
	async dropFiles(files: File[]): Promise<void> {
		if (this.heldUp()) return;
		const empty = this.empty;
		const opens = files.find((file) => opensOnDrop(file.name, empty)) ?? null;
		if (opens) {
			if (this.summary?.modified && (this.askedOver('Another project can be opened in its place') || !(await askToReplace(this.summary.title, opens.name, this.app.projectTests?.unsavedSaid)))) return;
			if (!(await this.received(opens, 'Opening', 'project.open'))) return;
		}
		for (const file of files) {
			if (file !== opens && !(await this.received(file, 'Importing', 'project.import'))) return;
		}
	}

	/** Import files chosen in the browser, by their contents, under their own names; stops at the first refusal. */
	async importFiles(files: File[]): Promise<boolean> {
		if (this.heldUp()) return false;
		return !(await this.eachOf(files, (file) => file.name, (file) => this.received(file, 'Importing', 'project.import'))).length;
	}

	/** Bring in each of several: one that is refused does not stop the rest, and at the end each refused is named with why. The refused are returned. */
	private async eachOf<T>(all: T[], name: (each: T) => string, bring: (each: T) => Promise<boolean>): Promise<T[]> {
		const refused: { each: T; why: string }[] = [];
		for (const each of all) if (!(await bring(each))) refused.push({ each, why: this.error ?? '' });
		if (all.length > 1 && refused.length) this.error = refused.map(({ each, why }) => (why.includes(name(each)) ? why : `${name(each)}: ${why}`)).join('\n');
		return refused.map(({ each }) => each);
	}

	/** One dropped file sent by its contents, then opened or imported by its upload. */
	private async received(file: File, doing: string, method: string): Promise<boolean> {
		this.busy = `Sending ${file.name}`;
		this.progress = null;
		this.error = null;
		let upload: string;
		try {
			upload = await sendFile(
				file,
				(piece) =>
					this.app.analysis.request<{ upload: string; received: number }>('project.upload', piece),
				(done, total) => (this.progress = { done, total, path: file.name })
			);
		} catch (err) {
			this.error = message(err);
			this.busy = null;
			this.progress = null;
			return false;
		}
		const what = `${doing} ${file.name}`;
		return method === 'project.import' ? this.imported(what, file.name, { upload }) : this.call(what, method, { upload });
	}

	/** Import each path into the open project, a project file's objects among them; the paths refused are returned. */
	async importPaths(paths: string[]): Promise<string[]> {
		return this.eachOf(paths, baseName, (path) => this.importFile(path));
	}

	/** Open a project file in place of the project; false when the person keeps working instead. With `stay` the screen shown stays. */
	async open(path: string, stay = false): Promise<boolean> {
		if (this.heldUp()) return false;
		if (this.summary?.modified && (this.askedOver('Another project can be opened in its place') || !(await askToReplace(this.summary.title, baseName(path), this.app.projectTests?.unsavedSaid)))) return false;
		const ok = await this.call(`Opening ${baseName(path)}`, 'project.open', { path }, !stay);
		if (ok) {
			this.lost = null;
			this.pastLanding();
			this.remember();
			await this.inItsUnits();
		}
		return ok;
	}

	/**
	 * The run a folder holds, into the project that is open, an empty one too: a run never takes the
	 * project's place. The service converts it and says which test it went to. A refusal is passed on.
	 */
	async addRun(path: string, more: { test?: string; histories?: 'all'; opened?: string; id?: string } = {}): Promise<AddedRun> {
		await this.here('project.add_run');
		const mine = this.busy === null;
		if (mine) {
			this.busy = more.histories ? 'Bringing in the time histories' : 'Adding the run to the project';
			this.progress = null;
		}
		try {
			const res = await this.app.analysis.request<AddedRun>('project.add_run', { path, ...more });
			this.noted(res, true);
			this.apply(res.project);
			this.pastLanding();
			return res;
		} finally {
			if (mine) {
				this.busy = null;
				this.progress = null;
			}
		}
	}

	/** A file of a run's own folder, imported by its path: the objects it brought, selected. */
	async takeFile(path: string): Promise<string[]> {
		this.busy = `Opening ${baseName(path)}`;
		this.progress = null;
		this.error = null;
		try {
			const res = await this.app.analysis.request<ImportAnswer>('project.import', { path });
			this.noted(res, true);
			this.apply(res.project);
			return this.pick(res.added);
		} finally {
			this.busy = null;
			this.progress = null;
		}
	}

	/** Select these objects, those of them the project holds. */
	pick(names: string[]): string[] {
		const held = names.filter((n) => this.summary?.objects.some((o) => o.name === n));
		this.selected({ objects: held, records: {}, part: null, anchor: held[0] ?? null });
		return held;
	}

	/** A test of the project picked: nothing of it is an object, so none is selected. */
	pickTest(id: string): void {
		this.selected(EMPTY);
		this.testPicked = id;
	}

	/** A change to one of the project's tests; a refusal is shown. */
	changeTest(doing: string, method: string, params: Record<string, unknown>): Promise<boolean> {
		return this.call(doing, method, params, false);
	}

	async importFile(path: string, units?: Record<string, string>): Promise<boolean> {
		if (this.heldUp()) return false;
		return this.imported(`Importing ${baseName(path)}`, baseName(path), units ? { path, units } : { path });
	}

	/**
	 * `project.import`, answering what it asks first: the question is shown, and the import sent again
	 * with the number typed. Cancelled, the file is skipped and true is returned, so the files after it
	 * still come in; false only for a refusal, which is shown. An answer that is refused is asked for
	 * again, with what was typed and why.
	 */
	private async imported(doing: string, file: string, params: Record<string, unknown>): Promise<boolean> {
		const before = new Set(this.summary?.objects.map((each) => each.name) ?? []);
		let res = await this.send<ImportAnswer>(doing, 'project.import', params);
		let asked = res?.ask;
		while (asked) {
			const { param } = asked;
			const refused = res ? undefined : (this.error ?? undefined);
			this.error = null;
			const answer = await this.ask(asked, file, refused, res ? undefined : (params[param] as number | string));
			if (answer === null) return true;
			params = { ...params, [param]: answer };
			res = await this.send<ImportAnswer>(doing, 'project.import', params);
			if (res) asked = res.ask;
			// words are read by the service, which refuses those it cannot use: 50 with no unit
			else if (this.refusal?.code !== 'refused' || (asked.kind !== 'text' && this.refusal.detail?.param !== param)) asked = undefined;
		}
		if (res) {
			this.noted(res, true);
			const came = (this.summary?.objects ?? []).filter((each) => !before.has(each.name)).map((each) => each.name);
			if (came.length) this.cameIn = came;
		}
		return res !== null;
	}

	/** Keep what is said of a file; what an import says goes `over` what those before it said. */
	noted(res: { notes?: string[] }, over = false): void {
		if (!res.notes?.length) return;
		const before = this.importNotes.filter((note) => !res.notes!.includes(note));
		this.importNotes = over ? [...res.notes, ...before] : [...before, ...res.notes];
	}

	/** Show an import's question in the project panel; the number given, or null when cancelled. */
	private ask(ask: ImportQuestion, file: string, refused?: string, typed?: number | string): Promise<number | string | null> {
		this.answered?.(null);
		// the question stands in the project pane, which the landing page does not have
		this.pastLanding();
		panes.set('project', false);
		// the path typed has been taken; its box would cover the question
		this.asking = null;
		this.question = { ask, file, refused, typed };
		return new Promise((resolve) => (this.answered = resolve));
	}

	/** The import's question answered: the number typed, or null for Cancel. */
	answer(value: number | string | null): void {
		const resolve = this.answered;
		this.answered = null;
		this.question = null;
		resolve?.(value);
	}

	/**
	 * Save to the project's file, or to `path`; `over` a file another window changed since, or `without`
	 * what its format does not hold, once the person says so. `ask` for a `path` no dialog of the system
	 * has asked about: a file that is there is not written over unasked. `seen` is that file as it was
	 * when a person was asked: changed since, it is asked about again.
	 */
	async save(path?: string, over = false, without = false, ask = false, seen?: string): Promise<boolean> {
		this.changedFile = this.unsure = null;
		const given = path ?? this.summary?.file;
		// a name typed with no ending has the project's own
		const to = !given || /\.(hforge|vdyn|mat|h5|hdf5|escdf)$/i.test(given) ? given : `${given}.hforge`;
		const exported = !!to && /\.(mat|h5|hdf5|escdf)$/i.test(to) && to !== this.summary?.file;
		this.busy = 'Saving';
		const before = to ? await this.asItIs(to) : undefined;
		const ok = await this.call('Saving', 'project.save', { ...(path ? { path } : {}), ...(over ? { overwrite: true } : {}), ...(without ? { leave_out: true } : {}), ...(ask ? { ask_replace: true } : {}), ...(seen ? { seen } : {}) }, false);
		if (ok) {
			this.remember(this.app.units.name ?? undefined);
			if (path && this.summary?.file) this.app.projectTests?.savedOver();
		} else if (this.refusal && ['file_changed', 'format_leaves_out', 'file_exists'].includes(String(this.refusal.reason))) {
			const { reason, detail } = this.refusal;
			const now = typeof detail?.seen === 'string' ? detail.seen : seen;
			this.changedFile = { path: String(detail?.path ?? path ?? this.summary?.file ?? ''), words: this.refusal.message, ...(typeof detail?.key === 'string' ? { key: detail.key } : {}), ...(reason === 'format_leaves_out' ? { without: true } : reason === 'file_exists' ? { there: true } : {}), ...(ask ? { ask } : {}), ...(now ? { seen: now } : {}) };
			this.error = null;
		} else if (to && ['disconnected', 'timeout'].includes(this.refusal?.code ?? '')) {
			this.unsure = { path: to, before, exported, written: 'asking', words: `The analysis service went away before it said whether ${baseName(to)} was written. The file is looked at once the service is back.` };
			this.error = this.asking = null;
			// on a connection that is there still, nothing else asks
			if (this.app.analysis.isOpen && !this.bringing) void this.lookAtSave();
		}
		return ok;
	}
	/** A file as it is now, or undefined where that is not told soon: a drive that does not answer holds nothing up. */
	private async asItIs(path: string): Promise<DescribedFile | undefined> {
		if (!this.app.analysis.isOpen) return undefined;
		let late: ReturnType<typeof setTimeout> | undefined;
		const asked = this.app.analysis.request<{ files: DescribedFile[] }>('project.describe', { paths: [path] }).then(({ files }) => files?.[0], () => undefined);
		const file = await Promise.race([asked, new Promise<undefined>((done) => (late = setTimeout(() => done(undefined), LOOK_BEFORE_MS)))]);
		clearTimeout(late);
		return file && (file.exists || file.gone) ? file : undefined;
	}
	/** Yes to what `changedFile` asks: saved there all the same, over the file as it was when that was asked. */
	async saveOver(): Promise<boolean> {
		const c = this.changedFile;
		return !!c && this.save(c.path, !c.without && !c.there, c.without, c.ask, c.seen);
	}

	/** The open project's file goes to the head of the recent ones. */
	private remember(units?: string): void {
		const s = this.summary;
		if (s?.file) this.recent = rememberProject(s.file, s.title, undefined, units);
	}

	/** Show a project opened in the units it was saved in, and say so where that changes them. */
	private async inItsUnits(): Promise<void> {
		const { units } = this.app;
		const wanted = this.summary?.file ? savedUnits(this.summary.file, this.summary.units) : null;
		if (!wanted || wanted === units.name || !units.systems.includes(wanted)) return;
		try {
			await units.choose(wanted);
			this.noted({ notes: [`Shown in ${wanted}, the units this project was saved in.`] });
		} catch {
			// the project is open all the same, in the units shown
		}
	}

	forget(path: string): void {
		forgetProject(path);
		this.recent = this.recent.filter((r) => r.path !== path);
	}

	/** Take back a copy the service kept, in place of the project. */
	async restore(id: string): Promise<boolean> {
		if (this.heldUp()) return false;
		if (!(await this.mayDiscard())) return false;
		const copy = this.recovery.find((each) => each.id === id);
		const agent = copy?.agent || null;
		const ok = await this.call('Restoring the work', 'project.recover', { id, action: 'restore' });
		if (ok) {
			this.fromAgent = agent;
			this.recovery = this.recovery.filter((copy) => copy.id !== id);
			this.lost = null;
			this.app.projectTests?.restored(copy?.opened);
			this.pastLanding();
		}
		return ok;
	}

	/** Let a copy go for good. */
	async discardRecovery(id: string): Promise<void> {
		const copy = this.recovery.find((each) => each.id === id);
		if (copy && this.askedOver('The copy can be discarded')) return;
		if (copy && !(await askFirst(`The copy of ${copy.title} holds work that was not saved. Discarding it cannot be undone.`, 'Discard', 'Discard the Copy?'))) return;
		try {
			await this.app.analysis.request('project.recover', { id, action: 'discard' });
			this.recovery = this.recovery.filter((copy) => copy.id !== id);
		} catch (err) {
			this.error = message(err);
		}
	}

	/** An empty project in place of this one, after asking when this one has unsaved changes. */
	async newProject(): Promise<boolean> {
		if (this.heldUp()) return false;
		if (!(await this.mayDiscard())) return false;
		return this.call('Starting a project', 'project.new', {}, false);
	}

	/** There is a project to work on, or something asked in its pane: the packages are shown. */
	private pastLanding(): void {
		this.app.landing?.leave();
	}

	/** Whether nobody has named the project: it has no title and no file. */
	get unnamed(): boolean {
		return !!this.summary && projectName(this.summary.title, this.summary.file) === 'Project';
	}

	/** Why an act that asks something first is not done while a run is live. */
	overLive(then: string): string {
		return `A run is live, and nothing is asked over it. ${then} once it has ended.`;
	}
	/** Whether a question would stand over a live run: it is not asked, and the act is held with why. */
	private askedOver(then: string): boolean {
		if (!this.app.tests.live) return false;
		this.error = this.overLive(then);
		return true;
	}

	/** Show one of the project's forms, unless a run is live: nothing is asked over one. */
	showForm(form: 'new' | 'details' | 'name'): void {
		if (this.heldUp()) return;
		if (this.app.tests.live) {
			if (form === 'name') this.saveWaits = true;
			this.error = form === 'new' ? 'A run is live. A new project can be started once it has ended.' : form === 'details' ? 'A run is live. The project details can be changed once it has ended.' : 'The project has no name yet. It is asked for, and the project saved, once the run has ended.';
			return;
		}
		this.formRefused = null;
		this.form = form;
	}

	closeForm(): void {
		this.form = null;
		this.formRefused = null;
	}

	/** A new project as its form gives it, in place of this one, after asking when this one has unsaved changes. With a folder its file is made at once. */
	async create(given: ProjectGiven): Promise<boolean> {
		if (this.heldUp()) return false;
		if (!(await this.mayDiscard())) return false;
		const { title, folder, units, details } = given;
		const ok = await this.call(`Making ${title.trim()}`, 'project.new', { title: title.trim(), details, ...(units ? { units } : {}), ...(folder.trim() ? { folder: folder.trim() } : {}) }, false);
		if (!ok) return this.refusedForm();
		this.lost = null;
		this.closeForm();
		this.pastLanding();
		if (units && units !== this.app.units.name) await this.app.units.choose(units).catch(() => undefined);
		this.remember(units ?? undefined);
		// who is starting the project is at the station, so it is not asked again
		if (details.operator.trim() && !this.app.person.name) void this.app.person.answer(details.operator);
		return true;
	}

	/** The project's name, details and units as its form gives them now. */
	async setDetails(given: ProjectGiven): Promise<boolean> {
		const { units, details } = given;
		if (!(await this.call('Changing the project details', 'project.set_details', { details, ...(units ? { units } : {}) }, false))) return this.refusedForm();
		const title = given.title.trim();
		if (title && title !== projectName(this.summary?.title, this.summary?.file) && !(await this.retitle(title))) return this.refusedForm();
		this.closeForm();
		this.pastLanding();
		if (units && units !== this.app.units.name) await this.app.units.choose(units).catch(() => undefined);
		return true;
	}

	/** The first save of a project nobody named: its name, and its file in `folder`, or asked for as any other save's where that is blank. */
	async nameAndSave(title: string, folder: string): Promise<boolean> {
		const path = folder.trim() ? fileIn(folder, title) : '';
		if (path && (await this.isThere(path))) {
			this.formRefused = { words: `${folder.trim()} already has a file of that name. Give the project another name or another folder, or open that file.`, taken: path };
			return false;
		}
		if (!(await this.retitle(title.trim()))) return this.refusedForm();
		if (path && !(await this.save(path, false, false, true))) return this.refusedForm();
		this.closeForm();
		this.askName = false;
		this.pastLanding();
		if (!path) await this.fileAct('save');
		return true;
	}

	/** Whether there is a file at `path` already; false where the service cannot say. */
	private async isThere(path: string): Promise<boolean> {
		try {
			return (await this.app.analysis.request<{ files: DescribedFile[] }>('project.describe', { paths: [path] })).files[0]?.exists ?? false;
		} catch {
			return false;
		}
	}

	/** What was refused is said in the form, and not over the packages as well. */
	private refusedForm(): false {
		const taken = this.refusal?.reason === 'file_exists' ? this.refusal.detail?.path : undefined;
		this.formRefused = { words: this.error ?? this.changedFile?.words ?? this.unsure?.words ?? 'That did not go through.', ...(typeof taken === 'string' ? { taken } : {}) };
		this.error = null;
		this.changedFile = null;
		return false;
	}

	/** The project's name given after a run, without a save. */
	async nameIt(title: string): Promise<boolean> {
		const ok = await this.retitle(title.trim());
		if (ok) this.askName = false;
		return ok;
	}

	/** A run ended: a save that waited is taken up, and where this window `ran` it, a project nobody named is asked for its name, once. */
	runEnded(ran = true): void {
		if (!this.unnamed) return;
		if (this.saveWaits) {
			this.saveWaits = false;
			this.nameAsked = true;
			this.error = null;
			this.showForm('name');
		} else if (ran && !this.nameAsked) {
			this.nameAsked = true;
			this.askName = true;
		}
	}

	/** A folder chosen in the system's dialog; null where it was cancelled or none is shown. */
	async chooseFolder(start = ''): Promise<string | null> {
		if (hasNativeFiles()) return chooseFolder('Save In', start);
		return (await this.dialogPaths('folder', ''))?.[0] ?? null;
	}

	/**
	 * The analysis service connected: the page names itself (`project.claim`), and takes back the
	 * project the service kept when the connection before broke off, once nothing runs on it any
	 * more; until then the page says so and opens nothing (`bringing`). A project the tree shows that
	 * the service no longer holds (it was restarted, or the page was away too long) is said to be
	 * gone, and the connection's empty project takes its place.
	 */
	async connected(): Promise<void> {
		// once a connection: the effect that calls this runs again whenever the project changes
		const opened = this.app.analysis.opens;
		if (opened === this.claimedOn) return;
		this.claimedOn = opened;
		this.claim = UNSAID;
		if (this.app.config.embed && this.app.config.projectOf) return this.join();
		const had = this.summary;
		this.withoutIt = false;
		const from = Date.now();
		let answered = false;
		const clock = setInterval(() => {
			if (this.claim) this.claim = { ...this.claim, waited: Math.round((Date.now() - from) / 500) / 2 };
		}, 500);
		try {
			const project = await this.claimed(opened);
			// the connection broke before the answer: the next one asks, and the page still waits
			if (project === undefined) return;
			answered = true;
			void this.readRecovery().then(() => {
				if (this.withoutIt) void this.askForLeft(opened);
			});
			if (project) {
				this.apply(project);
				if (had) this.kept = project.title;
				return;
			}
		} finally {
			clearInterval(clock);
			if (answered && this.claimedOn === opened) this.brought();
		}
		if (had && this.summary === had) {
			if (!this.withoutIt) {
				this.lost = { title: had.title, file: had.file, unsaved: had.modified };
				this.error = `The analysis service no longer holds ${had.title}: it was restarted, or the connection was away too long. Open it again from its file.`;
			}
			this.selection = EMPTY;
			this.summary = null;
		}
		if (this.summary) return;
		try {
			const res = await this.app.analysis.request<{ project: ProjectSummary }>('project.new', {});
			if (!this.summary) this.apply(res.project);
		} catch {
			// the first open or import says what is wrong
		}
	}

	/** The page has the project it works on, or knows that there was none. */
	private brought(): void {
		this.claim = null;
		for (const go of this.broughtOrNot.splice(0)) queueMicrotask(go);
		if (this.error?.endsWith(STILL)) this.error = null;
		void this.lookAtSave();
	}

	/** Whether the save that had no answer was written, by what the file is now. */
	private async lookAtSave(again = false): Promise<void> {
		const was = this.unsure;
		if (!was || (was.written !== 'asking' && !again)) return;
		const { path, before } = was;
		const name = baseName(path);
		// a service that was only frozen goes on with the save after this
		const notYet = { written: 'no', words: `${name} had not been written when it was looked at; it may still be being written.` } as const;
		let next: Pick<typeof was, 'words' | 'written'>;
		try {
			const [file] = (await this.app.analysis.request<{ files: DescribedFile[] }>('project.describe', { paths: [path] })).files;
			// by what the file was, and by no clock: a server's may be ahead of this computer's
			if (!file.exists) next = file.gone ? notYet : { written: 'unknown', words: `${name} cannot be looked at now. ${file.problem}` };
			else if (!before) next = { written: 'unknown', words: `${name} is there, but what it was before the save is not known.` };
			else if (before.exists && before.changed_unix === file.changed_unix && before.size === file.size) next = notYet;
			else next = { written: 'yes', words: `${name} was written: it ${before.exists ? 'has changed since before the save' : 'was not there before the save'}.${file.problem ? ` ${file.problem}` : ''}` };
		} catch (err) {
			if (err instanceof RequestError && ['disconnected', 'offline'].includes(err.code)) return;
			next = { written: 'unknown', words: `${name} cannot be looked at now: ${message(err)}` };
		}
		if (this.unsure !== was) return;
		const said = (this.unsure = { ...was, ...next });
		if (next.written !== 'yes' && !again) setTimeout(() => this.unsure === said && void this.lookAtSave(true), LOOK_AGAIN_MS);
	}

	/** The project the service holds for this page, null for none; undefined where the connection `opened` did not last until the answer. */
	private async claimed(opened: number): Promise<ProjectSummary | null | undefined> {
		for (;;) {
			try {
				return (await this.app.analysis.request<{ project: ProjectSummary | null }>('project.claim', { session: PAGE_SESSION })).project;
			} catch (err) {
				if (this.app.analysis.opens !== opened) return undefined;
				if (!(err instanceof RequestError)) return null;
				if (err.code === 'disconnected' || err.code === 'offline') return undefined;
				// a service that was silent may hold it all the same, and is asked again; what
				// else it says, the first open or import says too
				if (err.code !== 'timeout') return null;
			}
		}
	}

	/** Begin with an empty project in place of one whose work does not end. What was not saved in it is kept, and offered as `recovery`. */
	async goOn(): Promise<void> {
		if (!this.bringing) return;
		this.withoutIt = true;
		try {
			await this.app.analysis.request('project.claim', { session: PAGE_SESSION, without: true });
		} catch (err) {
			this.withoutIt = false;
			this.error = message(err);
		}
	}

	/**
	 * The page went on without a project whose work did not end. What was not saved in it is a copy to
	 * restore only once its own connection has ended, which nothing says here: so it is asked for
	 * again, less and less often, for as long as this connection lasts.
	 */
	private async askForLeft(opened: number): Promise<void> {
		const known = new Set(this.recovery.map((copy) => copy.id));
		for (let wait = 5; ; wait = Math.min(2 * wait, 60)) {
			await new Promise((resolve) => setTimeout(resolve, 1000 * wait));
			if (!this.app.analysis.isOpen || this.app.analysis.opens !== opened) return;
			// one that was restored or discarded meanwhile is not offered again: the service has it no more
			await this.readRecovery(true);
			if (this.recovery.some((copy) => !known.has(copy.id))) return;
		}
	}

	private async readRecovery(again = false): Promise<void> {
		try {
			this.recovery = (await this.app.analysis.request<{ copies?: Recovery[] }>('project.recovery', {})).copies ?? [];
		} catch {
			// a service that keeps no copies has none to offer; what it offered before stands
			if (!again) this.recovery = [];
		}
	}

	/** The Simulate frame: work on the window's own project, and read it again when the window says it changed. */
	async join(): Promise<void> {
		try {
			const res = await this.app.analysis.request<{ project: ProjectSummary }>('project.join', { session: this.app.config.projectOf });
			this.apply(res.project, false);
			this.brought();
		} catch {
			// the window's page is not connected yet: it says so again when its project changes
		}
	}

	private async mayDiscard(): Promise<boolean> {
		return !this.summary?.modified || (!this.askedOver('Another project can take its place') && (await discardUnsaved(this.summary.title, this.app.projectTests?.unsavedSaid)));
	}

	/** The project's own name typed over on its row. */
	async retitle(title: string): Promise<boolean> {
		return this.call('Renaming the project', 'project.retitle', { title }, false);
	}

	async rename(name: string, to: string): Promise<boolean> {
		const ok = await this.call(`Renaming ${name}`, 'project.rename', { name, to }, false);
		// said beside the name's field, which stays open with what was typed
		this.renameError = ok ? null : this.error;
		if (!ok) this.error = null;
		if (ok) {
			this.selection = renamed(this.selection, name, to);
			if (this.expanded.has(name)) {
				const next = new Set(this.expanded);
				next.delete(name);
				next.add(to);
				this.expanded = next;
				void this.loadChildren(to);
			}
		}
		return ok;
	}

	remove(names: string[]): Promise<boolean> {
		return this.call(`Removing ${names.join(', ')}`, 'project.remove', { names }, false);
	}

	/**
	 * Open, Import, Save or Save As. In the desktop app these are the native dialogs; in a browser,
	 * which never gives the shell a file's path, the analysis service shows the system's dialog on its
	 * own machine (`hertzforge` with no command), and where it shows none the top bar asks for a path.
	 */
	async fileAct(what: 'new' | 'open' | 'import' | 'save' | 'save-as', browse = false): Promise<void> {
		if (this.heldUp()) return;
		if (what === 'new') {
			this.showForm('new');
			return;
		}
		// the first save of a project nobody named asks for its name
		if ((what === 'save' || what === 'save-as') && this.unnamed) {
			this.showForm('name');
			return;
		}
		if (what === 'save' && this.summary?.file && !this.summary.file.endsWith('.vdyn')) {
			await this.save();
			return;
		}
		const asked = what === 'save-as' ? 'save' : what;
		// the projects opened lately come first, in the top bar's box, with the system's dialog behind Browse
		if (asked === 'open' && !browse && this.recent.length && !hasFileMenu()) {
			this.error = null;
			this.asking = this.asking === 'open' ? null : 'open';
			return;
		}
		if (hasNativeFiles()) {
			if (asked === 'save') {
				const path = await chooseSavePath(this.summary?.title ?? 'Project');
				if (path) await this.save(path);
				return;
			}
			const paths = await chooseFiles(asked);
			if (paths) await (asked === 'import' ? this.importPaths(paths) : this.openPaths(paths));
			return;
		}
		// a browser never gives the shell a file's path: the service on this machine shows the
		// system's dialog instead, and where it shows none the top bar asks for a typed path
		const chosen = await this.dialogPaths(asked, asked === 'save' ? `${this.summary?.title ?? 'Project'}.hforge` : '');
		if (chosen !== null) {
			if (!chosen.length) return;
			if (asked === 'save') await this.save(chosen[0]);
			else await (asked === 'import' ? this.importPaths(chosen) : this.openPaths(chosen));
			return;
		}
		this.error = null;
		this.asking = this.asking === asked ? null : asked;
	}

	/** Whether Open has a dialog to browse with beside a typed path. */
	get canBrowse(): boolean {
		return hasNativeFiles() || !this.noDialogs;
	}

	/**
	 * The paths chosen in the system's dialog the analysis service shows (`files.choose`): none when
	 * cancelled, null when the service shows none, which is remembered so the next act goes straight
	 * to the typed path.
	 */
	private async dialogPaths(purpose: 'open' | 'import' | 'save' | 'folder', name: string): Promise<string[] | null> {
		if (this.noDialogs) return null;
		try {
			const res = await this.app.analysis.request<{ paths: string[] }>('files.choose', name ? { purpose, name } : { purpose });
			return res.paths;
		} catch (err) {
			if (err instanceof RequestError && (err.code === 'refused' || err.code === 'unknown_method')) this.noDialogs = true;
			return null;
		}
	}

	/** An act of the action table's on the selection itself, by its row's id. */
	async ownAct(id: string): Promise<void> {
		if (id === 'self.open' || id === 'self.import' || id === 'self.save') {
			await this.fileAct(id === 'self.open' ? 'open' : id === 'self.import' ? 'import' : 'save');
			return;
		}
		if (id === 'self.recompute_all') {
			await this.refresh();
			return;
		}
		const picked = [...this.selection.objects];
		const one = picked.length === 1 ? picked[0] : null;
		const stale = picked.filter((n) => this.summary?.objects.find((o) => o.name === n)?.stale);
		const kinds = picked.map((n) => this.summary?.objects.find((o) => o.name === n)?.kind);
		if (id === 'self.activate' && one) await this.activate(one);
		else if (id === 'self.units' && one) await this.toggleUnits(one);
		else if (id === 'self.recompute') await this.refresh(stale);
		else if (id === 'self.link') await this.link(picked);
		else if (id === 'self.unlink' && one) await this.unlink(one);
		else if (id === 'self.basis' && one) await this.setBasis(one);
		else if (id === 'self.name_group' && one) this.namingGroup = one;
		else if (id === 'self.copy') await this.duplicate(picked);
		else if (id === 'self.rename' && one) this.renaming = one;
		else if (id === 'self.fit' || id === 'self.edit_fit') {
			// weighted by the coherence the service chooses, with nothing asked (Brandon, 2026-11-14)
			await this.app.fit.start(picked[kinds.indexOf('frf')], id === 'self.edit_fit' ? picked[kinds.indexOf('shape_set')] : undefined);
		}
	}

	duplicate(names: string[]): Promise<boolean> {
		return this.call(`Copying ${names.join(', ')}`, 'project.duplicate', { names }, false);
	}

	/** Compute derived objects again from their sources; with none named, every stale one. */
	refresh(names: string[] = []): Promise<boolean> {
		return this.call(names.length ? `Recomputing ${names.join(', ')}` : 'Recomputing what is stale', 'project.refresh', { names });
	}

	activate(geometry: string): Promise<boolean> {
		return this.call(`Drawing on ${geometry}`, 'project.activate', { geometry }, false);
	}

	/** Link the selected objects into one group; the group merges any they are in. */
	link(names: string[]): Promise<boolean> {
		const [first, second, ...more] = names;
		return this.act(`Linking ${names.join(', ')}`, 'project.link', { first, second, more: more.join(', '), name: '' });
	}

	unlink(name: string): Promise<boolean> {
		return this.act(`Unlinking ${name}`, 'project.unlink', { object: name });
	}

	/** The objects copied from the tree (Cmd-C), pasted as copies (Cmd-V). */
	copied = $state.raw<string[]>([]);
	/** The DOF labels of the channels copied from the tree (Cmd-C), pasted onto other channels (Cmd-V). */
	copiedDofs = $state.raw<string[] | null>(null);

	/**
	 * Cmd-C: with channels picked under an object, their DOF labels, top to bottom; otherwise the
	 * objects picked. Either goes on the clipboard as text, a label or a name a line, so the labels
	 * paste into a spreadsheet as a column.
	 */
	copySelection(): boolean {
		const withPicks = Object.keys(this.pickedParts);
		const dofs = withPicks.length === 1 ? pickedDofs(this.children[withPicks[0]], this.selection.records[withPicks[0]]) : null;
		if (withPicks.length > 1 && withPicks.some((name) => pickedDofs(this.children[name], this.selection.records[name]))) {
			this.error = 'Copy the DOF labels of the channels picked under one object';
			return true;
		}
		const names = [...this.selection.objects];
		if (!dofs && !names.length) return false;
		this.copied = dofs ? [] : names;
		this.copiedDofs = dofs;
		this.error = null;
		try {
			void navigator.clipboard?.writeText((dofs ?? names).join('\n')).catch(() => {});
		} catch {
			// no clipboard here; the copy still lives in the shell
		}
		return true;
	}

	/**
	 * Cmd-V: files copied elsewhere are imported; DOF labels go onto the channels picked, or onto
	 * every channel of the objects picked whole (`project.rename_dofs`); objects copied in the
	 * tree are pasted as copies. `text` is what the clipboard held as text, when the paste brought
	 * it: a column of DOFs copied from a spreadsheet is pasted as labels.
	 */
	async paste(text = ''): Promise<boolean> {
		// files copied elsewhere since: a copy here puts text on it and no file
		const paths = await pastedFiles();
		if (paths.length) {
			await this.dropPaths(paths);
			return true;
		}
		const labels = labelsToPaste(text, this.copiedDofs, this.copied);
		const ours = this.copiedDofs?.join('\n') ?? null;
		const channels = Object.keys(this.pickedParts).some((name) => pickedDofs(this.children[name], this.selection.records[name]));
		if (labels && (channels || ours !== null || !this.copied.length)) {
			if (!this.selection.objects.length) {
				this.error = 'Pick the channels to paste the DOF labels onto';
				return false;
			}
			return this.pasteDofs(labels);
		}
		const objects = this.copied.filter((n) => this.summary?.objects.some((o) => o.name === n));
		if (!objects.length) {
			this.error = this.copied.length ? 'The copied objects are not in this project' : 'Nothing copied to paste';
			return false;
		}
		return this.duplicate(objects);
	}

	/** DOF labels pasted onto the channels picked under each object picked, or all of an object picked whole. */
	async pasteDofs(dofs: string): Promise<boolean> {
		const names = [...this.selection.objects];
		const count = dofs.split(/[,;\s]+/).filter(Boolean).length;
		const ok = await this.act(`Pasting ${count} DOF label${count === 1 ? '' : 's'}`, 'project.rename_dofs', pasteParams(names, this.selection.records, dofs));
		if (ok) for (const name of names) void this.loadChildren(name);
		return ok;
	}

	/**
	 * The project, or objects, dragged out of the window (Brandon, 2026-11-11: dragging the project
	 * out saves it): the service writes a copy, and the system's drag of it starts if the button
	 * is still held once it is written, so a drag let go meanwhile drops nothing. The project
	 * keeps its own file and its unsaved changes. False when nothing was dragged.
	 */
	async dragOut(what: { project: true } | { names: string[] }, stillHeld: () => boolean): Promise<boolean> {
		const label = 'project' in what ? `${this.summary?.title ?? 'Project'}.hforge` : what.names.length === 1 ? `${what.names[0]}.hforge` : `${what.names.length} objects`;
		try {
			const res = await this.app.analysis.request<{ paths: string[] }>('project.drag_out', what);
			if (!stillHeld()) return false;
			return await startDragOut(res.paths, label);
		} catch (err) {
			this.error = `Dragging out ${label}: ${message(err)}`;
			return false;
		}
	}

	/**
	 * Objects dragged onto `target` join its group and leave their own;
	 * dragged onto nothing (`target` null) they leave their groups.
	 */
	async moveInto(names: string[], target: string | null): Promise<boolean> {
		const groupOf = (n: string) => (this.summary?.links ?? []).find((g) => g.members.includes(n));
		const moving = names.filter((n) => n !== target && this.summary?.objects.some((o) => o.name === n));
		if (!moving.length) return false;
		if (target === null) {
			for (const n of moving) if (groupOf(n) && !(await this.unlink(n))) return false;
			return true;
		}
		for (const n of moving) {
			const home = groupOf(target);
			const own = groupOf(n);
			if (own && own !== home && !(await this.unlink(n))) return false;
		}
		const joining = moving.filter((n) => groupOf(n) !== groupOf(target) || !groupOf(n));
		return joining.length ? this.link([target, ...joining]) : true;
	}

	setBasis(name: string): Promise<boolean> {
		return this.act(`Making the group of ${name} the Basis`, 'project.set_basis', { object: name });
	}

	/** Name the group `name` is in, or clear its name with blank text. */
	nameGroup(name: string, text: string): Promise<boolean> {
		return this.act(text.trim() ? `Naming the group of ${name}` : `Unnaming the group of ${name}`, 'project.name_object_group', { object: name, name: text });
	}

	/** A DOF typed over in `name`'s grid: that channel (its quantity's) on the object and what derives
	 * from it. */
	async renameDof(name: string, old: string, next: string, quantity: string): Promise<boolean> {
		const ok = await this.act(`Renaming ${old} to ${next}`, 'project.rename_dof', { source: name, old, new: next, measured: quantity });
		if (ok) void this.loadChildren(name);
		return ok;
	}

	/** A Role cell clicked: the channel's role goes to the next one round, reference, response, monitor. */
	async cycleRole(name: string, index: number, role: string): Promise<boolean> {
		const order = ['reference', 'response', 'monitor'];
		const next = order[(order.indexOf(role) + 1) % order.length];
		const ok = await this.act(`Making ${name}'s channel ${index + 1} a ${next}`, 'project.set_channel_role', { source: name, record: index + 1, role: next });
		if (ok) void this.loadChildren(name);
		return ok;
	}

	/** A solid dragged among its siblings: the parts, or one boolean's solids, in their new order. */
	/** Elements dragged onto an element group in the tree: they move into it (`project.move_elements`). */
	async moveElements(name: string, ids: number[], group: number): Promise<boolean> {
		const ok = await this.act(`Moving elements into element group ${group}`, 'project.move_elements', { geometry: name, elements: ids.join(', '), group });
		if (ok) void this.loadChildren(name);
		return ok;
	}

	async reorderSolids(name: string, ids: number[], within: number | null): Promise<boolean> {
		const ok = await this.act(`Reordering ${name}'s solids`, 'project.reorder_solids', { geometry: name, solids: ids.join(', '), within: within ?? 0 });
		if (ok) void this.loadChildren(name);
		return ok;
	}

	/** The sub-items picked in the tree, by object: what Delete takes when any are picked. */
	get pickedParts(): Record<string, number[]> {
		const parts: Record<string, number[]> = {};
		for (const [name, picks] of Object.entries(this.selection.records)) if (picks.length) parts[name] = picks;
		return parts;
	}

	/**
	 * What Delete takes with a part of a geometry picked: the solids, element groups or mated
	 * surfaces picked, never the geometry. Null for a part Delete leaves alone (the nodes, a
	 * family: their rows are deleted in their table).
	 */
	get partDeletion(): { name: string; op: string; param: string; ids: (string | number)[]; words: string } | null {
		const part = this.selection.part;
		const how = part ? PART_DELETES[part.kind] : undefined;
		if (!part || !how) return null;
		return { name: part.name, ...how, ids: part.ids ?? [part.id] };
	}

	/**
	 * Delete in the tree, on an object's row or a sub-item's: what is selected goes at once, with
	 * nothing asked first, since the journal keeps what went. The picked sub-items go when any are
	 * picked (a co-selected object is context, not a target), else the objects.
	 */
	async removeSelected(): Promise<boolean> {
		const names = [...this.selection.objects];
		const parts = this.pickedParts;
		if (this.selection.part) {
			const gone = this.partDeletion;
			if (!gone) return false;
			const ok = await this.act(`Deleting ${gone.ids.length} ${gone.words}${gone.ids.length === 1 ? '' : 's'} of ${gone.name}`, gone.op, { geometry: gone.name, [gone.param]: gone.ids.join(', ') });
			if (ok) {
				this.selected({ objects: [gone.name], records: {}, part: null, anchor: gone.name });
				void this.loadChildren(gone.name);
			}
			return ok;
		}
		if (Object.keys(parts).length) return this.deleteParts(parts);
		if (!names.length || !(await this.mayDelete(names))) return false;
		return this.said('Not Deleted', await this.remove(names));
	}

	/** Whether an act was done; one that was refused says why in the app's box, for the tree's own line may be scrolled away. */
	private said(title: string, done: boolean): boolean {
		if (!done && this.error && !this.app.tests.live && tell(title, this.error)) this.error = null;
		return done;
	}

	/**
	 * Whether to delete `names`: asked, with what rests on them, when anything does. What the service
	 * would refuse is said in place of the question, before anyone has said yes to it.
	 */
	private async mayDelete(names: string[], what?: string): Promise<boolean> {
		let rests = restsInSummary(this.summary, names);
		let unsure = false;
		try {
			rests = saidToRest(await this.app.analysis.request<RestsOn>('project.rests_on', { names }));
		} catch (err) {
			if (what === undefined && err instanceof RequestError && err.code === 'refused') {
				this.error = message(err);
				return this.said('Cannot Be Deleted', false);
			}
			// a service that cannot say: what the summary holds, and a question where there is a derivation
			unsure = !!this.summary?.objects.some((o) => o.derives && !names.includes(o.name));
		}
		const question = deletionQuestion(names, rests, unsure, what);
		return question === null || (!this.askedOver('It can be deleted') && askFirst(question, 'Delete'));
	}

	/** Delete sub-items by index: records, modes, channels or photos (`project.delete_parts`). */
	async deleteParts(parts: Record<string, number[]>): Promise<boolean> {
		const what = Object.entries(parts).map(([name, picks]) => `${picks.length} of ${name}`).join(', ');
		if (!(await this.mayDelete(Object.keys(parts), what))) return false;
		const ok = this.said('Not Deleted', await this.call(`Deleting ${what}`, 'project.delete_parts', { parts }, false));
		if (ok) {
			const records = { ...this.selection.records };
			for (const name of Object.keys(parts)) {
				delete records[name];
				if (this.expanded.has(name)) void this.loadChildren(name);
			}
			this.selection = { ...this.selection, records };
			void this.app.analyze.showSelection();
		}
		return ok;
	}

	/** Rename one photo in place (`project.rename` with `index`). */
	async renamePart(name: string, index: number, to: string): Promise<boolean> {
		const ok = await this.call(`Renaming photo ${index + 1} of ${name}`, 'project.rename', { name, to, index }, false);
		if (ok) {
			if (this.expanded.has(name)) void this.loadChildren(name);
			void this.app.analyze.showSelection();
		}
		return ok;
	}

	/** Rename one element group, solid or set of mated surfaces of a geometry, or describe one mode of a shape set, in place (`project.rename` with its kind). */
	async renameSub(name: string, kind: Exclude<SubName, 'channel'>, id: number, to: string): Promise<boolean> {
		const ok = await this.call(`Renaming ${SUB_WORDS[kind]} ${id} of ${name}`, 'project.rename', { name, to, [kind]: id }, false);
		if (ok) {
			if (this.expanded.has(name)) void this.loadChildren(name);
			void this.app.analyze.showSelection();
		}
		return ok;
	}

	/** An act on the groups, run as the operation it is; the project it answers with is applied. */
	async act(doing: string, op: string, params: Record<string, unknown>): Promise<boolean> {
		this.busy = doing;
		this.error = null;
		try {
			const res = await this.knowingly((more) => this.app.analysis.request<{ project?: ProjectSummary }>('op.run', { op, params, ...more }));
			if (res.project) this.apply(res.project);
			return true;
		} catch (err) {
			this.error = message(err);
			return false;
		} finally {
			this.busy = null;
		}
	}

	/** Show the tables `name`'s units are declared in, or close them when they are showing. */
	async toggleUnits(name: string): Promise<void> {
		if (this.units?.name === name) {
			this.units = null;
			return;
		}
		this.error = null;
		try {
			this.units = await this.app.analysis.request<UnitsTables>('project.units', { name });
		} catch (err) {
			this.error = message(err);
		}
	}

	/** Declare units by table and row; the tables are read again to show what converted. */
	async defineUnits(name: string, units: { side: string; key: string; unit: string }[]): Promise<boolean> {
		const ok = await this.call(`Declaring units on ${name}`, 'project.define_units', { name, units }, false);
		if (ok) this.units = await this.app.analysis.request<UnitsTables>('project.units', { name });
		return ok;
	}

	/** The last refusal, for what it says besides its words. */
	private refusal: RequestError | null = null;

	private async call(doing: string, method: string, params: Record<string, unknown>, show = true): Promise<boolean> {
		return (await this.send(doing, method, params, show)) !== null;
	}

	/**
	 * Send a change that may leave a signature not standing: the service refuses it and says which,
	 * and it is sent again as meant once the person says so.
	 */
	async knowingly<T>(send: (more: Record<string, unknown>) => Promise<T>): Promise<T> {
		try {
			return await send({});
		} catch (err) {
			if (!(err instanceof RequestError) || ![err.code, err.reason].includes('voids_signature') || this.app.tests.live || !(await askFirst(err.message, 'Go On'))) throw err;
			return send({ void_signatures: true });
		}
	}

	/** `call`, with the answer: null when it was refused, the refusal shown. */
	private async send<T extends { project: ProjectSummary }>(doing: string, method: string, params: Record<string, unknown>, show = true): Promise<T | null> {
		this.busy = doing;
		this.progress = null;
		this.error = null;
		this.refusal = null;
		try {
			const res = await this.knowingly((more) => this.app.analysis.request<T>(method, { ...params, ...more }));
			if (method === 'project.open') {
				const left = (res as { recovery?: Recovery[] }).recovery ?? [];
				this.recovery = [...left, ...this.recovery.filter((copy) => !left.some((each) => each.id === copy.id))];
			}
			if (method === 'project.open' || method === 'project.new') (this.replaced++, (this.importNotes = []), (this.exportNote = null), (this.cameIn = []), (this.askName = this.nameAsked = this.saveWaits = false), this.app.report.leave());
			if (method === 'project.open' || method === 'project.new' || method === 'project.save') this.fromAgent = null;
			if (method === 'project.save') this.exportNote = (res as { export?: { note: string; unsaved: string } }).export ?? null;
			// an import's own notes are kept once its questions are answered
			if (method !== 'project.import') this.noted(res as { notes?: string[] });
			this.apply(res.project);
			if (show) {
				// any other workspace goes to the analysis; nothing leaves the screen of a live run
				if (!STUDIES.has(this.app.workspace) && !this.app.atRun) this.app.workspace = ANALYSIS;
				this.app.analyze.selectProject();
			}
			return res;
		} catch (err) {
			this.error = message(err);
			if (err instanceof RequestError) this.refusal = err;
			return null;
		} finally {
			this.busy = null;
			this.progress = null;
		}
	}
}

// ---------------------------------------------------------------------------------------------

/**
 * The console: the session as Python along the bottom of the window. It
 * shows the project's journal, every verb and settings change as the line that replays it,
 * read-only, to be copied into a script; nothing is typed into it (Brandon, 2026-08-30).
 */
export class ConsoleState {
	lines = $state.raw<string[]>([]);
	error = $state<string | null>(null);
	private seq = 0;

	constructor(private readonly app: AppState) {}

	/** On show, in its pane at the bottom of the window. */
	get shown(): boolean {
		return !panes.folded('console');
	}

	/** The journal as the service holds it now; asked again whenever the project changes. */
	async sync(): Promise<void> {
		if (!this.shown || !this.app.project.summary || !this.app.analysis.isOpen) return;
		const seq = ++this.seq;
		try {
			const res = await this.app.analysis.request<{ lines: string[] }>('project.journal', {});
			if (seq !== this.seq) return;
			this.lines = res.lines;
			this.error = null;
		} catch (err) {
			if (seq === this.seq) this.error = message(err);
		}
	}

	get text(): string {
		return this.lines.join('\n');
	}
}

export class AppState {
	readonly config: ShellConfig;
	readonly analysis: ServiceClient;
	readonly control: ServiceClient;

	workspace = $state<Workspace>('signals');
	/** The Specify workspace is in the rail (`showSpecify`). */
	specifyShown = $state(specifyShown());
	/** The last workspace shown other than Report: the template Generate Report starts from. */
	lastModule = $state<Workspace | null>(null);
	paletteOpen = $state(false);
	catalog = $state.raw<Catalog | null>(null);
	catalogError = $state<string | null>(null);

	readonly analyze: AnalyzeState;
	readonly project: ProjectState;
	/** What the window opens on while there is no project. */
	readonly landing: LandingState;
	/** The Specify workspace: the service life, its stages and their forms. */
	readonly specify: SpecifyState;
	readonly fit: FitState;
	readonly report: ReportState;
	readonly units: UnitsState;
	/** Who is at the station. */
	readonly person: StationPerson;
	/** The run log the keeper writes while a test runs, beside any workspace. */
	readonly runLog: RunLogState;
	/** The session as Python, along the bottom of every workspace. */
	readonly console: ConsoleState;
	readonly acquire: AcquireState;
	/** A finished Random run's way to its data on the analysis side. */
	readonly runOpen: RunOpen;
	/** Where runs are kept, and Show Folder, Copy Folder Path and Delete Run for any run named. */
	readonly runFiles: RunFiles;
	/** A finished classical shock run's way to its data: the Shock workspace. */
	readonly shockRunOpen: RunOpen;
	/** A finished SRS shock run's way to its data: the Shock workspace. */
	readonly srsRunOpen: RunOpen;
	/** A finished MIMO Shock run's way to its data: the Shock workspace. */
	readonly mimoShockRunOpen: RunOpen;
	/** A finished MIMO Sine run's way to its data: the Sine workspace. */
	readonly mimoSineRunOpen: RunOpen;
	/** A finished MIMO Mixed Mode run's way to its data on the analysis side. */
	readonly mimoMixedRunOpen: RunOpen;
	readonly mimoTwrRunOpen: RunOpen;
	/** A finished Sine run's way to its data on the analysis side. */
	readonly sineRunOpen: RunOpen;
	/** A finished Mixed Mode run's way to its data on the analysis side. */
	readonly mixedRunOpen: RunOpen;
	/** A finished Explorer run's way to its data: its time histories, in the Signals workspace. */
	readonly explorerRunOpen: RunOpen;
	/** A finished MIMO Random run's way to its data: the Random workspace. */
	readonly mimoRunOpen: RunOpen;
	/** A finished TWR run's way to its data: the Transient Analysis workspace. */
	readonly twrRunOpen: RunOpen;
	readonly recorderRunOpen: RunOpen;
	/** A finished Playback run's way to its data: its inputs and drives, in the Signals workspace. */
	readonly playbackRunOpen: RunOpen;
	/** A finished Modal Test's way to its FRFs: the modal fit, in the Modal workspace. */
	readonly modalTestRunOpen: RunOpen;
	/** The same for a Model Finder run, and for the model it stored. */
	readonly modelFinderRunOpen: RunOpen;
	readonly modelFinderModelOpen: RunOpen;
	/** MIMO Random's setup and run; the station and table are the Acquire store's. */
	readonly mimo: HeldMimoState;
	/** Acquire & Control's test types and which screen it shows. */
	readonly tests: TestTypeView;
	/** The project's tests: which one each screen works in, and how setups and runs get there. */
	readonly projectTests: ProjectTests;
	/** From a specification in the project to the test it is for. */
	readonly testFrom: TestFrom;
	/** The Random run's display: its pages and plots, and the data this window asks for. */
	readonly display: DisplayState;
	/** The MIMO Random run's views: its pages and this window's subscription. */
	readonly mimoViews: MimoViewsState;
	/** Classical shock's setup and run; the station and table are the Acquire store's. */
	readonly shock: ShockStore;
	/** The classical shock run's pages and this window's subscription. */
	readonly shockViews: ShockViewsState;
	/** MIMO Shock's setup and run; the station and table are the Acquire store's. */
	readonly mimoShock: MimoShockStore;
	/** The MIMO Shock run's pages and this window's subscription. */
	readonly mimoShockViews: MsViewsState;
	/** MIMO Sine's setup and run; the station and table are the Acquire store's. */
	readonly mimoSine: MimoSineStore;
	/** The MIMO Sine run's pages and this window's subscription. */
	readonly mimoSineViews: MsineViewsState;
	/** MIMO Mixed Mode's setup and run; the station and table are the Acquire store's. */
	readonly mimoMixed: MimoMixedStore;
	/** The MIMO Mixed Mode run's pages and this window's subscription. */
	readonly mimoMixedViews: MmixViewsState;
	/** MIMO TWR's setup and run; the station and table are the Acquire store's. */
	readonly mimoTwr: MimoTwrStore;
	/** The Series board: the series the service holds, its record and what a person does with it. */
	readonly series: SeriesStore;
	/** The MIMO TWR run's pages and this window's subscription. */
	readonly mimoTwrViews: MtwrViewsState;
	/** SRS shock's setup and run; the station and table are the Acquire store's. */
	readonly srs: SrsStore;
	/** The SRS shock run's pages and this window's subscription. */
	readonly srsViews: SrsViewsState;
	/** Sine's setup and run; the station and table are the Acquire store's. */
	readonly sine: SineStore;
	/** The Sine run's pages and this window's subscription. */
	readonly sineViews: SineViewsState;
	/** Mixed Mode's setup and run; the station and table are the Acquire store's. */
	readonly mixed: MixedStore;
	/** The Mixed Mode run's pages and this window's subscription. */
	readonly mixedViews: MixedViewsState;
	/** Time waveform replication's setup and run; the station and table are the Acquire store's. */
	readonly twr: TwrStore;
	/** The TWR run's pages and this window's subscription. */
	readonly twrViews: TwrViewsState;
	/** Explorer's setup and run; the station and table are the Acquire store's. */
	readonly explorer: ExplorerStore;
	/** The Explorer run's pages and this window's subscription. */
	readonly explorerViews: ExplorerViewsState;
	/** The Recorder's setup and run; the station and table are the Acquire store's. */
	readonly recorder: RecorderStore;
	/** The Recorder run's pages and this window's subscription. */
	readonly recorderViews: RecorderViewsState;
	/** Playback's setup, drive file and run; the station and table are the Acquire store's. */
	readonly playback: PlaybackStore;
	/** The Playback run's pages, drawn from its live frames. */
	readonly playbackViews: PlaybackViewsState;
	/** The Modal Test's setup, its points, its hits and its live frame; the station and table (with each row's DOF) are the Acquire store's. */
	readonly modalTest: ModalTestStore;
	/** The Model Finder's setup, its climb and what it stored. */
	readonly modelFinder: ModelFinderStore;
	/** Station calibration (Calibrate, opened from Configure). */
	readonly calibrate: CalibrateStore;
	/** Sensor calibration (Calibrate's Accelerometer tab). */
	readonly calibrateSensor: SensorCalibrateStore;
	private windows = 0;

	constructor(config: ShellConfig) {
		this.config = config;
		const analysisFactory = config.mock ? mockSocketFactory(createAnalysisServer((folder) => this.outcomeOf(folder), config.mockClaimMs), 80) : undefined;
		// the analysis service names every request it is still working on every few seconds, so a
		// request to it times out only once it has gone silent, however long the answer takes
		this.analysis = new ServiceClient({ service: 'analysis', url: config.analysisUrl, socketFactory: analysisFactory });
		this.control = new ServiceClient({ service: 'control', url: config.controlUrl, socketFactory: this.controlFactory(config) });
		// a zoomed plot asks the analysis service again for the request that drew it
		setSpanAsker(async (source, span) => {
			const res = await this.analysis.request<{ views?: View[] }>(source.method, { ...source.params, span });
			const view = res.views?.[source.view];
			return view?.view === 'spectrum' ? view : null;
		});
		this.analyze = new AnalyzeState(this);
		this.landing = new LandingState(this, startsAtLanding(config, typeof location === 'undefined' ? null : location.hash));
		this.project = new ProjectState(this);
		// the mock service has a few projects to open; a real one's are those opened here before
		if (config.mock && !this.project.recent.length) this.project.recent = MOCK_RECENTS;
		this.specify = new SpecifyState(this);
		this.fit = new FitState(this);
		this.report = new ReportState(this);
		this.units = new UnitsState(this);
		this.person = new StationPerson((method, params) => this.analysis.request(method, params));
		this.runLog = new RunLogState(this.analysis);
		this.console = new ConsoleState(this);
		// A display window observes: it never takes the main window's lease or edits a setup.
		this.acquire = new AcquireState(this.control, config.popout ? { session: null, local: null, drafts: false } : { tables: this.analysis, onProject: (summary) => this.project.apply(summary) });
		const runHost = {
			bring: (folder: string, more?: boolean) => this.projectTests.bring(folder, more),
			show: (workspace: Workspace) => {
				this.go(workspace);
				this.analyze.selectProject();
			}
		};
		this.runOpen = new RunOpen(runHost);
		this.runFiles = new RunFiles({
			request: <R,>(method: string, params: Record<string, unknown>) => this.analysis.request<R>(method, params),
			control: (method: string, params: Record<string, unknown>) => this.control.request(method, params),
			desktop: config.mock ? null : desktopRunFiles(),
			confirm: confirmFirst,
			deleted: (folder: string) => this.projectTests.forget(folder)
		});
		this.shockRunOpen = new RunOpen(runHost, 'classical_shock');
		this.srsRunOpen = new RunOpen(runHost, 'srs');
		this.mimoShockRunOpen = new RunOpen(runHost, 'mimo_shock');
		this.mimoSineRunOpen = new RunOpen(runHost, 'mimo_sine');
		this.mimoMixedRunOpen = new RunOpen(runHost, 'mimo_mixed');
		this.mimoTwrRunOpen = new RunOpen(runHost, 'mimo_twr');
		this.sineRunOpen = new RunOpen(runHost, 'sine');
		this.mixedRunOpen = new RunOpen(runHost, 'mixed');
		this.explorerRunOpen = new RunOpen(runHost, 'explorer');
		this.mimoRunOpen = new RunOpen(runHost, 'mimo_random');
		this.twrRunOpen = new RunOpen(runHost, 'twr');
		this.recorderRunOpen = new RunOpen(runHost, 'recorder');
		this.playbackRunOpen = new RunOpen(runHost, 'playback');
		this.modalTestRunOpen = new RunOpen(runHost, 'modal_test');
		this.modelFinderRunOpen = new RunOpen(runHost, 'model_finder');
		// the stored model alone, imported from its own folder so that it opens on its page
		this.modelFinderModelOpen = new RunOpen({ ...runHost, bring: (folder: string) => this.project.takeFile(`${folder}/model.json`) }, 'model_finder');
		this.mimo = new HeldMimoState(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.shock = new ShockStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.mimoShock = new MimoShockStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.mimoSine = new MimoSineStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.mimoMixed = new MimoMixedStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.mimoTwr = new MimoTwrStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.series = new SeriesStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.mimo.inSeries = () => this.series.underWay;
		this.srs = new SrsStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.sine = new SineStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.mixed = new MixedStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.twr = new TwrStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.explorer = new ExplorerStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.recorder = new RecorderStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.modalTest = new ModalTestStore(this.acquire, config.popout ? { local: null, drafts: false } : {});
		this.modelFinder = new ModelFinderStore(this.acquire, config.popout ? { local: null, drafts: false } : { mimoReference: () => this.mimo.reference });
		this.calibrate = new CalibrateStore(this.control, config.popout ? { local: null } : {});
		this.calibrateSensor = new SensorCalibrateStore(this.control, config.popout ? { local: null } : {});
		this.playback = new PlaybackStore(this.acquire, config.popout ? { local: null, drafts: false } : { analysis: this.analysis, objects: () => this.project.summary?.objects ?? [] });
		this.tests = new TestTypeView(() => this.liveTest);
		this.testFrom = new TestFrom(this);
		this.acquire.standNow = (module) => standNow(this, module);
		this.projectTests = new ProjectTests(this, { page: PAGE_SESSION, ...(config.popout ? { storage: null } : {}) });
		// a display window watches: it saves no setup and adds no run
		if (!config.popout) {
			this.acquire.applied = (module, given, key) => this.projectTests.applied(module, given, key);
			this.series.onLoaded = (name) => void this.projectTests.seriesLoaded(name);
		}
		this.display = new DisplayState(this.control, {
			// The layout belongs to the setup the service holds, else to the one being edited here.
			setupTitle: () => this.acquire.held?.config.title ?? (config.popout ? null : this.acquire.setup.title),
			...(config.popout ? {} : { run: () => this.acquire.run }),
			showing: () => config.popout || (this.workspace === 'acquire' && this.tests.screen === 'random' && this.acquire.tab === 'live'),
			page: config.page
		});
		const mimoPopout = config.popout && config.popoutTest === 'mimo_random';
		this.mimoViews = new MimoViewsState(this.control, {
			setupTitle: () => this.mimo.status?.title ?? (config.popout ? null : this.mimo.setup.title),
			showing: () => mimoPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'mimo_random' && this.mimo.step === 'run'),
			page: mimoPopout ? config.page : null,
			windowIndex: mimoPopout ? 1 : 0
		});
		const shockPopout = config.popout && config.popoutTest === 'shock';
		this.shockViews = new ShockViewsState(
			this.control,
			{
				setupTitle: () => this.shock.status?.title ?? (config.popout ? null : this.shock.setup.title),
				...(config.popout ? {} : { run: () => this.shock.status }),
				showing: () => shockPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'shock' && this.shock.step === 'run'),
				page: shockPopout ? config.page : null
			},
			this.shock
		);
		const mimoShockPopout = config.popout && config.popoutTest === 'mimo_shock';
		this.mimoShockViews = new MsViewsState(
			this.control,
			{
				setupTitle: () => this.mimoShock.status?.title ?? (config.popout ? null : this.mimoShock.setup.title),
				showing: () => mimoShockPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'mimo_shock' && this.mimoShock.step === 'run'),
				page: mimoShockPopout ? config.page : null
			},
			this.mimoShock
		);
		const mimoSinePopout = config.popout && config.popoutTest === 'mimo_sine';
		this.mimoSineViews = new MsineViewsState(this.control, {
			setupTitle: () => this.mimoSine.status?.title ?? (config.popout ? null : this.mimoSine.setup.title),
			showing: () => mimoSinePopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'mimo_sine' && this.mimoSine.step === 'run'),
			page: mimoSinePopout ? config.page : null
		}, () => (this.mimoSine.status ? this.mimoSine.status.run_id : undefined), () => this.mimoSine.names);
		const mimoMixedPopout = config.popout && config.popoutTest === 'mimo_mixed';
		this.mimoMixedViews = new MmixViewsState(this.control, {
			setupTitle: () => this.mimoMixed.status?.title ?? (config.popout ? null : this.mimoMixed.setup.title),
			showing: () => mimoMixedPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'mimo_mixed' && this.mimoMixed.step === 'run'),
			page: mimoMixedPopout ? config.page : null
		}, () => (this.mimoMixed.status ? this.mimoMixed.status.run_id : undefined));
		const mimoTwrPopout = config.popout && config.popoutTest === 'mimo_twr';
		this.mimoTwrViews = new MtwrViewsState(this.control, {
			setupTitle: () => this.mimoTwr.status?.title ?? (config.popout ? null : this.mimoTwr.setup.title),
			showing: () => mimoTwrPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'mimo_twr' && this.mimoTwr.step === 'run'),
			page: mimoTwrPopout ? config.page : null
		}, () => (this.mimoTwr.status ? this.mimoTwr.status.run_id : undefined), () => {
			const chs = (this.mimoTwr.served?.config ?? this.mimoTwr.wire).channels;
			const of = (role: string) => chs.filter((c) => c.role === role).map((c) => c.channel);
			return chs.length ? { controls: of('control'), drives: of('drive'), limits: of('limit') } : null;
		}, () => this.mimoTwr.status?.grid ?? null);
		const srsPopout = config.popout && config.popoutTest === 'srs';
		this.srsViews = new SrsViewsState(
			this.control,
			{
				setupTitle: () => this.srs.status?.title ?? (config.popout ? null : this.srs.setup.title),
				...(config.popout ? {} : { run: () => this.srs.status }),
				showing: () => srsPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'srs' && this.srs.step === 'run'),
				page: srsPopout ? config.page : null
			},
			this.srs
		);
		const sinePopout = config.popout && config.popoutTest === 'sine';
		this.sineViews = new SineViewsState(this.control, {
			setupTitle: () => this.sine.status?.title ?? (config.popout ? null : this.sine.setup.title),
			...(config.popout ? {} : { run: () => this.sine.status }),
			showing: () => sinePopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'sine' && this.sine.step === 'run'),
			page: sinePopout ? config.page : null
		});
		const mixedPopout = config.popout && config.popoutTest === 'mixed';
		this.mixedViews = new MixedViewsState(this.control, {
			setupTitle: () => this.mixed.status?.title ?? (config.popout ? null : this.mixed.setup.title),
			...(config.popout ? {} : { run: () => this.mixed.status }),
			showing: () => mixedPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'mixed' && this.mixed.step === 'run'),
			page: mixedPopout ? config.page : null,
			runId: () => this.mixed.status?.run_id ?? null,
			band: () => floorBand(this.mixed.runConfig)
		});
		const twrPopout = config.popout && config.popoutTest === 'twr';
		this.twrViews = new TwrViewsState(this.control, {
			setupTitle: () => this.twr.status?.title ?? (config.popout ? null : this.twr.setup.title),
			showing: () => twrPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'twr' && this.twr.step === 'run'),
			page: twrPopout ? config.page : null
		}, () => this.twr.status?.grid ?? null);
		const explorerPopout = config.popout && config.popoutTest === 'explorer';
		this.explorerViews = new ExplorerViewsState(this.control, {
			setupTitle: () => this.explorer.status?.title ?? (config.popout ? null : this.explorer.setup.title),
			showing: () => explorerPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'explorer' && this.explorer.step === 'run'),
			page: explorerPopout ? config.page : null
		});
		const recorderPopout = config.popout && config.popoutTest === 'recorder';
		this.recorderViews = new RecorderViewsState(this.control, {
			setupTitle: () => this.recorder.status?.title ?? (config.popout ? null : this.recorder.setup.title),
			showing: () => recorderPopout || (!config.popout && this.workspace === 'acquire' && this.tests.screen === 'recorder' && this.recorder.step === 'run'),
			page: recorderPopout ? config.page : null
		});
		this.playbackViews = new PlaybackViewsState(this.control, {
			setupTitle: () => this.playback.now?.title ?? (config.popout ? null : this.playback.setup.title),
			showing: () => !config.popout && this.workspace === 'acquire' && this.tests.screen === 'playback' && this.playback.step === 'run',
			runId: () => this.playback.now?.run_id ?? null
		});
	}

	/** In mock mode, a display window shares the main window's mock service. */
	private controlFactory(config: ShellConfig) {
		if (!config.mock) return undefined;
		if (config.popout) {
			const shared = openerMock();
			if (shared) return shared;
		}
		const server = createControlServer(config.mockControl);
		shareMock(server, 110);
		return mockSocketFactory(server, 110);
	}

	/**
	 * Open a display page in a window of its own, for another monitor: the same shell, showing that
	 * page, observing the run with a subscription of its own. Every window shows the run's state and
	 * keeps Stop and Abort. False when the browser refused to open it.
	 */
	openDisplayWindow(pageId: string, test: 'random' | 'mimo_random' | 'shock' | 'srs' | 'sine' | 'mixed' | 'twr' | 'explorer' | 'recorder' | 'mimo_shock' | 'mimo_sine' | 'mimo_mixed' | 'mimo_twr' = 'random'): boolean {
		const q = new URLSearchParams(location.search);
		q.set('popout', '1');
		q.set('page', pageId);
		if (test !== 'random') q.set('test', test);
		else q.delete('test');
		this.windows += 1;
		const w = window.open(`${location.pathname}?${q.toString()}#acquire`, `hertzforge-display-${Date.now()}-${this.windows}`, 'popup,width=1280,height=820');
		return w !== null;
	}

	/** Bring a store up to date each time the control service connects; called where the app's effects are made. */
	private syncs(store: Syncable): void {
		$effect(() => {
			if (this.control.status === 'open') return untrack(() => syncWithRetry(store, () => this.control.status === 'open'));
		});
	}

	/** A display window: the control service only, the run's state and one page. */
	startDisplayWindow(): void {
		this.workspace = 'acquire';
		const mimo = this.config.popoutTest === 'mimo_random';
		const shock = this.config.popoutTest === 'shock';
		const srs = this.config.popoutTest === 'srs';
		const sine = this.config.popoutTest === 'sine';
		const mixed = this.config.popoutTest === 'mixed';
		const twr = this.config.popoutTest === 'twr';
		const explorer = this.config.popoutTest === 'explorer';
		const recorder = this.config.popoutTest === 'recorder';
		const mimoShock = this.config.popoutTest === 'mimo_shock';
		const mimoSine = this.config.popoutTest === 'mimo_sine';
		const mimoMixed = this.config.popoutTest === 'mimo_mixed';
		const mimoTwr = this.config.popoutTest === 'mimo_twr';
		$effect.root(() => {
			this.syncs(this.acquire);
			if (mimo) this.syncs(this.mimo);
			if (shock) this.syncs(this.shock);
			if (srs) this.syncs(this.srs);
			if (sine) this.syncs(this.sine);
			if (mixed) this.syncs(this.mixed);
			if (twr) this.syncs(this.twr);
			if (explorer) this.syncs(this.explorer);
			if (recorder) this.syncs(this.recorder);
			if (mimoShock) this.syncs(this.mimoShock);
			if (mimoSine) this.syncs(this.mimoSine);
			if (mimoMixed) this.syncs(this.mimoMixed);
			if (mimoTwr) this.syncs(this.mimoTwr);
		});
		if (mimo) this.mimoViews.watch();
		else if (shock) this.shockViews.watch();
		else if (srs) this.srsViews.watch();
		else if (sine) this.sineViews.watch();
		else if (mixed) this.mixedViews.watch();
		else if (twr) this.twrViews.watch();
		else if (explorer) this.explorerViews.watch();
		else if (recorder) this.recorderViews.watch();
		else if (mimoShock) this.mimoShockViews.watch();
		else if (mimoSine) this.mimoSineViews.watch();
		else if (mimoMixed) this.mimoMixedViews.watch();
		else if (mimoTwr) this.mimoTwrViews.watch();
		else this.display.watch();
		if (this.config.control) this.control.connect();
	}

	/** The test type whose run is live; null when none is; undefined until the control service has said. */
	get liveTest(): LiveTest {
		return liveTestOf(this.acquire, this.control.status, this.mimo, this.shock, this.srs, this.sine, this.twr, this.explorer, this.recorder, this.mixed, this.mimoShock, this.playback, this.mimoSine, this.modalTest, this.mimoMixed, this.mimoTwr, this.series, this.modelFinder);
	}

	/** Every test type's own store, for what the shell does with a run whatever its type. */
	get runs(): RunStores {
		return {
			random: this.acquire, sine: this.sine, mixed: this.mixed, shock: this.shock, srs: this.srs, twr: this.twr,
			recorder: this.recorder, explorer: this.explorer, playback: this.playback, modal_test: this.modalTest, model_finder: this.modelFinder,
			series: SERIES_RUN,
			mimo_random: this.mimo, mimo_shock: this.mimoShock, mimo_sine: this.mimoSine, mimo_mixed: this.mimoMixed, mimo_twr: this.mimoTwr
		};
	}

	/** How the run recorded in `folder` ended, while a screen still has it: what the mock analysis service cannot read. */
	private outcomeOf(folder: string): string | null {
		const runs = Object.values(this.runs) as { run?: { record?: { folder: string } | null; end?: { outcome: string } | null } | null }[];
		return runs.find((s) => s.run?.record?.folder === folder)?.run?.end?.outcome ?? null;
	}

	/** The run log fills the window, and every package is behind it. */
	get logFills(): boolean {
		return this.runLog.shown && !this.runLog.windowed && this.runLog.alone && !panes.shut('runlog');
	}

	/** The live run is the screen a person is at. */
	get atRun(): boolean {
		const live = this.tests.live;
		return live !== null && this.workspace === 'acquire' && this.tests.screen === live;
	}

	/** The live run's screen is on show, so the top bar need not offer the run and its Stop and Abort. */
	get runOnScreen(): boolean {
		return this.atRun && !this.logFills;
	}

	/** What an agent asks for that no pane on show says: its activity stands beside a test's screen, and can be folded there. */
	get requestsUnseen(): SeatRequest[] {
		const shown = this.workspace === 'acquire' && this.tests.type(this.tests.screen as TestTypeId) !== undefined && !this.logFills && !panes.folded('agent');
		return shown ? [] : this.acquire.agent.pending;
	}

	/** To the pane where an agent's request is answered, open and beside a test's screen: the live run's, else the last one shown, else the one asked for. */
	showRequest(): void {
		this.runLog.alone = false;
		this.go('acquire');
		if (this.tests.type(this.tests.screen as TestTypeId) === undefined) {
			const asked = this.acquire.agent.pending[0]?.runs[0]?.module as TestTypeId | undefined;
			this.tests.choose(this.tests.live ?? this.tests.last ?? asked ?? 'random');
		}
		panes.set('agent', false);
	}

	/** A test's run is what is on show: its Run step, or the screen of the run that is live. */
	get runShowing(): boolean {
		if (this.workspace !== 'acquire') return false;
		if (this.atRun) return true;
		const screen = this.tests.screen;
		if (screen === 'random') return this.acquire.tab === 'live';
		const store = screen ? this.runs[screen as keyof RunStores] : undefined;
		return !!store && 'step' in store && store.step === 'run';
	}

	/**
	 * A row of the project tree double-clicked, in any workspace: what it is opens where it is read
	 * or worked in, a setup on its test's screen, a run and data in Analysis and a report in Report.
	 * Renaming is F2 and the row's menu. Nothing leaves the screen of a live run, and nothing opened
	 * here is applied: a setup waits in its screen's draft, with its table to be reviewed.
	 */
	openFromTree(name: string): void {
		const kind = this.project.summary?.objects.find((o) => o.name === name)?.kind;
		if (!kind) return;
		const run = this.projectTests.runOf(name);
		if (this.runOnScreen) {
			this.project.notOpened = `${run ? 'The run' : nameSaid(name)} is selected. It opens once the run has ended, or from another package.`;
			return;
		}
		if (kind === 'test_setup' && this.config.control) {
			void this.projectTests.openSetupNamed(name).then((why) => (this.project.notOpened = why));
			return;
		}
		if (run) {
			this.projectTests.showRun(run);
			return;
		}
		if (kind === 'report') {
			this.go('report');
			void this.report.show(name);
			return;
		}
		this.go(ANALYSIS);
	}

	/** A test's own row double-clicked: its screen, with its setup there to be reviewed and applied. */
	openTestFromTree(id: string): void {
		const test = this.projectTests.all.find((t) => t.id === id);
		if (test) this.project.notOpened = this.projectTests.openTest(test);
	}

	start(): void {
		const from = placeAt(location.hash);
		if (from) this.go(from.workspace);
		window.addEventListener('hashchange', () => {
			const to = placeAt(location.hash);
			if (to) this.goTo(to);
			// a screen that cannot be shown now is not left standing in the address
			this.address(false);
		});

		let addressed = false;
		$effect.root(() => {
			// Fetch the catalog whenever the analysis service (re)connects.
			$effect(() => {
				if (this.analysis.status === 'open') void this.loadCatalog();
			});
			this.syncs(this.acquire);
			this.syncs(this.mimo);
			this.syncs(this.shock);
			this.syncs(this.srs);
			this.syncs(this.sine);
			this.syncs(this.mixed);
			this.syncs(this.twr);
			this.syncs(this.explorer);
			this.syncs(this.recorder);
			this.syncs(this.mimoShock);
			this.syncs(this.calibrate);
			this.syncs(this.calibrateSensor);
			this.syncs(this.mimoSine);
			this.syncs(this.mimoMixed);
			this.syncs(this.mimoTwr);
			this.syncs(this.series);
			this.syncs(this.playback);
			this.syncs(this.modalTest);
			this.syncs(this.modelFinder);
			$effect(() => {
				// the landing page is no package: a reload comes back to it
				if (this.landing.page) return;
				this.address(addressed);
				addressed = true;
			});
			// a run that is live has the window, and one that ended is what a project is named for
			let ran = false;
			$effect(() => {
				// undefined while the control service has not said: a connection that broke ends no run
				const live = this.liveTest;
				untrack(() => {
					if (live) {
						ran = true;
						this.landing.leave();
						this.project.askName = false;
						if (this.project.form) this.project.closeForm();
					} else if (live === null && ran) {
						ran = false;
						this.project.notOpened = null;
						this.project.runEnded(false);
					}
				});
			});
			if (!this.config.popout) {
				// what ends goes to the project, and what waited for the service goes once it is back
				$effect(() => {
					for (const store of Object.values(this.runs) as { isLive?: boolean; run?: { record?: { folder: string } | null } | null }[]) void [store.isLive, store.run?.record?.folder];
					void [this.acquire.isController, this.acquire.session, this.project.summary, this.series.underWay, this.landing.page];
					untrack(() => this.projectTests.see());
				});
				$effect(() => {
					if (this.projectTests.due) untrack(() => void this.projectTests.settle());
				});
			}
		});

		this.acquire.watch();
		this.mimo.watch();
		this.shock.watch();
		this.srs.watch();
		this.sine.watch();
		this.mixed.watch();
		this.twr.watch();
		this.explorer.watch();
		this.recorder.watch();
		this.mimoShock.watch();
		this.mimoSine.watch();
		this.mimoMixed.watch();
		this.mimoTwr.watch();
		this.playback.watch();
		this.modalTest.watch();
		this.modelFinder.watch();
		this.tests.watch();
		this.display.watch();
		this.mimoViews.watch();
		this.shockViews.watch();
		this.srsViews.watch();
		this.sineViews.watch();
		this.mixedViews.watch();
		this.twrViews.watch();
		this.explorerViews.watch();
		this.recorderViews.watch();
		this.mimoShockViews.watch();
		this.mimoSineViews.watch();
		this.mimoMixedViews.watch();
		this.mimoTwrViews.watch();
		this.playbackViews.watch();
		if (!this.config.popout) {
			this.project.expect();
			this.projectTests.watch();
		}
		this.analysis.connect();
		if (this.config.control) this.control.connect();
	}

	/** The rail's workspaces: without a control service, the analysis and the report alone. */
	get workspaces(): WorkspaceInfo[] {
		return shownWorkspaces(this.config.control, this.specifyShown);
	}

	/** The workspace on show, for its name: Specify's own, which `workspaceInfo` gives as Analysis. */
	get info(): WorkspaceInfo {
		return this.workspace === 'specify' ? SPECIFY : workspaceInfo(this.workspace);
	}

	/** Show the Specify workspace in the rail or take it out, and keep the choice; taken out while it is open, Analysis opens. */
	showSpecify(on: boolean): void {
		this.specifyShown = on;
		keepSpecifyShown(on);
		if (!on && this.workspace === 'specify') this.workspace = ANALYSIS;
	}

	go(workspace: Workspace): void {
		if (!canOpen(workspace, this.config.control)) workspace = ANALYSIS;
		this.landing.leave();
		const entering = workspace === 'acquire' && this.workspace !== 'acquire';
		this.workspace = workspace === 'specify' && this.specifyShown ? workspace : moduleOf(workspace);
		if (entering) this.tests.open();
	}

	/** The address of the screen on show, put in the browser's: as a new step of its history where the person moved (`moved`). */
	private address(moved: boolean): void {
		const to = addressOf({ workspace: this.workspace, screen: this.tests.screen, stage: this.specify.stage });
		if (location.hash === `#${to}`) return;
		// the address alone: the router keeps the history's own state, and warns of one written past it
		if (moved && !this.config.embed && isMove(location.hash, to)) location.hash = to;
		else location.replace(`#${to}`);
	}

	/** The place an address names, as Back and Forward ask for it. */
	private goTo(place: Place): void {
		this.go(place.workspace);
		if (place.workspace === 'acquire' && place.screen && place.screen !== this.tests.screen) this.tests.go(place.screen);
		if (this.workspace === 'specify' && place.stage !== undefined && place.stage !== this.specify.stage && place.stage < this.specify.stages.length) this.specify.pickStage(place.stage);
	}

	/** Go to the setup step of a test whose screen may stand on its last run. */
	toSetup(module: SetupModule): void {
		if (module === 'random') {
			this.acquire.tab = 'test';
			return;
		}
		const store = { classical_shock: this.shock, mimo_random: this.mimo, sine: this.sine, mixed: this.mixed, srs: this.srs, twr: this.twr, mimo_sine: this.mimoSine, mimo_shock: this.mimoShock, mimo_mixed: this.mimoMixed, mimo_twr: this.mimoTwr, playback: this.playback, explorer: this.explorer, recorder: this.recorder, modal_test: this.modalTest, model_finder: this.modelFinder }[module];
		store.step = 'setup';
	}

	/** A test type's screen in Acquire & Control, if it can be chosen now. */
	openTest(id: TestTypeId): boolean {
		this.go('acquire');
		return this.tests.choose(id);
	}

	/** The live run's screen, from anywhere in the shell (the top bar's run pill). */
	showRun(): void {
		this.runLog.alone = false;
		this.tests.showRun();
		this.go('acquire');
	}

	async loadCatalog(): Promise<void> {
		try {
			this.catalog = await this.analysis.request<Catalog>('catalog.list');
			this.catalogError = null;
		} catch (err) {
			this.catalogError = message(err);
		}
	}
}

let instance: AppState | null = null;

export function getApp(): AppState {
	if (!instance) {
		const config = readConfig(typeof location === 'undefined' ? '' : location.search);
		// before any store reads its drafts or its control lease
		if (config.embed && typeof window !== 'undefined') ownStorage('simulate.', ['sds.theme', UNITS_KEY, PANES_KEY]);
		instance = new AppState(config);
	}
	return instance;
}

// A hot update that reaches this module makes a new AppState with its own connections; the old
// ones are closed with it, or they stay open, answer the service's pings and keep the seat
// (2026-12-13: an edit during a run left the old connection holding control).
if (import.meta.hot) {
	import.meta.hot.dispose(() => {
		instance?.control.close();
		instance?.analysis.close();
		instance = null;
	});
}
