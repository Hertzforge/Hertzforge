/**
 * MIMO TWR's working state, against the control service's `mimo_twr.*` and `laws.*` methods
 * (schema/PROTOCOL.md, "MIMO TWR", "Control Laws").
 *
 * The station, the channel table and the controller seat are the service's and shared by every
 * test type: they stay in the Acquire store, and this one reads them from there. What is MIMO TWR's
 * own is here: the setup draft (kept across reloads), the reference sets imported and their facts,
 * the dry run of the setup, the law catalog of the `twr_mimo` world, the run's state and its play
 * rows, the operator's answers to a prediction hold, and the verbs. The service holds the truth and
 * computes every number; this store keeps the operator's edits beside it and sends them when told.
 *
 * The law panel lists whatever the catalog holds for the world that accepts the setup's shape; the
 * laws that do not are listed apart, each with why. No law is named here.
 */

import { startsOnStation } from '../stationNow.svelte';
import { untrack } from 'svelte';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { ChannelRow, LogEntry, RunRecordRef, SimStation, StationClass } from '$lib/protocol/types';
import type { LawsListResult } from '$lib/protocol/mimo';
import {
	MIMO_TWR_REFERENCE_IMPORT,
	MIMO_TWR_TOPICS,
	MIMO_TWR_WORLD,
	type MimoTwrConfig,
	type MimoTwrConfigResult,
	type MimoTwrConfigureResult,
	type MimoTwrDryRunResult,
	type MimoTwrHoldAnswer,
	type MimoTwrLawEntry,
	type MimoTwrLevelParams,
	type MimoTwrLevelResult,
	type MimoTwrLive,
	type MimoTwrLogResult,
	type MimoTwrPlayRow,
	type MimoTwrPlaysResult,
	type MimoTwrReferenceFacts,
	type MimoTwrReferenceImportResult,
	type MimoTwrState,
	type MimoTwrUnseenHoldChoice
} from '$lib/protocol/mimoTwr';
import { holdForLimits, type ActionId, type ActionState, type RunHead, type SetupStatus } from '../actions';
import { lawParamErrors, lawValues } from '../law/lawForm';
import { canonical } from '../mimo/mimoSetup';
import { actionable } from '../table';
import { regresses } from '../runOrder';
import { errorCount, mergeErrors, type FieldErrors, heldStatus, type HeldKey } from '../setup';
import { recheckOnChange } from '../recheck.svelte';
import type { AcquireState } from '../store.svelte';
import { toRefusal, type Refusal } from '../words';
import { defaultMtwrSetup, fitMtwrChannels, fromMtwrConfig, lawRefusal, localErrors, mergeMtwrSetup, mtwrByKey, mtwrSectionOf, MTWR_SECTIONS, toMtwrConfig, useReference, type MtwrDraft, type MtwrSection } from './mtwrSetup';
import { mtwrBarActions, mtwrIsLive, mtwrOwnActions, mtwrPrimary, mtwrStartNeeds, mtwrStartWaits, type MtwrOwnVerb, type MtwrVerbContext } from './mtwrVerbs';
import { endWords, isPredictionHold, outOfReachPct, MTWR_OUTCOME_WORDS, MTWR_PHASE_WORDS, MTWR_STATE_WORDS, UNSEEN_CHOICE_WORDS } from './mtwrWords';
import { headed } from '../setupFiles/setupFile';
import { endBrought, originNow, takeBrought } from '../setupFiles/brought';
import { modelWords, TWR_STRUCTURE_WORDS } from '../simModels';
import { seatSize, servedWaits, stationWaits } from './mtwrStation';

const SETUP_KEY = 'hertzforge.acquire.mimo_twr.setup.v1';
const HELD_KEY = 'hertzforge.acquire.mimo_twr.held.v1';
const SETS_KEY = 'hertzforge.acquire.mimo_twr.references.v1';

function storageOf(): Storage | null {
	try {
		return typeof window === 'undefined' ? null : window.localStorage;
	} catch {
		return null;
	}
}

function read(storage: Storage | null, key: string): string | null {
	try {
		return storage?.getItem(key) ?? null;
	} catch {
		return null;
	}
}

function write(storage: Storage | null, key: string, value: string | null) {
	try {
		if (!storage) return;
		if (value === null) storage.removeItem(key);
		else storage.setItem(key, value);
	} catch {
		/* storage refused; the draft just does not persist */
	}
}

const nanOut = (_k: string, v: unknown) => (typeof v === 'number' && Number.isNaN(v) ? '__NaN__' : v);
const nanIn = (_k: string, v: unknown) => (v === '__NaN__' ? NaN : v);

