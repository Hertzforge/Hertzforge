/**
 * The Model Finder's working state, against the control service's `model_finder.*` methods
 * (schema/PROTOCOL.md, "Model Finder").
 *
 * The station, the channel table and the controller seat are the Acquire store's, shared by every
 * test type. What is here: the setup draft (kept across reloads), the references the service builds
 * from its breakpoint tables, the dry run with the plan, the run's state and log, a finished
 * burst's spectra and the frequency responses as they are read, and the verbs. The service plans,
 * predicts, judges, holds and stores; this store sends what a person chose and shows the answer.
 * It runs only on the simulator, which is the service's rule: `runsHere` carries its reason.
 */
import { untrack } from 'svelte';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { MimoReference, MimoReferenceResult } from '$lib/protocol/mimo';
import {
	isFinderRun,
	MODEL_FINDER_TOPICS,
	type FinderBurst,
	type FinderBurstSpectra,
	type FinderCheck,
	type FinderCheckResult,
	type FinderConfig,
	type FinderConfigResult,
	type FinderConfigureResult,
	type FinderFrf,
	type FinderGauge,
	type FinderLive,
	type FinderLogEntry,
	type FinderLogResult,
	type FinderMatrix,
	type FinderProtectionId,
	type FinderReleaseAction,
	type FinderRun,
	type FinderState
} from '$lib/protocol/modelFinder';
import type { ChannelRow, ReportItem, RunRecordRef, StationClass } from '$lib/protocol/types';
import type { ActionId, ActionState, RunHead, SetupStatus } from '../actions';
import { canonical } from '../mimo/mimoSetup';
import { modelName } from '../model/model';
import { recentModels } from '../model/storedModel.svelte';
import { recheckOnChange } from '../recheck.svelte';
import { regresses } from '../runOrder';
import { errorCount, type FieldErrors, heldStatus, type HeldKey } from '../setup';
import type { AcquireState } from '../store.svelte';
import { toRefusal, type Refusal } from '../words';
import { buildParams, defaultFinderSetup, draftKey, FINDER_SECTIONS, finderChannels, finderSectionOf, fitLines, fromFinderConfig, keyOf, localErrors, localWarnings, mergeFinderSetup, toFinderConfig, type FinderDraft, type FinderSection } from './finderSetup';
import { finderActions, finderIsLive, finderPrimary, type FinderVerbContext, lowerCeilingAction, releaseAction, settingAction, surveyAgainAction } from './finderVerbs';
import { findingWords } from './finderSetup';
import { ceilingInForce, chipState, closingTitle, FINDER_CHIP_WORDS, FINDER_OUTCOME_WORDS, FINDER_PHASE_WORDS } from './finderWords';

const SETUP_KEY = 'hertzforge.acquire.model_finder.setup.v1';
/** The setup this screen applied, by run: `{runId, key}`. */
const HELD_KEY = 'hertzforge.acquire.model_finder.held.v1';
const LOG_LIMIT = 500;

const isSurvey = (part: string | null): boolean => part === 'survey_again' || (!!part && part.endsWith('_survey')) || !!part?.startsWith('opening_survey');

function browserStorage(): Storage | null {
	try {
		return typeof window === 'undefined' ? null : window.localStorage;
	} catch {
		return null;
	}
}

const nanOut = (_k: string, v: unknown) => (typeof v === 'number' && Number.isNaN(v) ? '__NaN__' : v);
const nanIn = (_k: string, v: unknown) => (v === '__NaN__' ? NaN : v);

export interface FinderOptions {
	local?: Storage | null;
	/** Delay before a dry run after an edit, ms. */
	checkDelayMs?: number;
	/** A display window observes: it keeps no draft and checks nothing. */
	drafts?: boolean;
	/** The MIMO Random setup's reference as it stands, to copy into a test. */
	mimoReference?: () => MimoReference | null;
}

/** Said when a setup is applied, and taken back when a run starts. */
const APPLIED = 'Setup applied. Nothing has been driven.';

export class ModelFinderStore {
	readonly control: ServiceClient;
	private readonly localStore: Storage | null;
	private readonly checkDelayMs: number;
	private readonly drafts: boolean;
	private readonly mimoReference: () => MimoReference | null;

	// ---- the operator's draft --------------------------------------------------------------
	setup = $state<FinderDraft>(defaultFinderSetup());
	section = $state<string>('channels');
	step = $state<'setup' | 'run'>('setup');
	/** What the run's plots show: view choices, not part of the setup. Null burst: the latest. */
	shown = $state<{ gauge: number | null; drive: number | null; burst: number | null }>({ gauge: null, drive: null, burst: null });