export function saveMtwrSetup(d: MtwrDraft): string {
	return JSON.stringify(d, nanOut);
}

export function loadMtwrSetup(raw: string | null): MtwrDraft {
	if (!raw) return defaultMtwrSetup();
	try {
		return mergeMtwrSetup(JSON.parse(raw, nanIn) as Partial<MtwrDraft>);
	} catch {
		return defaultMtwrSetup();
	}
}

/** The operator's answer for one held control, as the hold card edits it. */
export interface HoldChoice {
	choice: 'judge_reachable' | 'widen_tolerance' | null;
	/** The widened gate, percent. */
	gate_pct: number;
}

export { outOfReachPct };

/** The least whole-percent gate over what is out of reach, the widened gate the card offers first. */
export function widenedGateMin(c: { unreachable_pct: number; untrusted_pct: number }): number {
	return Math.floor(outOfReachPct(c)) + 1;
}

/**
 * The answers to send for a prediction hold, or why they cannot go yet: every held control needs a
 * choice, and a widened gate is a number over what is out of reach for the control.
 */
export function holdAnswers(held: { channel: string; unreachable_pct: number; untrusted_pct: number }[], choices: Record<string, HoldChoice>): { answers: MimoTwrHoldAnswer[]; problem: string | null } {
	const answers: MimoTwrHoldAnswer[] = [];
	for (const c of held) {
		const a = choices[c.channel];
		if (!a?.choice) return { answers: [], problem: `Choose for control ${c.channel}: judge it against the reachable reference, or widen its gate.` };
		if (a.choice === 'judge_reachable') answers.push({ channel: c.channel, choice: 'judge_reachable' });
		else {
			const out = outOfReachPct(c);
			if (!Number.isFinite(a.gate_pct) || !(a.gate_pct > out)) return { answers: [], problem: `Control ${c.channel}'s widened gate must be over its ${Number(out.toFixed(1))} % out of reach.` };
			if (a.gate_pct > 100) return { answers: [], problem: `Control ${c.channel}'s gate is at most 100 %.` };
			answers.push({ channel: c.channel, choice: 'widen_tolerance', gate_pct: a.gate_pct });
		}
	}
	return { answers, problem: null };
}

export interface MtwrOptions {
	local?: Storage | null;
	checkDelayMs?: number;
	/** A display window observes: it keeps no draft and checks nothing. */
	drafts?: boolean;
}

/** The phases that run with no play in flight, so with no live frame to carry the clock. */
const QUIET_PHASES = new Set<string>(['sysid', 'predicting']);
/** How often the clock is read in those phases, ms. */
const CLOCK_MS = 1000;

export class MimoTwrStore {
	readonly control: ServiceClient;
	private readonly localStore: Storage | null;
	private readonly checkDelayMs: number;
	private readonly drafts: boolean;

	setup = $state<MtwrDraft>(defaultMtwrSetup());
	section = $state<MtwrSection>('channels');
	step = $state<'setup' | 'run'>('setup');
	/** The reference sets imported here, by SHA-256: what the screen shows of each (its rate, length, columns and units). */
	sets = $state.raw<Record<string, MimoTwrReferenceFacts>>({});
	/** The operator's answers to a prediction hold, by control. */
	holdChoices = $state<Record<string, HoldChoice>>({});

	status = $state.raw<MimoTwrState | null>(null);
	live = $state.raw<MimoTwrLive | null>(null);
	served = $state.raw<MimoTwrConfigResult | null>(null);
	check = $state.raw<MimoTwrDryRunResult | null>(null);
	checkedKey = $state('');
	checking = $state(false);
	/** The config the last dry run checked, to place its findings on the draft's rows. */
	private checkedConfig: MimoTwrConfig | null = null;
	/** Every law of the `twr_mimo` world the catalog lists, built in first. */
	laws = $state.raw<MimoTwrLawEntry[] | null>(null);
	lawProblems = $state.raw<{ file: string; reason: string }[]>([]);
	plays = $state.raw<MimoTwrPlayRow[]>([]);
	log = $state.raw<LogEntry[]>([]);
	held = $state.raw<HeldKey | null>(null);

	busy = $state<string | null>(null);
	#refusal = $state.raw<Refusal | null>(null);
	syncError = $state<string | null>(null);

	private checkSeq = 0;
	private playsRun: string | null = null;
	private checkTimer: ReturnType<typeof setTimeout> | null = null;

	constructor(
		readonly acq: AcquireState,
		options: MtwrOptions = {}
	) {
		this.control = acq.control;
		this.localStore = options.local === undefined ? storageOf() : options.local;
		this.checkDelayMs = options.checkDelayMs ?? 300;
		this.drafts = options.drafts ?? true;
		this.setup = loadMtwrSetup(read(this.localStore, SETUP_KEY));
		startsOnStation({ get: () => this.setup, set: (d) => (this.setup = d), fresh: defaultMtwrSetup, locked: () => this.locked });
		for (const [key, set] of [[HELD_KEY, 'held'], [SETS_KEY, 'sets']] as const) {
			const raw = read(this.localStore, key);
			if (!raw) continue;
			try {
				if (set === 'held') this.held = JSON.parse(raw);
				else this.sets = JSON.parse(raw);
			} catch {
				/* kept empty */
			}
		}
		this.control.on(MIMO_TWR_TOPICS.state, (d) => this.onStatus(d as unknown as MimoTwrState));
		this.control.on(MIMO_TWR_TOPICS.live, (d) => (this.live = d as unknown as MimoTwrLive));
		this.control.on(MIMO_TWR_TOPICS.log, (d) => {
			const e = d as unknown as { run_id: string; entries: LogEntry[] };
			if (this.status?.run_id && e.run_id !== this.status.run_id) return;
			const have = new Set(this.log.map((x) => x.seq));
			this.log = [...this.log, ...e.entries.filter((x) => !have.has(x.seq))];
		});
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

	get isLive(): boolean {
		return mtwrIsLive(this.status);
	}

	get locked(): boolean {
		return this.isLive || this.acq.isLive;
	}

	/** The reference set the draft names, when it was imported here. */
	get reference(): MimoTwrReferenceFacts | null {
		return this.sets[this.setup.reference.sha256] ?? null;
	}

	/** The laws that accept the setup's shape, in the catalog's order. */
	get offeredLaws(): MimoTwrLawEntry[] {
		return (this.laws ?? []).filter((l) => lawRefusal(l, this.setup.controls.length, this.setup.drives.length) === null);
	}

	/** The laws that do not accept the setup's shape, each with why. */
	get refusedLaws(): { law: MimoTwrLawEntry; why: string }[] {
		return (this.laws ?? []).flatMap((law) => {
			const why = lawRefusal(law, this.setup.controls.length, this.setup.drives.length);
			return why ? [{ law, why }] : [];
		});
	}

	get law(): MimoTwrLawEntry | null {
		return this.offeredLaws.find((l) => l.id === this.setup.law.id) ?? null;
	}

	/** What took the place of the reference set the draft came with; null while it holds that one, or came with none. */
	get replacedBy(): string | null {
		const { sha256, brought } = this.setup.reference;
		return brought && brought.sha256 !== sha256 ? 'another reference set imported here' : null;
	}

	readonly wire = $derived.by((): MimoTwrConfig => headed(toMtwrConfig(this.setup, (this.laws ?? []).find((l) => l.id === this.setup.law.id) ?? null), originNow(this.acq.origins.mimo_twr, this.replacedBy)));
	/** The simulator's structure the station names (Configure), null on hardware. The service checks it at configure and arm, so another one is a setup to apply again. */
	get stationModel(): string | null {
		const sel = this.acq.selected;
		return sel?.kind === 'sim' ? (sel.simulator?.twr_structure ?? null) : null;
	}

	/** What the station lacks for this setup, each a sentence: as the service's check of it says, or read here until one stands. */
	get stationWaits(): string[] {
		const structures = this.acq.stations?.stations.find((s): s is SimStation => s.kind === 'sim')?.models.twr_structure ?? [];
		const words = Object.fromEntries(structures.map((m) => [m.name, modelWords(m, TWR_STRUCTURE_WORDS)]));
		const rows = this.acq.server?.channels ?? [];
		const seeded = this.acq.origins.mimo_twr?.kind === 'seed';
		if (this.check?.start_waits && this.checkedKey === this.key) return servedWaits(this.check.start_waits, words, { structures, ...seatSize(rows), fsHz: this.setup.fs_hz, seeded });
		return stationWaits(this.acq.selected, structures, rows, this.setup.fs_hz, words, seeded);
	}

	/** All that holds Start beside the setup itself, before the setup is applied too. */
	get startNeeds(): string[] {
		return mtwrStartNeeds(this.verbContext);
	}

	/** All that holds Start of the run the service has. */
	get startWaits(): string[] {
		return mtwrStartWaits(this.verbContext);
	}

	readonly key = $derived(canonical({ config: this.wire, model: this.stationModel }));
	readonly local = $derived.by((): FieldErrors => mergeErrors(localErrors(this.setup, this.reference), lawParamErrors(this.law, this.setup.law.params)));

	get fieldErrors(): FieldErrors {
		const fromCheck = this.check && this.checkedKey === this.key ? mtwrByKey(this.check.errors, this.checkedConfig) : {};
		const refused = this.refusedLaws.find((r) => r.law.id === this.setup.law.id);
		const lawMissing: FieldErrors = this.laws && !this.law ? { 'law.id': [refused ? refused.why : this.offeredLaws.length ? 'Choose a control law for this setup.' : 'The catalog holds no control law for this setup.'] } : {};
		return mergeErrors(mergeErrors(mergeErrors(this.local, fromCheck), lawMissing), this.armFindings);
	}

	/** An arm refused for a field of the setup (a drive with no ceiling, or an unseen drive stop off, on a hardware station) marks that field. */
	get armFindings(): FieldErrors {
		const r = this.#refusal;
		if (r?.reason !== 'ceiling_missing' && r?.reason !== 'unseen_guard_off') return {};
		const d = (r.detail ?? {}) as { errors?: MimoTwrDryRunResult['errors'] };
		return mtwrByKey(d.errors ?? [], this.served?.config ?? null);
	}

	/** What the check warns of. What the station lacks is in the list of what holds Start. */
	get fieldWarnings(): FieldErrors {
		return this.check && this.checkedKey === this.key ? mtwrByKey(actionable(this.check.warnings).filter((w) => w.field !== 'station.simulator'), this.checkedConfig) : {};
	}

	get counts(): Record<MtwrSection, { errors: number; warnings: number }> {
		const out = Object.fromEntries(MTWR_SECTIONS.map((s) => [s.id, { errors: 0, warnings: 0 }])) as Record<MtwrSection, { errors: number; warnings: number }>;
		for (const [k, v] of Object.entries(this.fieldErrors)) out[mtwrSectionOf(k)].errors += v.length;
		for (const [k, v] of Object.entries(this.fieldWarnings)) out[mtwrSectionOf(k)].warnings += v.length;
		out.channels.errors += this.acq.tableErrorCount;
		return out;
	}

	get setupErrorCount(): number {
		return Object.values(this.counts).reduce((n, c) => n + c.errors, 0);
	}

	get setupStatus(): SetupStatus {
		const s = this.status;
		if (!s || s.state === 'unconfigured') return 'none';
		return heldStatus(this.held, s.run_id, this.key, this.acq.tableRevision);
	}

	get pending(): string | null {
		if (!this.laws) return 'The law catalog has not been read yet.';
		return null;
	}

	get runConfig(): MimoTwrConfig | null {
		return this.served?.config ?? null;
	}

	/** The latest numbers: the live frame's where it is for this run, else the state's. */
	get now(): MimoTwrState | null {
		const s = this.status;
		const l = this.live;
		if (!s || !l || l.run_id !== s.run_id) return s;
		return { ...s, phase: l.phase, state: l.state, level_db: l.level_db, rung: l.rung, plays: l.plays, t_s: l.t_s };
	}

	/** The run's controls, drives and limit channels by their channel table ids, from the setup it runs. */
	private runIds(role: 'control' | 'drive' | 'limit' | 'monitor'): string[] {
		const c = this.runConfig;
		if (c) return c.channels.filter((x) => x.role === role).map((x) => x.channel);
		return this.wire.channels.filter((x) => x.role === role).map((x) => x.channel);
	}

	get runControls(): string[] {
		return this.runIds('control');
	}

	/**
	 * Whether the run's unseen drive guard judges drive in the band as well as outside it: with
	 * more drives than controls only. With as many controls as drives or more it judges the drive
	 * outside the band alone.
	 */
	get judgesInBand(): boolean {
		return this.runDrives.length > this.runControls.length;
	}

	get runDrives(): { channel: string; ceiling_vpk: number }[] {
		const c = this.runConfig ?? this.wire;
		return c.channels.filter((x) => x.role === 'drive').map((x) => ({ channel: x.channel, ceiling_vpk: x.ceiling_vpk ?? NaN }));
	}

	get runLimits(): { channel: string; peak: number | null; running_rms: number | null }[] {
		const c = this.runConfig ?? this.wire;
		return c.channels.filter((x) => x.role === 'limit').map((x) => ({ channel: x.channel, peak: x.limit?.peak ?? null, running_rms: x.limit?.running_rms ?? null }));
	}

	/** The held controls of a prediction hold, with the two parts of what is out of reach. */
	get heldControls(): { channel: string; unreachable_pct: number; untrusted_pct: number; gate_pct: number }[] {
		if (!isPredictionHold(this.status)) return [];
		return (this.status?.prediction?.controls ?? []).filter((c) => c.held);
	}

	get holdResult() {
		return holdAnswers(this.heldControls, this.holdChoices);
	}

	private get verbContext(): MtwrVerbContext {
		return {
			connected: this.connected,
			controller: this.isController,
			run: this.now,
			setup: this.setupStatus,
			setupErrors: this.setupErrorCount,
			busy: this.busy,
			pending: this.pending,
			holdProblem: this.holdResult.problem,
			tableRestored: !!this.acq.restored,
			stationWaits: this.stationWaits,
			limitsWait: this.acq.limitsWait
		};
	}

	get actions(): Record<ActionId, ActionState> {
		return holdForLimits(mtwrBarActions(this.verbContext), this.acq.limitsWait);
	}

	get primary(): ActionId | null {
		return mtwrPrimary(this.verbContext);
	}

	get own(): Record<MtwrOwnVerb, ActionState> {
		return mtwrOwnActions(this.verbContext);
	}

	// ---- the run as the shared run bar and notices read it ---------------------------------

	get run(): RunHead | null {
		const s = this.now;
		if (!s) return null;
		return {
			run_id: s.run_id,
			state: s.state,
			phase: s.phase,
			title: s.title,
			mode: s.mode,
			levels_db: s.levels_db,
			alarms_off_db: s.alarms_off_db,
			aborts_off_db: s.aborts_off_db,
			level_db: s.level_db,
			at_level_s: null,
			remaining_at_level_s: null,
			// The shared card says the outcome and when; the run card's own line says what stopped it, naming the channel.
			end: s.end ? { outcome: s.end.outcome as NonNullable<RunHead['end']>['outcome'], message: endWords(s.end, this.runConfig?.fs_hz ?? this.setup.fs_hz), at_s: s.t_s, level_db: s.level_db, trip: null } : null,
			record: s.record ?? null
		} as RunHead;
	}

	get record(): RunRecordRef | null {
		return this.status?.record ?? null;
	}

	get recordChannels(): number {
		return this.rows.filter((r) => r.enabled).length;
	}

	get recordRateHz(): number {
		return this.setup.fs_hz;
	}

	readonly frame = null;
	readonly outcomeWords: Record<string, string> = MTWR_OUTCOME_WORDS;
	readonly phaseWords: Record<string, string> = MTWR_PHASE_WORDS;
	readonly stateWords: Record<string, string> = MTWR_STATE_WORDS;

	/** Station time since the run armed. */
	get elapsed(): number | null {
		return this.status && this.status.state !== 'unconfigured' && this.status.state !== 'configured' ? this.status.t_s : null;
	}

	get source(): { source: 'SIM' | 'HARDWARE'; cls: StationClass } | null {
		const s = this.status;
		if (s?.run_id && s.source && s.station) return { source: s.source, cls: s.station.class };
		return this.acq.source;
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

	/** The ladder sets the level: the shared bar's level and mode verbs are not offered. */
	setMode() {}
	level() {}
	goTo() {}

	dismissRefusal() {
		this.#refusal = null;
		this.acq.dismissRefusal();
	}

	dismissNote() {
		this.acq.dismissNote();
	}

	// =========================================================================================
	// Wiring

	/** Keep the draft across reloads, fit it to the table, and re-check it as it changes. */
	watch(): () => void {
		return $effect.root(() => {
			$effect(() => {
				const text = saveMtwrSetup($state.snapshot(this.setup) as MtwrDraft);
				untrack(() => write(this.localStore, SETUP_KEY, text));
			});
			$effect(() => {
				const rows = this.acq.rows;
				void rows.map((r) => [r.enabled, r.role, r.index]);
				const held = this.acq.draftsHeld;
				untrack(() => {
					if (this.drafts && !this.locked && !held) fitMtwrChannels(this.setup, rows);
				});
			});
			$effect(() => {
				void this.setup.controls.length;
				void this.setup.drives.length;
				void this.laws;
				untrack(() => this.fitLaw());
			});
			recheckOnChange(this, this.drafts);
			// Identification and the prediction run for minutes with no play in flight, so no live
			// frame and no state event comes; the clock is read once a second meanwhile (the NI
			// loopback, 2026-12-13: Elapsed read 0.0 s through the whole identification).
			$effect(() => {
				const s = this.status;
				if (!s || s.state !== 'running' || !QUIET_PHASES.has(s.phase)) return;
				const timer = setInterval(() => void this.readClock(), CLOCK_MS);
				return () => clearInterval(timer);
			});
		});
	}

	private async readClock(): Promise<void> {
		try {
			const s = await this.control.request<MimoTwrState>('mimo_twr.state');
			if (s) this.onStatus(s);
		} catch {
			/* the next tick reads it */
		}
	}

	async sync(): Promise<void> {
		const c = this.control;
		try {
			const [status, served, laws] = await Promise.all([
				c.request<MimoTwrState>('mimo_twr.state'),
				c.request<MimoTwrConfigResult>('mimo_twr.config'),
				c.request<LawsListResult>('laws.list', { world: MIMO_TWR_WORLD })
			]);
			this.syncError = null;
			this.served = served?.config ? served : null;
			this.onStatus(status);
			this.setLaws(laws);
		} catch (err) {
			this.syncError = toRefusal('Read the control service', err).message;
			return;
		}
		if (!this.drafts) return;
		fitMtwrChannels(this.setup, this.acq.rows);
		this.scheduleCheck(0);
	}

	private onStatus(s: MimoTwrState) {
		const was = this.status;
		if (regresses(was, s)) return;
		this.status = s;
		if (this.live && this.live.run_id === s.run_id) this.live = null;
		if (s.run_id !== this.playsRun) void this.loadPlays(s.run_id);
		else if (s.last_play && !this.plays.some((p) => p.index === s.last_play!.index)) this.plays = [...this.plays, s.last_play];
		if (was?.run_id !== s.run_id && s.run_id) void this.readServed();
		if (!isPredictionHold(s)) this.holdChoices = {};
		if (mtwrIsLive(s) && !mtwrIsLive(was) && this.step === 'setup' && s.state !== 'armed') this.step = 'run';
	}

	async loadPlays(runId: string | null): Promise<void> {
		// Another run's rows never stay: a play row is keyed by its index within its own run.
		if (runId !== this.playsRun) {
			this.plays = [];
			this.log = [];
		}
		this.playsRun = runId;
		if (!runId) return;
		try {
			const [res, log] = await Promise.all([this.control.request<MimoTwrPlaysResult>('mimo_twr.plays', { since: 0 }), this.control.request<MimoTwrLogResult>('mimo_twr.log', { since: 0 })]);
			if (this.playsRun !== runId) return;
			const have = new Map(this.plays.map((p) => [p.index, p]));
			for (const p of res.plays) have.set(p.index, p);
			this.plays = [...have.values()].sort((a, b) => a.index - b.index);
			this.log = log.entries;
		} catch {
			/* the rows come with each play's state */
		}
	}

	private async readServed(): Promise<void> {
		try {
			const res = await this.control.request<MimoTwrConfigResult>('mimo_twr.config');
			this.served = res?.config ? res : null;
		} catch {
			/* kept as it was */
		}
	}

	private setLaws(res: LawsListResult) {
		this.laws = res.laws.filter((l) => (l.world as string) === MIMO_TWR_WORLD) as unknown as MimoTwrLawEntry[];
		this.lawProblems = res.problems;
		this.fitLaw();
	}

	/**
	 * The draft's law stays while it accepts the setup's shape; otherwise the first offered law (the
	 * catalog lists its default first). A law the setup does not admit is not changed while the
	 * setup has no controls or drives yet.
	 */
	private fitLaw() {
		if (!this.laws || this.locked) return;
		const law = this.law ?? this.offeredLaws[0] ?? null;
		if (!law) return;
		const same = law.id === this.setup.law.id;
		const params = lawValues(law, same ? this.setup.law.params : undefined, this.setup.controls.length || 1);
		if (same && canonical(params) === canonical(this.setup.law.params)) return;
		this.setup.law = { id: law.id, params };
	}

	chooseLaw(id: string) {
		const law = this.offeredLaws.find((l) => l.id === id);
		if (!law || this.locked) return;
		this.setup.law = { id, params: lawValues(law, id === this.setup.law.id ? this.setup.law.params : undefined, this.setup.controls.length || 1) };
	}

	async refreshLaws(): Promise<void> {
		try {
			this.setLaws(await this.control.request<LawsListResult>('laws.list', { world: MIMO_TWR_WORLD }));
		} catch (err) {
			this.refusal = toRefusal('Read the control laws', err);
		}
	}

	async importLaw(path: string): Promise<boolean> {
		const res = await this.act<{ law: MimoTwrLawEntry }>('Import Law', 'laws.import', { path: path.trim() });
		if (!res) return false;
		await this.refreshLaws();
		const why = lawRefusal(res.law, this.setup.controls.length, this.setup.drives.length);
		if ((res.law.world as string) !== MIMO_TWR_WORLD) this.acq.note = { tone: 'warn', text: `${res.law.name} is not a MIMO TWR law; it was imported for its own test type.` };
		else if (why) this.acq.note = { tone: 'warn', text: why };
		else {
			this.chooseLaw(res.law.id);
			this.acq.note = { tone: 'pass', text: `Imported ${res.law.name} ${res.law.version}.` };
		}
		return true;
	}

	/** Import a reference set by its path: the service checks and keeps it; the draft takes it, its columns offered to the channels. A `seeds` own set comes with the seed's words. */
	async importReference(path: string, seeds = false): Promise<boolean> {
		if (this.locked) return false;
		const res = await this.act<MimoTwrReferenceImportResult>('Import Reference', MIMO_TWR_REFERENCE_IMPORT, { path: path.trim() });
		if (!res) return false;
		this.sets = { ...this.sets, [res.reference.sha256]: res.reference };
		write(this.localStore, SETS_KEY, JSON.stringify(this.sets));
		const { brought, sha256 } = this.setup.reference;
		if (brought && !seeds && res.reference.sha256 !== sha256) {
			const blank = defaultMtwrSetup().title;
			if (res.reference.sha256 === brought.sha256) takeBrought(this.setup, brought, blank);
			else if (sha256 === brought.sha256) endBrought(this.setup, brought, blank);
		}
		useReference(this.setup, res.reference, this.acq.rows);
		this.acq.note = { tone: 'pass', text: `Imported the reference set: ${res.reference.columns.length} ${res.reference.columns.length === 1 ? 'column' : 'columns'} at ${res.reference.rate_hz} Hz.` };
		return true;
	}

	adoptServed(): boolean {
		const c = this.served?.config;
		if (!c || this.locked) return false;
		const { brought } = this.setup.reference;
		this.setup = fromMtwrConfig(c);
		if (brought) this.setup.reference.brought = brought;
		fitMtwrChannels(this.setup, this.acq.rows);
		return true;
	}

	// =========================================================================================
	// The dry run

	scheduleCheck(delay = this.checkDelayMs) {
		if (this.checkTimer) clearTimeout(this.checkTimer);
		this.checkTimer = setTimeout(() => void this.checkSetup(), delay);
	}

	async checkSetup(): Promise<MimoTwrDryRunResult | null> {
		if (this.checkTimer) clearTimeout(this.checkTimer);
		this.checkTimer = null;
		if (!this.connected || errorCount(this.local) > 0) return null;
		const config = this.wire;
		const key = this.key;
		const seq = ++this.checkSeq;
		this.checking = true;
		try {
			const res = await this.control.request<MimoTwrDryRunResult>('mimo_twr.configure', { config, dry_run: true });
			if (seq === this.checkSeq) {
				this.check = res;
				this.checkedConfig = config;
				this.checkedKey = key;
			}
			return res;
		} catch (err) {
			const r = toRefusal('Check the setup', err);
			if (seq === this.checkSeq && (r.reason === 'bad_params' || r.reason === 'config_invalid')) {
				const d = (r.detail ?? {}) as { errors?: MimoTwrDryRunResult['errors']; warnings?: MimoTwrDryRunResult['warnings']; param?: string };
				const errors = d.errors ?? [{ reason: 'bad_params', field: typeof d.param === 'string' ? d.param : 'setup', message: r.message } as MimoTwrDryRunResult['errors'][number]];
				this.check = { errors, warnings: d.warnings ?? [], derived: null, views: [] };
				this.checkedConfig = config;
				this.checkedKey = key;
			}
			return null;
		} finally {
			if (seq === this.checkSeq) this.checking = false;
		}
	}

	// =========================================================================================
	// The run

	private setHeld(h: { runId: string | null; key: string } | null) {
		const held = h && { ...h, table: this.acq.tableRevision };
		this.held = held;
		write(this.localStore, HELD_KEY, held ? JSON.stringify(held) : null);
	}

	async apply(): Promise<boolean> {
		if (!this.actions.apply.enabled) return false;
		if (this.acq.standNow) {
			await this.acq.standNow('mimo_twr');
			if (!this.actions.apply.enabled) return false;
		}
		if (this.acq.tableDirty) {
			const ok = await this.acq.applyTable();
			if (!ok) return false;
		}
		const config = this.wire;
		const key = this.key;
		const res = await this.act<MimoTwrConfigureResult>('Apply Setup', 'mimo_twr.configure', { config });
		if (!res) {
			const r = this.refusal;
			if (r?.reason === 'config_invalid' && r.detail) {
				const d = r.detail as unknown as { errors?: MimoTwrDryRunResult['errors']; warnings?: MimoTwrDryRunResult['warnings'] };
				this.check = { errors: d.errors ?? [], warnings: d.warnings ?? [], derived: null, views: [] };
				this.checkedConfig = config;
				this.checkedKey = key;
			}
			return false;
		}
		this.status = res.state;
		this.setHeld({ runId: res.state.run_id, key });
		this.acq.applied?.('mimo_twr', config, key);
		this.served = { run_id: res.state.run_id ?? '', config, derived: res.derived, views: [] };
		void this.loadPlays(res.state.run_id);
		void this.readServed();
		return true;
	}

	private async verb(verb: string, method: string, params: Record<string, unknown> = {}, exclusive = true): Promise<boolean> {
		const res = await this.act<MimoTwrState>(verb, method, params, exclusive);
		if (res) this.onStatus(res);
		return res !== null;
	}

	/** The law the service holds for this run is a law file, not a built-in. */
	get heldLawIsFile(): boolean {
		const id = this.runConfig?.law.id;
		const law = id ? (this.laws ?? []).find((l) => l.id === id) : undefined;
		return !!law && !law.builtin;
	}

	/**
	 * Arm, or Start from the setup held: before anything is opened the service times a law file's
	 * iterate on the run's record, which takes some seconds; while the verb waits the screen says so.
	 */
	private async arming(verb: 'Arm' | 'Start', method: string): Promise<boolean> {
		const text = this.status?.state === 'configured' && this.heldLawIsFile ? `Timing the law file on this record before the run is armed. ${verb} waits for it; this takes some seconds.` : null;
		if (text) this.acq.note = { tone: 'info', text };
		try {
			return await this.verb(verb, method);
		} finally {
			if (text && this.acq.note?.text === text) this.acq.note = null;
		}
	}

	arm(): Promise<boolean> {
		return this.arming('Arm', 'mimo_twr.arm');
	}

	async start(): Promise<boolean> {
		const ok = await this.arming('Start', 'mimo_twr.start');
		if (ok) this.step = 'run';
		return ok;
	}

	proceed(): Promise<boolean> {
		return this.verb('Proceed', 'mimo_twr.proceed');
	}

	/** Choose for one held control. */
	choose(channel: string, choice: HoldChoice['choice'], gatePct?: number) {
		const was = this.holdChoices[channel];
		const held = this.heldControls.find((c) => c.channel === channel);
		this.holdChoices = { ...this.holdChoices, [channel]: { choice, gate_pct: gatePct ?? was?.gate_pct ?? (held ? widenedGateMin(held) : 0) } };
	}

	/** Send every held control's choice; the run goes on to review. */
	async resolveHold(): Promise<boolean> {
		const { answers, problem } = this.holdResult;
		if (problem || !this.own.resolve.enabled) return false;
		return this.verb('Resolve Hold', 'mimo_twr.resolve_hold', { answers });
	}

	/** Answer the unseen drive's hold with one of the choices it offers. */
	async answerUnseenHold(choice: MimoTwrUnseenHoldChoice): Promise<boolean> {
		const h = this.now?.unseen_hold;
		if (!h || !h.choices.includes(choice) || !this.own.unseen.enabled) return false;
		return this.verb(UNSEEN_CHOICE_WORDS[choice].label, 'mimo_twr.resolve_hold', { choice });
	}

	iterate(): Promise<boolean> {
		return this.verb('Iterate', 'mimo_twr.iterate');
	}

	playAgain(): Promise<boolean> {
		return this.verb('Play Again', 'mimo_twr.play');
	}

	stepRung(delta: 1 | -1): Promise<boolean> {
		return this.moveRung(delta > 0 ? 'Level Up' : 'Level Down', { delta_db: delta });
	}

	/** Go to a rung of the ladder by its place from 0: down to any lower rung, up to the next after a pass. */
	toRung(rung: number): Promise<boolean> {
		return this.moveRung('Go to Level', { rung });
	}

	private async moveRung(verb: string, params: MimoTwrLevelParams): Promise<boolean> {
		const res = await this.act<MimoTwrLevelResult>(verb, 'mimo_twr.level', params);
		if (res) {
			const s = await this.control.request<MimoTwrState>('mimo_twr.state').catch(() => null);
			if (s) this.onStatus(s);
		}
		return res !== null;
	}

	stop(): Promise<boolean> {
		return this.verb('Stop', 'mimo_twr.stop', {}, false);
	}

	abort(): Promise<boolean> {
		return this.verb('Abort', 'mimo_twr.abort', {}, false);
	}

	async reset(): Promise<boolean> {
		// The new run holds the same configuration: the draft is still the service's only if it was before.
		const held = this.setupStatus === 'applied' ? this.held : null;
		const res = await this.act<MimoTwrState>('New Run', 'mimo_twr.reset');
		if (!res) return false;
		this.onStatus(res);
		if (held) this.setHeld({ runId: res.run_id, key: held.key });
		return true;
	}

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