	// ---- from the service ------------------------------------------------------------------
	status = $state.raw<FinderState | null>(null);
	served = $state.raw<FinderConfigResult | null>(null);
	private judged = $state.raw<FinderCheck | null>(null);
	/** What the service said of a reference it could not build, by the test's place. */
	private refErrors = $state.raw<Record<number, string[]>>({});
	checkedKey = $state('');
	private checkedAgainst = $state('');
	checking = $state(false);
	log = $state.raw<FinderLogEntry[]>([]);
	held = $state.raw<HeldKey | null>(null);
	frf = $state.raw<FinderFrf | null>(null);
	frfError = $state<string | null>(null);
	/** Every gauge and drive pair, read only while the screen shows them. */
	matrix = $state.raw<FinderMatrix | null>(null);
	matrixError = $state<string | null>(null);
	spectra = $state.raw<FinderBurstSpectra | null>(null);
	spectraError = $state<string | null>(null);
	/** The running response at the gauge on show, while something plays. */
	live = $state.raw<FinderLive | null>(null);
	/** This computer's time at which the run's clock read zero, ms; null before it starts. */
	private zeroMs = $state<number | null>(null);
	private tick = $state(Date.now());

	// ---- feedback --------------------------------------------------------------------------
	busy = $state<string | null>(null);
	#refusal = $state.raw<Refusal | null>(null);
	syncError = $state<string | null>(null);

	private built = new Map<string, MimoReferenceResult>();
	/** Counts what `built` holds, so what is derived from it follows. */
	private builtCount = $state(0);
	private reading = false;
	private readAgain = false;
	private checkSeq = 0;
	private frfSeq = 0;
	private matrixSeq = 0;
	private spectraSeq = 0;
	/** State events seen: a reply's state is older than any event that came after the call went out. */
	private events = 0;
	private logRun: string | null = null;
	private checkTimer: ReturnType<typeof setTimeout> | null = null;

	constructor(
		readonly acq: AcquireState,
		options: FinderOptions = {}
	) {
		this.control = acq.control;
		this.localStore = options.local === undefined ? browserStorage() : options.local;
		this.checkDelayMs = options.checkDelayMs ?? 300;
		this.drafts = options.drafts ?? true;
		this.mimoReference = options.mimoReference ?? (() => null);
		this.setup = this.read(SETUP_KEY, (v) => mergeFinderSetup(v as Partial<FinderDraft>)) ?? defaultFinderSetup();
		this.held = this.read(HELD_KEY, (v) => v as HeldKey);
		this.control.on(MODEL_FINDER_TOPICS.status, (d) => {
			this.events++;
			this.onStatus(d as unknown as FinderState);
		});
		this.control.on(MODEL_FINDER_TOPICS.log, (d) => {
			const e = d as unknown as { run_id: string; entries: FinderLogEntry[] };
			if (this.logRun && e.run_id === this.logRun) this.addLog(e.entries);
		});
	}

	private read<T>(key: string, as: (v: unknown) => T): T | null {
		try {
			const raw = this.localStore?.getItem(key);
			return raw ? as(JSON.parse(raw, nanIn)) : null;
		} catch {
			return null;
		}
	}

	private write(key: string, value: unknown) {
		try {
			this.localStore?.setItem(key, JSON.stringify(value, nanOut));
		} catch {
			/* storage refused; the draft just does not persist */
		}
	}

	// =========================================================================================
	// Derived state

	get connected(): boolean {
		return this.acq.connected;
	}

	get isController(): boolean {
		return this.acq.isController;
	}

	get rows(): ChannelRow[] {
		return this.acq.rows;
	}

	get channels() {
		return finderChannels(this.rows, this.setup);
	}

	/** The run the service holds, or null when it holds none. */
	get now(): FinderRun | null {
		return isFinderRun(this.status) ? this.status : null;
	}

	get isLive(): boolean {
		return finderIsLive(this.now);
	}

	get locked(): boolean {
		return this.isLive || this.acq.isLive;
	}

	get recordChannels(): number {
		return this.rows.filter((r) => r.enabled).length;
	}

	get recordRateHz(): number {
		return this.setup.estimation.fs_hz;
	}

	readonly key = $derived.by(() => draftKey(this.setup, this.rows));
	/** The configuration the draft makes; null while a test has no reference, or none is built from its tables yet. */
	readonly wire = $derived.by((): FinderConfig | null => {
		void this.builtCount;
		const d = $state.snapshot(this.setup) as FinderDraft;
		if (errorCount(this.local) > 0) return null;
		const controls = finderChannels(this.rows, d).controls;
		const list = d.tests.map((t) => {
			const params = buildParams(d, t, controls);
			return (params ? this.built.get(canonical(params))?.reference : t.held?.reference) ?? null;
		});
		return list.every((r) => r !== null) ? toFinderConfig(d, this.rows, list as MimoReference[]) : null;
	});
	readonly local = $derived.by((): FieldErrors => localErrors(this.setup, this.rows));

	/** The dry run for the draft, the applied table and the station as they stand, or null. */
	get current(): FinderCheck | null {
		return !this.acq.tableDirty && this.checkedKey === this.key && this.checkedAgainst === this.acq.judgedAgainst ? this.judged : null;
	}

	/** The plan shown in Setup: the draft's, else the applied setup's own. */
	get plan() {
		const n = this.now;
		// a ceiling a person raised is in the run's plan and not in the draft's
		if (n && this.setupStatus === 'applied') return n.plan;
		return this.current?.plan ?? null;
	}

	/** Whether the selected station may run it, as the service last said; null before it has. */
	get runsHere(): FinderCheck['runs_here'] | null {
		return this.current?.runs_here ?? (this.checkedAgainst === this.acq.judgedAgainst ? (this.judged?.runs_here ?? null) : null) ?? this.served?.check?.runs_here ?? null;
	}

	get fieldErrors(): FieldErrors {
		const out: FieldErrors = {};
		const add = (k: string, m: string) => {
			if (!(out[k] ??= []).includes(m)) out[k].push(m);
		};
		for (const [k, v] of Object.entries(this.local)) for (const m of v) add(k, m);
		if (this.current) {
			for (const e of this.current.errors) add(this.keyFor(e), findingWords(e));
			for (const [k, v] of Object.entries(this.refErrors)) for (const m of v) add(`series.${k}.reference`, m);
		}
		return out;
	}

	get fieldWarnings(): FieldErrors {
		const out: FieldErrors = {};
		for (const w of this.current?.warnings ?? []) (out[this.keyFor(w)] ??= []).push(w.message);
		for (const [k, v] of Object.entries(localWarnings(this.setup, this.rows, this.current?.plan ?? null))) (out[k] ??= []).push(...v);
		return out;
	}

	private keyFor(item: ReportItem): string {
		// the service speaks of the plan as a whole in a finding on no one field: the Levels tab's
		return item.reason === ('plan_note' as string) && (!item.field || item.field === 'config') ? 'levels' : keyOf(item, this.rows, this.setup);
	}

	get counts(): Record<string, { errors: number; warnings: number }> {
		const out = Object.fromEntries(FINDER_SECTIONS.map((s) => [s.id, { errors: 0, warnings: 0 }])) as Record<FinderSection, { errors: number; warnings: number }>;
		for (const [k, v] of Object.entries(this.fieldErrors)) out[finderSectionOf(k)].errors += v.length;
		for (const [k, v] of Object.entries(this.fieldWarnings)) out[finderSectionOf(k)].warnings += v.length;
		out.channels.errors += this.acq.tableErrorCount;
		return out;
	}

	get setupErrorCount(): number {
		return Object.values(this.counts).reduce((n, c) => n + c.errors, 0);
	}

	get setupStatus(): SetupStatus {
		const s = this.now;
		if (!s) return 'none';
		return heldStatus(this.held, s.run_id, this.key, this.acq.tableRevision);
	}

	private get verbContext(): FinderVerbContext {
		return { connected: this.connected, controller: this.isController, run: this.now, setup: this.setupStatus, setupErrors: this.setupErrorCount, pending: null, busy: this.busy, runsHere: this.runsHere };
	}

	get actions(): Record<ActionId, ActionState> {
		return finderActions(this.verbContext);
	}

	get primary(): ActionId | null {
		return finderPrimary(this.verbContext);
	}

	holdAction(action: FinderReleaseAction, reason: string, operator: string): ActionState {
		return releaseAction(this.verbContext, action, reason, operator);
	}

	/** Whether a person may survey the finished run's article again, and why not. */
	get again(): ActionState {
		return surveyAgainAction({ ...this.verbContext, run: this.now });
	}

	/** Whether the ceiling and the protections can be changed now, and why not. */
	get setting(): ActionState {
		return settingAction(this.verbContext);
	}

	/** Whether the typed ceiling can be lowered in the run now, and why not. */
	get lowering(): ActionState {
		return lowerCeilingAction(this.verbContext);
	}

	// ---- what the run's plots show ----------------------------------------------------------

	get gauges(): FinderGauge[] {
		return this.now?.plan.gauges ?? [];
	}

	get gauge(): FinderGauge | null {
		return this.gauges.find((g) => g.channel === this.shown.gauge) ?? this.gauges[0] ?? null;
	}

	get drive(): { channel: number; label: string } | null {
		const drives = this.now?.plan.drives ?? [];
		return drives.find((d) => d.channel === this.shown.drive) ?? drives[0] ?? null;
	}

	/** The finished burst on show: the one picked, else the latest. */
	get burst(): FinderBurst | null {
		const all = this.now?.bursts ?? [];
		return all.find((b) => b.n === this.shown.burst) ?? all.at(-1) ?? null;
	}

	// ---- the run as the shared run bar and notices read it ---------------------------------

	get record(): RunRecordRef | null {
		const r = this.now?.record;
		return r ? { folder: r.folder, streams: r.streams ? 'on' : 'off', problem: r.problem } : null;
	}

	get run(): RunHead | null {
		if (!this.status) return null;
		const s = this.now;
		const nothing = { mode: null, levels_db: null, level_db: null, at_level_s: null, remaining_at_level_s: null };
		if (!s) return { ...nothing, run_id: null, state: 'unconfigured', phase: 'idle', title: null, end: null, record: null };
		return {
			...nothing,
			run_id: s.run_id,
			state: chipState(s.state),
			phase: s.state === 'running' && s.part ? s.part : s.state,
			title: s.title,
			// a survey taken again is live while the run it belongs to has its end already
			end: s.end && s.state === 'finished' ? ({ outcome: s.end.outcome, message: s.end.message, at_s: null, level_db: null, trip: null } as unknown as RunHead['end']) : null,
			record: this.record
		};
	}

	/** The header has its own word for the level: this one is under the climb's ceiling. */
	readonly frame = null;
	readonly levelHidden = true;

	/** Seconds since the start, holds included. The service sends no state during a hold, so the clock counts on here until the end. */
	get elapsed(): number | null {
		const n = this.now;
		if (!n || this.zeroMs === null) return null;
		return n.end ? n.clock.elapsed_s : Math.max(n.clock.elapsed_s, (this.tick - this.zeroMs) / 1000);
	}
	/** Seconds driven and still to drive. A survey is counted by its frames, since the service sends no state while one plays. */
	get driven(): { driven_s: number; left_s: number; frame: number | null; frames: number | null } {
		const n = this.now;
		if (!n) return { driven_s: 0, left_s: 0, frame: null, frames: null };
		const { driven_s, left_s } = n.clock;
		const live = this.live;
		if (n.state !== 'running' || !isSurvey(n.part) || live?.what !== 'survey' || live.run_id !== n.run_id || live.part !== n.part) return { driven_s, left_s, frame: null, frames: null };
		const row = n.part === 'survey_again' ? 'closing_survey' : n.part;
		const whole = n.plan.rows.find((r) => r.part === row)?.time_s ?? 0;
		const played = Math.min(whole, live.frames * n.plan.grid.frame_s);
		// what the clock says already of this survey is not counted twice
		const before = n.surveys.reduce((s, x) => s + x.time_s, 0) + n.bursts.reduce((s, b) => s + b.time_s, 0);
		const more = Math.max(0, before + played - driven_s);
		return { driven_s: driven_s + more, left_s: Math.max(0, left_s - more), frame: live.frames, frames: Math.max(live.frames, Math.floor(whole / n.plan.grid.frame_s)) };
	}
	/** Nor does the header say a plain Completed of a run let past a hold, or whose article was not found unchanged. */
	get outcomeWords(): Record<string, string> {
		const found = this.now?.end ? closingTitle(this.now.closing) : null;
		if (found) return { ...FINDER_OUTCOME_WORDS, completed: `Completed, ${found}` };
		return this.now?.released.some((r) => r.action === 'continue') ? { ...FINDER_OUTCOME_WORDS, completed: 'Completed, Hold Released' } : FINDER_OUTCOME_WORDS;
	}
	/** Completed, and the closing survey or a released hold leaves something to look into. */
	get outcomeCaution(): boolean {
		const s = this.now;
		if (s?.end?.outcome !== 'completed') return false;
		return !['current', 'came_back'].includes(s.closing?.verdict ?? '') || s.released.some((r) => r.action === 'continue');
	}
	readonly stateWords = FINDER_CHIP_WORDS;
	readonly phaseWords = FINDER_PHASE_WORDS;

	get source(): { source: 'SIM' | 'HARDWARE'; cls: StationClass } | null {
		const s = this.now;
		return s ? { source: s.source, cls: s.station_class } : this.acq.source;
	}

	get session() {
		return this.acq.session;
	}

	get orphanDeadline() {
		return this.acq.orphanDeadline;
	}

	get refusal(): Refusal | null {
		return this.#refusal ?? this.acq.refusal;
	}

	set refusal(r: Refusal | null) {
		this.#refusal = r;
	}

	get note() {
		return this.acq.note;
	}

	claim() {
		return this.acq.claim();
	}

	release() {
		return this.acq.release();
	}

	dismissRefusal() {
		this.#refusal = null;
		this.acq.dismissRefusal();
	}

	dismissNote() {
		this.acq.dismissNote();
	}

	// =========================================================================================
	// Wiring

	watch(): () => void {
		return $effect.root(() => {
			// a refusal is about the setup as it was: an edit makes it old
			$effect(() => {
				void this.key;
				untrack(() => (this.#refusal = null));
			});
			$effect(() => {
				const drives = finderChannels(this.rows, this.setup).drives.length;
				untrack(() => fitLines(this.setup, drives));
			});
			$effect(() => {
				const d = $state.snapshot(this.setup);
				untrack(() => this.write(SETUP_KEY, d));
			});
			recheckOnChange(this, this.drafts);
			$effect(() => {
				if (!this.isLive) return;
				const timer = setInterval(() => (this.tick = Date.now()), 500);
				return () => clearInterval(timer);
			});
			// the running response is new with every state the service sends
			$effect(() => {
				const n = this.now;
				const gauge = this.gauge?.channel;
				const plays = n?.state === 'running' && n.part !== 'noise' && this.step === 'run' && gauge !== undefined;
				untrack(() => (plays ? void this.loadLive() : (this.live = null)));
			});
			// a survey sends no state while it plays, so its frames are asked for
			$effect(() => {
				const n = this.now;
				if (n?.state !== 'running' || !isSurvey(n.part) || this.step !== 'run') return;
				const timer = setInterval(() => void this.loadLive(), 1000);
				return () => clearInterval(timer);
			});
			// the frequency responses gain a level with each survey and each burst that ends
			$effect(() => {
				const n = this.now;
				const measured = n ? n.surveys.length + n.bursts.length : 0;
				const [gauge, drive] = [this.gauge?.channel, this.drive?.channel];
				if (n?.run_id && measured && gauge !== undefined && drive !== undefined && this.step === 'run') untrack(() => void this.loadFrf(gauge, drive));
			});
			$effect(() => {
				const [run, n, gauge] = [this.now?.run_id, this.burst?.n, this.gauge?.channel];
				if (run && n !== undefined && gauge !== undefined && this.step === 'run') untrack(() => void this.loadSpectra(n, gauge));
			});
		});
	}

	async sync(): Promise<void> {
		const seen = this.events;
		try {
			const [status, served] = await Promise.all([this.control.request<FinderState>('model_finder.status'), this.control.request<FinderConfigResult>('model_finder.config')]);
			this.syncError = null;
			this.served = served;
			// a state event that came meanwhile is newer than this answer
			if (this.events === seen) this.onStatus(status);
		} catch (err) {
			this.syncError = toRefusal('Read the control service', err).message;
			return;
		}
		if (this.drafts) this.scheduleCheck(0);
	}

	private onStatus(s: FinderState) {
		const was = isFinderRun(this.status) ? this.status : null;
		// A finished run goes live again only for a survey taken again, whose states carry the run's
		// end; one from before the end has none and is older than what is shown.
		const again = isFinderRun(s) && s.end !== null && finderIsLive(s);
		if (!again && regresses(was, s)) return;
		this.status = s;
		const id = s.run_id;
		// The model a run stored is there to be chosen on every test type's screen.
		if (this.drafts && isFinderRun(s) && s.model) recentModels(this.localStore).meet({ path: s.model.folder, name: modelName(s.model) });
		this.countFrom(isFinderRun(s) ? s : null, was);
		if (was?.run_id !== id) {
			this.frf = null;
			this.matrix = null;
			this.spectra = null;
			this.live = null;
			this.shown.burst = null;
			if (id) void this.readServed();
		}
		if (id !== this.logRun) void this.loadLog(id);
		if (finderIsLive(s) && this.acq.note?.text === APPLIED) this.acq.note = null;
		if (finderIsLive(s) && !finderIsLive(was) && this.step === 'setup') this.step = 'run';
	}

	/**
	 * Where the run's clock reads zero on this computer. A state may be old when it is read (none is
	 * sent during a hold), which can only put the zero late, so the earliest one seen stands.
	 */
	private countFrom(s: FinderRun | null, was: FinderRun | null) {
		this.tick = Date.now();
		if (!s || s.clock.started_unix === null) {
			this.zeroMs = null;
			return;
		}
		const same = was?.run_id === s.run_id && this.zeroMs !== null;
		const zero = this.tick - 1000 * s.clock.elapsed_s;
		this.zeroMs = Math.min(zero, same ? (this.zeroMs as number) : 1000 * s.clock.started_unix);
	}

	private addLog(entries: FinderLogEntry[]) {
		const have = new Map(this.log.map((e) => [e.seq, e]));
		for (const e of entries) have.set(e.seq, e);
		this.log = [...have.values()].sort((a, b) => a.seq - b.seq).slice(-LOG_LIMIT);
	}

	private async loadLog(runId: string | null): Promise<void> {
		this.log = [];
		this.logRun = runId;
		if (!runId) return;
		try {
			const res = await this.control.request<FinderLogResult>('model_finder.log', { since: 0 });
			if (this.logRun === runId) this.addLog(res.entries);
		} catch {
			/* the entries come with each log event */
		}
	}

	private async readServed(): Promise<void> {
		try {
			this.served = await this.control.request<FinderConfigResult>('model_finder.config');
		} catch {
			/* kept as it was */
		}
	}

	/** Read the frequency responses at every level so far, at one gauge from one drive. */
	async loadFrf(gauge: number, drive: number): Promise<void> {
		const seq = ++this.frfSeq;
		try {
			const res = await this.control.request<FinderFrf>('model_finder.frf', { gauge, drive });
			if (seq !== this.frfSeq) return;
			this.frf = res;
			this.frfError = null;
		} catch (err) {
			if (seq !== this.frfSeq) return;
			const r = toRefusal('Read the responses', err);
			// before the first survey is done there is nothing to draw, which the plot says itself
			this.frfError = r.reason === 'nothing_measured' ? null : r.message;
		}
	}

	/** Read the running response at the gauge on show. One is asked for at a time: a state that comes meanwhile asks once more after it. */
	async loadLive(): Promise<void> {
		if (this.reading) {
			this.readAgain = true;
			return;
		}
		this.reading = true;
		try {
			do {
				this.readAgain = false;
				const [run, gauge] = [this.now?.run_id, this.gauge?.channel];
				if (!run || gauge === undefined) break;
				const res = await this.control.request<FinderLive>('model_finder.live', { gauge });
				if (this.now?.run_id === run && this.now.state === 'running' && this.gauge?.channel === gauge) this.live = res;
			} while (this.readAgain);
		} catch {
			// the next state asks again; what is drawn is not left to look live
			this.live = null;
		} finally {
			this.reading = false;
		}
	}

	/** Read every gauge and drive pair at the levels named. */
	async loadMatrix(levels: number[]): Promise<void> {
		const seq = ++this.matrixSeq;
		try {
			const res = await this.control.request<FinderMatrix>('model_finder.frf_matrix', { levels });
			if (seq !== this.matrixSeq) return;
			this.matrix = res;
			this.matrixError = null;
		} catch (err) {
			if (seq !== this.matrixSeq) return;
			const r = toRefusal('Read the responses', err);
			this.matrixError = r.reason === 'nothing_measured' ? null : r.message;
		}
	}

	/** Read a finished burst's spectra at one gauge. */
	async loadSpectra(burst: number, gauge: number): Promise<void> {
		const seq = ++this.spectraSeq;
		try {
			const res = await this.control.request<FinderBurstSpectra>('model_finder.burst', { burst, gauge });
			if (seq !== this.spectraSeq) return;
			this.spectra = res;
			this.spectraError = null;
		} catch (err) {
			if (seq !== this.spectraSeq) return;
			this.spectra = null;
			this.spectraError = toRefusal('Read the burst', err).message;
		}
	}

	// =========================================================================================
	// The draft

	/** Start the draft from the configuration the service holds, so this screen edits that one. */
	adoptServed(): boolean {
		const c = this.served?.config;
		if (!c || this.locked) return false;
		this.setup = fromFinderConfig(c);
		if (this.now && this.served?.run_id === this.now.run_id) this.setHeld({ runId: this.now.run_id, key: this.key });
		return true;
	}

	/** Copy the MIMO Random setup's reference into a test. False when that setup has none. */
	takeMimoReference(k: number): boolean {
		const reference = this.mimoReference();
		const t = this.setup.tests[k];
		if (!reference || !t || this.locked) return false;
		t.held = { reference: JSON.parse(JSON.stringify(reference)) as MimoReference, from: 'Copied from the MIMO Random setup.' };
		return true;
	}

	get hasMimoReference(): boolean {
		return this.mimoReference() !== null;
	}

	/** Read a test's reference from a file on the control computer, on the setup's frame. */
	async importReference(k: number): Promise<boolean> {
		const t = this.setup.tests[k];
		const path = t?.path.trim();
		if (!t || !path || this.locked) return false;
		const res = await this.act<MimoReferenceResult>('Read the Reference', 'mimo_random.reference.import', { path, pair_path: null, grid: { ...this.setup.estimation }, repair: false });
		if (!res) return false;
		if (!res.reference) {
			this.#refusal = { verb: 'Read the Reference', reason: 'reference_invalid', code: 'refused', title: 'Reference Not Accepted', message: res.errors.map((e) => e.message).join(' ') || 'The reference was not accepted.', facts: [], detail: undefined };
			return false;
		}
		t.held = { reference: res.reference, from: `Read from ${path}.` };
		return true;
	}

	/** Every test's reference in order, built where it is a table; null when one could not be, which is said on its test. */
	private async references(d: FinderDraft): Promise<{ list: MimoReference[] | null; errors: Record<number, string[]> }> {
		const controls = finderChannels(this.rows, d).controls;
		const errors: Record<number, string[]> = {};
		const list = await Promise.all(
			d.tests.map(async (t, k) => {
				const params = buildParams(d, t, controls);
				if (!params) return t.held?.reference ?? null;
				const key = canonical(params);
				let res = this.built.get(key);
				if (!res) {
					res = await this.control.request<MimoReferenceResult>('mimo_random.reference.build_breakpoints', params as unknown as Record<string, unknown>);
					if (this.built.size > 40) this.built.clear();
					this.built.set(key, res);
					this.builtCount++;
				}
				if (!res.reference) errors[k] = res.errors.length ? res.errors.map((e) => e.message) : ['The service could not build this reference.'];
				return res.reference;
			})
		);
		return { list: list.every((r) => r !== null) ? (list as MimoReference[]) : null, errors };
	}

	scheduleCheck(delay = this.checkDelayMs) {
		if (this.checkTimer) clearTimeout(this.checkTimer);
		this.checkTimer = setTimeout(() => void this.checkSetup(), delay);
	}

	/** The service's verdict on the draft, with its plan (a dry run: needs no control). */
	async checkSetup(): Promise<FinderCheck | null> {
		if (this.checkTimer) clearTimeout(this.checkTimer);
		this.checkTimer = null;
		if (!this.connected || errorCount(this.local) > 0) return null;
		const key = this.key;
		const against = this.acq.judgedAgainst;
		const d = $state.snapshot(this.setup) as FinderDraft;
		const seq = ++this.checkSeq;
		const say = (check: FinderCheck, refs: Record<number, string[]> = {}) => {
			if (seq !== this.checkSeq) return;
			this.judged = check;
			this.refErrors = refs;
			this.checkedKey = key;
			this.checkedAgainst = against;
		};
		const nothing = { ok: false, errors: [], warnings: [], runs_here: this.runsHere ?? { allowed: true, reason: null, message: null }, plan: null };
		this.checking = true;
		try {
			const { list, errors } = await this.references(d);
			if (!list) {
				say(nothing, errors);
				return null;
			}
			const res = await this.control.request<FinderCheckResult>('model_finder.configure', { config: toFinderConfig(d, this.rows, list), dry_run: true });
			say(res.check);
			return res.check;
		} catch (err) {
			const r = toRefusal('Check the setup', err);
			if (r.reason === 'bad_params') say({ ...nothing, errors: [{ reason: 'out_of_range', field: typeof r.detail?.param === 'string' ? r.detail.param : 'config', message: r.message } as ReportItem] });
			return null;
		} finally {
			if (seq === this.checkSeq) this.checking = false;
		}
	}

	// =========================================================================================
	// The run

	private setHeld(h: { runId: string | null; key: string }) {
		const held = { ...h, table: this.acq.tableRevision };
		this.held = held;
		this.write(HELD_KEY, held);
	}

	/** Send the setup. A table with edits is applied first: the service plans from its own. */
	async apply(): Promise<boolean> {
		if (!this.actions.apply.enabled) return false;
		if (this.acq.tableDirty && !(await this.acq.applyTable())) return false;
		const key = this.key;
		const against = this.acq.judgedAgainst;
		let config;
		try {
			const { list, errors } = await this.references($state.snapshot(this.setup) as FinderDraft);
			if (!list) {
				this.refErrors = errors;
				await this.checkSetup();
				return false;
			}
			config = toFinderConfig($state.snapshot(this.setup) as FinderDraft, this.rows, list);
		} catch (err) {
			this.#refusal = toRefusal('Apply Setup', err);
			return false;
		}
		const res = await this.act<FinderConfigureResult>('Apply Setup', 'model_finder.configure', { config });
		if (!res) {
			const r = this.#refusal;
			if (r?.reason === ('config_invalid' as string) && r.detail) {
				this.judged = r.detail as unknown as FinderCheck;
				this.checkedKey = key;
				this.checkedAgainst = against;
			}
			return false;
		}
		this.setHeld({ runId: res.state.run_id, key });
		this.acq.applied?.('model_finder', config, key);
		this.served = { run_id: res.state.run_id, config, check: res.check };
		this.onStatus(res.state);
		this.acq.fleetingNote({ tone: 'pass', text: APPLIED });
		return true;
	}

	/** A run verb: its answer is the state, unless an event newer than the call has come. */
	private async verb(words: string, method: string, params: Record<string, unknown> = {}, exclusive = true): Promise<boolean> {
		const seen = this.events;
		const res = await this.act<FinderState>(words, method, params, exclusive);
		if (res && this.events === seen) this.onStatus(res);
		return res !== null;
	}

	/** Open the station and the run's record; nothing is driven. */
	async arm(): Promise<boolean> {
		if (!this.actions.arm.enabled) return false;
		const ok = await this.verb('Arm', 'model_finder.arm');
		if (ok) this.step = 'run';
		else void this.sync();
		return ok;
	}

	/** Start the noise floor, the surveys and the climb, arming first when that is still to do. */
	async start(): Promise<boolean> {
		if (!this.actions.start.enabled) return false;
		if (this.now?.state === 'configured' && !(await this.arm())) return false;
		const ok = await this.verb('Start', 'model_finder.start');
		if (!ok) void this.sync();
		return ok;
	}

	/** A person's word at a hold, with their name and the reason kept in the record. */
	releaseHold(action: FinderReleaseAction, reason: string, operator: string): Promise<boolean> {
		if (!this.holdAction(action, reason, operator).enabled) return Promise.resolve(false);
		return this.verb(action === 'continue' ? 'Continue' : 'End the Climb', 'model_finder.release', { action, reason: reason.trim(), operator: operator.trim() });
	}

	/** One more low-level survey of the finished run's article, compared with the opening one, asked for by the person who typed their name. The drives come on at once. */
	surveyAgain(operator: string): Promise<boolean> {
		if (!this.again.enabled || !operator.trim()) return Promise.resolve(false);
		return this.verb('Survey Again', 'model_finder.survey_again', { operator: operator.trim() });
	}

	/** Turn a protection off or on again: a person's act, with a reason. */
	async setProtection(protection: FinderProtectionId, on: boolean, reason: string): Promise<boolean> {
		if (!this.setting.enabled || !reason.trim()) return false;
		return this.change('Change the Protection', 'model_finder.set_protection', { protection, on, reason: reason.trim() });
	}

	/** Set the climb's ceiling on the applied setup: a person's act, with a reason. With their typed name it is the ceiling for this article. */
	async setCeiling(ceiling_percent: number, reason: string, operator?: string): Promise<boolean> {
		if (operator !== undefined && !operator.trim()) return false;
		if (!this.setting.enabled || !reason.trim() || !Number.isFinite(ceiling_percent)) return false;
		return this.change('Set the Ceiling', 'model_finder.set_ceiling', { ceiling_percent, reason: reason.trim(), ...(operator !== undefined && { operator: operator.trim() }) });
	}

	/** Lower the ceiling a person typed while the run is live. The service refuses a higher one. */
	async lowerCeiling(ceiling_percent: number, reason: string, operator: string): Promise<boolean> {
		if (!this.lowering.enabled || !reason.trim() || !operator.trim() || !(ceiling_percent > 0 && !!this.now && ceiling_percent < ceilingInForce(this.now.ceiling))) return false;
		return this.change('Lower the Ceiling', 'model_finder.set_ceiling', { ceiling_percent, reason: reason.trim(), operator: operator.trim() });
	}

	private async change(words: string, method: string, params: Record<string, unknown>): Promise<boolean> {
		const seen = this.events;
		const res = await this.act<FinderConfigureResult>(words, method, params);
		if (res && this.events === seen) this.onStatus(res.state);
		return res !== null;
	}

	/** Ramp the drives down and end the run: any screen may. */
	stop(): Promise<boolean> {
		return this.verb('Stop', 'model_finder.stop', {}, false);
	}

	/** Take the drives to zero at once: any screen may. */
	abort(): Promise<boolean> {
		return this.verb('Abort', 'model_finder.abort', {}, false);
	}

	/** A new run from the same configuration. */
	async reset(): Promise<boolean> {
		const held = this.setupStatus === 'applied' ? this.held : null;
		if (!(await this.verb('New Run', 'model_finder.reset'))) return false;
		if (held && this.now) this.setHeld({ runId: this.now.run_id, key: held.key });
		return true;
	}

	// The shared run bar's other verbs do not apply to this test type.
	proceed = () => Promise.resolve(false);
	setMode = () => Promise.resolve(false);
	level = () => Promise.resolve(null);
	goTo = () => Promise.resolve(null);

	private async act<R>(verb: string, method: string, params: Record<string, unknown> = {}, exclusive = true): Promise<R | null> {
		if (exclusive) this.busy = verb;
		this.#refusal = null;
		try {
			return await this.control.request<R>(method, params);
		} catch (err) {
			this.#refusal = toRefusal(verb, err);
			return null;
		} finally {
			if (exclusive && this.busy === verb) this.busy = null;
		}
	}
}
