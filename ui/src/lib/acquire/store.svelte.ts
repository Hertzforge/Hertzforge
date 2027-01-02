/**
 * Acquire & Control: the Random run's working state, against the control service's hardware and
 * Random methods (PROTOCOL.md, "Hardware and Random Control").
 *
 * The service holds the truth: the controller seat, the station, the channel table (by
 * revision) and the run. This store mirrors it from the methods and the events, keeps the
 * operator's edits (station choice, channel table, setup) as drafts beside it, checks the drafts
 * with the service's dry runs, and sends them only when the operator says so. A refusal is kept
 * by its reason, for the screen to show in words.
 *
 * Nothing here draws or computes a measurement. Every number on screen comes from the service.
 */

import { regresses } from './runOrder';
import { untrack } from 'svelte';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import { AgentSeatFeed } from '$lib/agent/feed.svelte';
import type {
	AboveSpec,
	AgentSeatState,
	ChannelRole,
	ChannelRow,
	ChannelsSetResult,
	ChannelTable,
	Derived,
	LadderMode,
	LogEntry,
	NiDevice,
	RandomConfig,
	RandomConfigResult,
	RandomConfigureResult,
	RandomDryRunResult,
	RandomLevelResult,
	RandomLiveHead,
	RandomLogEvent,
	RandomLogResult,
	RandomState,
	ReportItem,
	SessionChanged,
	SessionClaimResult,
	SessionReleaseResult,
	SessionState,
	SpectrumView,
	SimModels,
	SimulatorChoice,
	StationList,
	PlantFile, SimPlantHeld, StationSelected,
	ValidationReport,
	StationClass
} from '$lib/protocol/types';
import { CONTROL_TOPICS as T, dt9837StationOf, lanxiStationOf, niStationOf } from '$lib/protocol/types';
import type { Dt9837Device, LanxiDevice, PtpChoice, StationArming, StationKind } from '$lib/protocol/types';
import { setArming, setRates, startsOnStation } from './stationNow.svelte';
import { isLive, runActions, primaryAction, type ActionId, type ActionState, type RunContext, type SetupStatus } from './actions';
import { askAgainUnanswered } from './recheck.svelte';
import { keepDefaultLevels } from './defaultLevels.svelte';
import { byField, configKey, heldStatus, sameKey, tableMoved, defaultSetup, errorCount, fromConfig, localErrors, mergeErrors, toConfig, type FieldErrors, type SetupDraft } from './setup';
import { bindUnbound, bulkEdit, fitToHardware, hardwareKey, hardwareOf, materialize, moveOnto, nextIndex, newRow, rowFindings, sameRows, sizeTable, tableChanges, type Hardware, type RowEdit, withoutLimits } from './table';
import type { ChannelEnvironment, TableData, TableFileClient } from '$lib/tables/tableFiles';
import { toRefusal, type Refusal } from './words';
import { StoredModel, type ModelHost } from './model/storedModel.svelte';
import type { RandomModelStatus } from '$lib/protocol/mimo';
import type { ChannelsApplyResult, ProjectChannelTable, ProjectSummary, RestoredTable, TableSource } from '$lib/protocol/types';
import { fileSource, whatChanges } from './tableHome';
import { headed, type SetupModule, type SetupOrigin } from './setupFiles/setupFile';
import { keptOrigins } from './setupFiles/setupOrigin.svelte';

const LEASE_KEY = 'hertzforge.acquire.lease';
const SEED_CONTROLS_KEY = 'hertzforge.acquire.seedControls.v1';
const SEED_TABLE_KEY = 'hertzforge.acquire.seedTable.v1';
const SETUP_KEY = 'hertzforge.acquire.setup.v1';
/** The key of the service setup the editor's draft started from (applied here, or read back). */
const BASE_KEY = 'hertzforge.acquire.setup.base.v1';
/** The run and the channel table revision the held setup was taken against: `random.config` does not say it. */
const HELD_TABLE_KEY = 'hertzforge.acquire.setup.held-table.v1';
/** Most log entries kept on screen; the service keeps the full log with the run. */
const LOG_LIMIT = 500;

export type AcquireTab = 'station' | 'test' | 'schedule' | 'control' | 'limits' | 'record' | 'live';

/** The station as Configure drafts it: the kind, its devices, and the simulator's models. */
export interface StationDraft {
	kind: StationKind;
	devices: string[];
	/** Kept while NI is drafted, so going back to the simulator keeps the models chosen. */
	simulator: SimulatorChoice;
	/** How several LAN-XI modules keep time; the first of `devices` gives it to the others. */
	ptp: PtpChoice;
}

/** The service's own defaults. */
const PTP_DEFAULT: PtpChoice = { domain: 45, switch: 'ptp' };

const NO_MODELS: SimulatorChoice = { shock_plant: null, sine_structure: null };

function sameModels(a: SimulatorChoice, b: SimulatorChoice | undefined): boolean {
	const o = b ?? NO_MODELS;
	return a.shock_plant === o.shock_plant && a.sine_structure === o.sine_structure && (a.twr_structure ?? null) === (o.twr_structure ?? null);
}

/** The draft for a selected station; on NI the simulator's models already drafted are kept. */
function draftOf(sel: StationSelected, before: StationDraft): StationDraft {
	const simulator = sel.kind === 'sim' ? { ...NO_MODELS, ...(sel.simulator ?? {}) } : { ...before.simulator };
	const ptp = sel.ptp ? { domain: sel.ptp.domain, switch: sel.ptp.switch } : before.ptp;
	return { kind: sel.kind, devices: [...sel.devices], simulator, ptp };
}

/** The draft is the station selected. */
function isSelected(d: StationDraft, sel: StationSelected): boolean {
	if (d.kind !== sel.kind) return false;
	if (sel.kind === 'sim') return sameModels(d.simulator, sel.simulator);
	const same = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);
	if (!same([...d.devices].sort(), [...sel.devices].sort())) return false;
	// of several LAN-XI modules, the first is the master
	return !sel.ptp || (d.devices[0] === sel.devices[0] && d.ptp.domain === sel.ptp.domain && d.ptp.switch === sel.ptp.switch);
}

export interface Note {
	tone: 'info' | 'pass' | 'warn';
	text: string;
}

/** The service changed the table while this screen had edits of its own. */
export interface TableChange {
	revision: number;
	changes: string[];
	server: ChannelRow[];
}

/** What the service holds for the present run, read back with `random.config`. */
export interface HeldSetup {
	runId: string;
	config: RandomConfig;
	derived: Derived;
	/** `[reference]`: the profile and its bands on the requested grid, as the service drew them. */
	views: SpectrumView[];
	/** The configuration as the editor would hold it, and its key. */
	draft: SetupDraft;
	key: string;
	/** The revision of the channel table the service took it against, where this browser knows it. */
	table: number | null;
}

export interface AcquireOptions {
	/** Where the lease (per tab) and the setup draft (per browser) are kept; null keeps nothing. */
	session?: Storage | null;
	local?: Storage | null;
	/** How other screens see this one when it holds control. */
	name?: string;
	/** Debounce of the dry-run checks, ms. */
	checkDelayMs?: number;
	/** Keep and check setup drafts (false for a window that only watches the run). */
	drafts?: boolean;
	/** The analysis service, which reads and writes the channel table's files. */
	tables?: TableFileClient | null;
	/** Told the project's summary after a table is sent to the project. */
	onProject?: (summary: ProjectSummary) => void;
}

/** A table on its way between the project and the control service, shown before it is taken. */
export interface TableHomeReview {
	/** `use`: the project's table to the service; `send`: the service's table to the project. */
	direction: 'use' | 'send';
	/** The project table's name. */
	name: string;
	/** The rows that would be taken. */
	rows: ChannelRow[];
	/** The control loops that go with them. */
	environments: Record<string, ChannelEnvironment>;
	/** What would change, one line per channel. */
	changes: string[];
	/** The project's channel tables, when it holds several. */
	tables: string[];
	/** The analysis side's words about the table read. */
	warnings: string[];
	/** The control service's check of the rows (`use` only): its errors refuse the table. */
	report: ValidationReport | null;
	/** `send`: the project already holds a table by this name, and sending replaces it. */
	replaces: boolean;
}

let latestAcquire: AcquireState | null = null;

/** The window's channel table state, for the notes beside every test's Arm. */
export function acquireTable(): AcquireState | null {
	return latestAcquire;
}

function storageOf(kind: 'sessionStorage' | 'localStorage'): Storage | null {
	try {
		return typeof globalThis[kind] === 'undefined' ? null : globalThis[kind];
	} catch {
		return null;
	}
}

export function clientName(): string {
	const p = typeof navigator === 'undefined' ? '' : navigator.platform || navigator.userAgent || '';
	const os = /Mac/i.test(p) ? 'macOS' : /Win/i.test(p) ? 'Windows' : /Linux/i.test(p) ? 'Linux' : 'this computer';
	return `Hertzforge on ${os}`;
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

/** JSON that keeps NaN (a field the operator has emptied) through a reload. */
const nanOut = (_k: string, v: unknown) => (typeof v === 'number' && Number.isNaN(v) ? '__NaN__' : v);
const nanIn = (_k: string, v: unknown) => (v === '__NaN__' ? NaN : v);

function loadSetup(storage: Storage | null): SetupDraft {
	const raw = read(storage, SETUP_KEY);
	const base = defaultSetup();
	if (!raw) return base;
	try {
		const saved = JSON.parse(raw, nanIn) as Partial<SetupDraft>;
		const merged = { ...base, ...saved } as SetupDraft;
		merged.control = { ...base.control, ...(saved.control ?? {}) };
		merged.control.pretest = { ...base.control.pretest, ...(saved.control?.pretest ?? {}) };
		merged.feasibility = { ...base.feasibility, ...(saved.feasibility ?? {}) };
		merged.record = { ...base.record, ...(saved.record ?? {}) };
		if (!Array.isArray(merged.breakpoints) || !Array.isArray(merged.schedule?.levels)) return base;
		return merged;
	} catch {
		return base;
	}
}

export class AcquireState {
	readonly control: ServiceClient;
	readonly name: string;
	private readonly sessionStore: Storage | null;
	private readonly localStore: Storage | null;
	private readonly checkDelayMs: number;
	private readonly drafts: boolean;

	// ---- session ----------------------------------------------------------------------------
	session = $state.raw<SessionState | null>(null);
	/** The station's agent seat as the screens show it; every agent control is shown through `$lib/agent/seat`'s gate. */
	get agentSeat(): AgentSeatState {
		return this.agent.shownSeat;
	}
	/** Who holds the agent seat, the agent's requests and Gate 2, and the seat's events. */
	readonly agent: AgentSeatFeed;
	/** When the unattended run will be stopped (ms since the epoch), or null. */
	orphanDeadline = $state<number | null>(null);
	lease = $state<string | null>(null);

	// ---- station ----------------------------------------------------------------------------
	stations = $state.raw<StationList | null>(null);
	/** The station the operator is choosing in Configure, before it is sent: its kind, NI devices and the simulator's models. */
	stationDraft = $state<StationDraft>({ kind: 'sim', devices: [], simulator: { ...NO_MODELS }, ptp: PTP_DEFAULT });
	scanning = $state(false);
	/** A physical LAN-XI module waiting for the operator to confirm it is an experimental station, by id. */
	experimentalAsk = $state<string | null>(null);
	/** The devices the operator has confirmed as experimental in this window: asked once each. */
	private experimentalConfirmed = new Set<string>();
	/** The run goes above the test spec and waits for the operator to confirm it, as the service put it. */
	aboveSpecAsk = $state.raw<AboveSpec | null>(null);

	// ---- channel table ----------------------------------------------------------------------
	server = $state.raw<ChannelTable | null>(null);
	/** The operator's working copy; `base` is the revision it started from. */
	rows = $state<ChannelRow[]>([]);
	base = $state(0);
	baseRows = $state.raw<ChannelRow[]>([]);
	tableCheck = $state.raw<ValidationReport | null>(null);
	tableChange = $state.raw<TableChange | null>(null);
	/** Where the channel table's files are read and written; null when no analysis service is there. */
	readonly tableFiles: TableFileClient | null;
	/**
	 * The control loops (environments) of the file last opened, written back with the table. The
	 * analysis columns travel in the rows themselves and are held by the control service.
	 */
	tableEnvironments = $state.raw<Record<string, ChannelEnvironment>>({});
	/** The file the table was last opened from or saved to. */
	tableFile = $state<string | null>(null);
	/**
	 * Where the draft came from when it was read from a file or the project: it is sent with that
	 * source, and the service holds it restored until the operator applies it. Null for a table
	 * typed here.
	 */
	draftSource = $state.raw<TableSource | null>(null);
	/**
	 * A seed's channel table is applied and its seed not yet taken: the several-shaker drafts are
	 * not fitted to the table until it is, so that Cancel leaves each as it was.
	 */
	draftsHeld = $state(false);
	/** Why a run waits on a seed that is read, or read and not answered, in words; the setup on the screen is not the one asked for. */
	seedAwaited = $state<string | null>(null);
	/** The channels a seed made controls without abort limits, until limits are typed for them. */
	seedControls = $state.raw<number[]>([]);
	/** Where each test's draft came from, by test: its notes are marked from it as they are sent. */
	/** Asks how what a test's draft was seeded from stands now, before its setup is sent; set by the shell. */
	standNow: ((module: SetupModule) => Promise<void>) | null = null;
	/** Told once the control service has taken a test's setup, as it was sent, and the draft's key then; set by the shell, and never waited for. */
	applied: ((module: SetupModule, config: object, key: string) => void) | null = null;
	origins = $state.raw<Partial<Record<SetupModule, SetupOrigin>>>({});
	/** The table a seed last sent, until the operator applies a table: it waits for the review whatever it equals. */
	private seedTable = $state.raw<ChannelRow[] | null>(null);
	/** A table between the project and the service, shown before it is taken. */
	homeReview = $state.raw<TableHomeReview | null>(null);
	/** Why the last move between the project and the service did not happen, in the service's words. */
	homeProblem = $state<string | null>(null);
	private readonly onProject: ((summary: ProjectSummary) => void) | null;
	/** The hardware the draft was last fitted to (`hardwareKey`); null until the service first says. */
	private fittedFor: string | null = null;
	/** The control loops as they were when this screen last applied the table. */
	private appliedEnvironments: Record<string, ChannelEnvironment> = {};

	// ---- setup ------------------------------------------------------------------------------
	setup = $state<SetupDraft>(defaultSetup());
	setupCheck = $state.raw<RandomDryRunResult | null>(null);
	checking = $state(false);
	/** The setup the service holds for the present run, whichever screen applied it. */
	held = $state.raw<HeldSetup | null>(null);
	/**
	 * The key of the service setup the draft started from. While the draft still equals it, the
	 * operator has changed nothing here, and a setup the service takes from another screen is
	 * loaded into the editor; once they differ, the operator's changes are kept.
	 */
	baseKey = $state('');

	// ---- run --------------------------------------------------------------------------------
	run = $state.raw<RandomState | null>(null);
	/** The run's numbers from the last live frame (`random.live`, or this screen's `random.data`). */
	live = $state.raw<RandomLiveHead | null>(null);
	log = $state.raw<LogEntry[]>([]);

	/** A run started from a stored model: what is entered, what the service said, and its verbs. */
	readonly model: StoredModel;

	// ---- view -------------------------------------------------------------------------------
	/** The workspace's open section; kept here so it survives moving between workspaces. */
	tab = $state<AcquireTab>('station');

	// ---- feedback ---------------------------------------------------------------------------
	busy = $state<string | null>(null);
	refusal = $state.raw<Refusal | null>(null);
	#note = $state.raw<Note | null>(null);
	private noteTimer: ReturnType<typeof setTimeout> | null = null;

	/** A short note about what just happened. Good news fades after a few seconds; a warning stays. */
	get note(): Note | null {
		return this.#note;
	}

	set note(n: Note | null) {
		this.#note = n;
		if (this.noteTimer) clearTimeout(this.noteTimer);
		this.noteTimer = n && n.tone !== 'warn' ? setTimeout(() => (this.#note = null), 6000) : null;
	}
	/** The service does not offer these methods, or the first read failed. */
	syncError = $state<string | null>(null);

	private tableSeq = 0;
	private setupSeq = 0;
	private tableTimer: ReturnType<typeof setTimeout> | null = null;
	private setupTimer: ReturnType<typeof setTimeout> | null = null;
	private logNext = 0;
	/** The run the log on screen belongs to. */
	private logRun: string | null = null;
	/** The run whose setup is being read back, so one read is in flight per run. */
	private heldReading: string | null = null;
	/** The key of the setup the last dry run checked. */
	checkedKey = $state<string | null>(null);

	constructor(control: ServiceClient, options: AcquireOptions = {}) {
		this.control = control;
		this.name = options.name ?? clientName();
		this.sessionStore = options.session === undefined ? storageOf('sessionStorage') : options.session;
		this.localStore = options.local === undefined ? storageOf('localStorage') : options.local;
		this.checkDelayMs = options.checkDelayMs ?? 250;
		this.drafts = options.drafts ?? true;
		this.tableFiles = options.tables ?? null;
		this.onProject = options.onProject ?? null;
		latestAcquire = this;
		this.lease = read(this.sessionStore, LEASE_KEY);
		this.setup = loadSetup(this.localStore);
		startsOnStation({
			get: () => this.setup,
			set: (d) => {
				const was = this.setupKey;
				this.setup = d;
				if (this.baseKey === was) this.setBase(this.setupKey);
			},
			fresh: defaultSetup,
			locked: () => this.locked
		});
		this.origins = keptOrigins(this.localStore);
		try {
			const kept: unknown = JSON.parse(read(this.localStore, SEED_CONTROLS_KEY) ?? '[]');
			if (Array.isArray(kept)) this.seedControls = kept.filter((c): c is number => typeof c === 'number');
			const sent: unknown = JSON.parse(read(this.localStore, SEED_TABLE_KEY) ?? 'null');
			if (Array.isArray(sent)) this.seedTable = sent as ChannelRow[];
		} catch {
			/* a cache that does not read is no cache */
		}
		this.baseKey = read(this.localStore, BASE_KEY) ?? configKey(toConfig(defaultSetup()));

		this.agent = new AgentSeatFeed(control, {
			name: this.name,
			adoptClaim: (res) => {
				this.setLease(res.lease);
				this.holdSeat(res);
				this.note = { tone: 'pass', text: 'Seat taken back. A live run goes on under this screen.' };
			},
			// The seat is the agent's now. The lease is kept: the seat comes back to this screen
			// under it, and a reconnect reads the session before it would present it.
			adoptSession: (s) => this.setSession(s)
		});
		this.model = new StoredModel(this.modelHost());
		control.on(T.session, (d) => this.onSession(d as unknown as SessionChanged));
		control.on(T.station, (d) => this.onStations(d as unknown as StationList));
		control.on(T.arming, (d) => setArming(d as unknown as StationArming));
		control.on(T.channels, (d) => this.onTable(d as unknown as ChannelTable));
		control.on(T.state, (d) => this.onState(d as unknown as RandomState));
		control.on(T.live, (d) => this.onLive(d as unknown as RandomLiveHead));
		control.on(T.data, (d) => this.onLive(d as unknown as RandomLiveHead));
		control.on(T.log, (d) => this.onLog(d as unknown as RandomLogEvent));
	}


	/** What a stored model needs of this store (`model/storedModel.svelte.ts`). */
	private modelHost(): ModelHost {
		// eslint-disable-next-line @typescript-eslint/no-this-alias
		const self = this;
		return {
			prefix: 'random',
			draftKey: 'hertzforge.acquire.random.model.v1',
			storage: self.localStore,
			drafts: self.drafts,
			acq: self,
			startAtLevel: true,
			afterInCompare: true,
			takesRecent: true,
			storeWhy: null,
			modeNote: null,
			places: { source: 'on the Control tab', article: 'on the Run Record tab' },
			get status() {
				return self.run;
			},
			get connected() {
				return self.connected;
			},
			get isController() {
				return self.isController;
			},
			get locked() {
				return self.locked;
			},
			get busy() {
				return self.busy;
			},
			get refusal() {
				return self.refusal;
			},
			get setupDiffers() {
				return self.setupStatus !== 'applied' || self.tableDirty;
			},
			get applyWhy() {
				const n = self.setupErrorCount;
				return self.pending ?? (n > 0 ? `Fix the ${n === 1 ? 'error' : `${n} errors`} in the setup first.` : null);
			},
			get article() {
				return self.setup.record.article;
			},
			get drives() {
				return self.rows.filter((r) => r.enabled && r.role === 'drive').slice(0, 1).map((r) => ({ index: r.index, description: r.description }));
			},
			get manual() {
				return self.setup.schedule.mode === 'manual';
			},
			get review() {
				return self.setup.control.review_after_sysid;
			},
			oneControl: false,
			stop: () => self.stop(),
			act: (verb, method, params) => self.act(verb, method, params),
			applyForModel: () => self.applyForModel(),
			take: (s) => self.onState(s as RandomState),
			setModel: (model) => {
				if (self.run) self.run = { ...self.run, model: model as RandomModelStatus };
			}
		};
	}

	// =========================================================================================
	// Derived state

	get connected(): boolean {
		return this.control.isOpen;
	}

	get role(): 'controller' | 'observer' {
		return this.session?.role ?? 'observer';
	}

	get isController(): boolean {
		return this.role === 'controller';
	}

	/** Whether this screen may answer for the bench: in control, or a person beside a run an agent walks. */
	get answersBench(): boolean {
		return this.isController || (this.connected && this.agent.holder?.kind === 'agent');
	}

	get selected(): StationSelected | null {
		return this.stations?.selected ?? null;
	}

	/** The revision of the channel table the service holds, or null before it is read. */
	get tableRevision(): number | null {
		return this.server?.revision ?? null;
	}

	/** What the service judges a setup against besides the setup: the table it holds and the station. */
	get judgedAgainst(): string {
		return `${this.server?.revision ?? ''}#${JSON.stringify(this.selected)}`;
	}

	get niDevices(): NiDevice[] {
		return niStationOf(this.stations)?.devices ?? [];
	}

	get dt9837Devices(): Dt9837Device[] {
		return dt9837StationOf(this.stations)?.devices ?? [];
	}

	/** The LAN-XI modules that answered at their addresses. */
	get lanxiDevices(): LanxiDevice[] {
		return lanxiStationOf(this.stations)?.devices ?? [];
	}

	/** The scanned devices of a hardware kind; none for the simulator. */
	devicesOf(kind: StationKind): NiDevice[] {
		return { sim: [], ni: this.niDevices, dt9837: this.dt9837Devices, lanxi: this.lanxiDevices }[kind];
	}

	/** The rates the selected station says it runs at and no others, Hz; null on one that takes a request. */
	get stationRates(): number[] | null {
		const sel = this.selected;
		if (sel?.kind !== 'lanxi') return null;
		const [first, ...others] = this.lanxiDevices.filter((d) => sel.devices.includes(d.id)).map((d) => d.sample_rates_hz);
		return first?.filter((r) => others.every((o) => o.includes(r))) ?? null;
	}

	/** The draft has all a station needs: a device, and a PTP domain (0 to 127) for several LAN-XI modules. */
	get draftComplete(): boolean {
		const { kind, devices, ptp } = this.stationDraft;
		if (kind === 'sim') return true;
		if (kind === 'lanxi' && devices.length > 1 && !(Number.isInteger(ptp.domain) && ptp.domain >= 0 && ptp.domain <= 127)) return false;
		return devices.length > 0;
	}

	get stationDirty(): boolean {
		const sel = this.selected;
		return !!sel && !isSelected(this.stationDraft, sel);
	}

	readonly tableDirty = $derived(!sameRows($state.snapshot(this.rows) as ChannelRow[], this.baseRows));

	/** The selected station's channels, which the table is sized from. */
	get hardware(): Hardware | null {
		return hardwareOf(this.stations);
	}

	/** The table as shown: its rows against the hardware, and an off row for every channel no row is on. */
	readonly sized = $derived(sizeTable($state.snapshot(this.rows) as ChannelRow[], hardwareOf(this.stations)));

	/** The report for what the operator sees: the dry run of the draft, else the service's. */
	get tableReport(): ValidationReport | null {
		return this.tableCheck ?? this.server?.report ?? null;
	}

	readonly findings = $derived(rowFindings(this.tableCheck ?? this.server?.report ?? null));

	readonly config = $derived(headed(toConfig(this.setup), this.origins.random));
	readonly setupKey = $derived(configKey(this.config));
	/** The same, by the name every other test's store gives it. */
	get key(): string {
		return this.setupKey;
	}
	readonly local = $derived(localErrors(this.setup));

	/** Setup findings by field: the editor's own and the service's dry run. */
	get fieldErrors(): FieldErrors {
		return mergeErrors(this.local, byField(this.setupCheck?.errors ?? []));
	}

	get fieldWarnings(): FieldErrors {
		return byField(this.setupCheck?.warnings ?? []);
	}

	/** Errors that block applying: the editor's, the setup dry run's, and the service's table. */
	get setupErrorCount(): number {
		return errorCount(this.local) + (this.setupCheck?.errors.length ?? 0);
	}

	/** The channels a run's streams would hold: every enabled input and drive of the table being edited. */
	get recordChannels(): number {
		return this.rows.filter((r) => r.enabled).length;
	}

	/** The sample rate the run asks for, for the size its streams take. */
	get specScaleDb(): number {
		return this.setup.scale.how === 'none' ? 0 : (this.derived?.scale?.db ?? 0);
	}

	get recordRateHz(): number {
		return this.setup.acquisition.fs_hz;
	}

	/** The service's table came from the kept file, a project or a file and is not applied. */
	/** The restored table's rows are open for review, and how many places on the page show them. */
	reviewing = $state(false);
	reviewShown = $state(0);
	/** Counts the asks to review from elsewhere on the page: the review then comes into view. */
	reviewAsks = $state(0);

	openReview() {
		this.reviewing = true;
		this.reviewAsks++;
	}

	get restored(): RestoredTable | null {
		return this.server?.restored ?? null;
	}

	/** Why the service did not use, or could not write, the table it keeps across restarts. */
	get keptProblem(): string | null {
		return this.server?.kept_problem ?? null;
	}

	get tableErrorCount(): number {
		return this.tableReport?.errors.length ?? 0;
	}

	/**
	 * The derived numbers, from the service: while the editor holds the service's setup, the ones
	 * the service holds with it; otherwise its dry run of the draft.
	 */
	get derived(): Derived | null {
		if (this.setupStatus === 'applied' && this.held) return this.held.derived;
		return this.setupCheck?.derived ?? null;
	}

	/**
	 * The profile and its bands on the analysis lines, as the service draws them (never computed
	 * here): the service's own while the editor holds its setup, otherwise the dry run's of the
	 * draft. Null while the draft has errors.
	 */
	get reference(): SpectrumView | null {
		if (this.setupStatus === 'applied' && this.held?.views[0]) return this.held.views[0];
		return this.setupCheck?.views?.[0] ?? null;
	}

	get setupStatus(): SetupStatus {
		const run = this.run;
		if (!run || run.state === 'unconfigured') return 'none';
		return heldStatus(this.held, run.run_id, this.setupKey, this.tableRevision);
	}

	/** The channel table changed since the service took the setup it holds. */
	get tableMoved(): boolean {
		return tableMoved(this.held, this.tableRevision);
	}

	get isLive(): boolean {
		return isLive(this.run);
	}

	/** Setup, station and table are locked while a run is live. */
	get locked(): boolean {
		return this.isLive;
	}

	/** Why Apply, Arm and Start wait on this screen, or null. */
	get pending(): string | null {
		if (this.tableDirty) return 'Apply the channel table edits, or discard them, first.';
		return null;
	}

	get context(): RunContext {
		return {
			connected: this.connected,
			role: this.role,
			run: this.run,
			setup: this.setupStatus,
			setupErrors: this.setupErrorCount,
			busy: this.busy,
			pending: this.pending,
			model: this.model.gate
		};
	}

	get actions(): Record<ActionId, ActionState> {
		return runActions(this.context);
	}

	get primary(): ActionId | null {
		return primaryAction(this.context);
	}

	/** The live frame's numbers for the present run, or null. */
	get frame(): RandomLiveHead | null {
		const live = this.live;
		return live && this.run && live.run_id === this.run.run_id ? live : null;
	}

	/** Seconds since start: the live frame's while one streams, else the state's. */
	get elapsed(): number | null {
		return this.frame?.elapsed_s ?? this.run?.elapsed_s ?? null;
	}

	/** Where the data on screen comes from: the run's, else the selected station's. */
	get source(): { source: 'SIM' | 'HARDWARE'; cls: StationClass } | null {
		const f = this.frame;
		if (f) return { source: f.source, cls: f.class };
		const run = this.run;
		if (run?.source && run.station) return { source: run.source, cls: run.station.class };
		const sel = this.selected;
		return sel ? { source: sel.source, cls: sel.class } : null;
	}

	// =========================================================================================
	// Wiring

	/** Re-check drafts as they change and keep the setup across reloads. Returns the stopper. */
	watch(): () => void {
		return $effect.root(() => {
			$effect(() => {
				void JSON.stringify($state.snapshot(this.rows));
				untrack(() => this.scheduleTableCheck());
			});
			this.model.watch();
			$effect(() => {
				void this.setupKey;
				const snapshot = $state.snapshot(this.setup);
				untrack(() => {
					this.scheduleSetupCheck();
					write(this.localStore, SETUP_KEY, JSON.stringify(snapshot, nanOut));
				});
			});
			askAgainUnanswered(
				this,
				() => this.checkedKey === this.setupKey,
				() => this.scheduleSetupCheck()
			);
		});
	}

	/** Read everything the service holds; resume control if this screen held it before a drop. */
	async sync(): Promise<void> {
		const c = this.control;
		try {
			const [session, stations, table, run, held, log] = await Promise.all([
				c.request<SessionState>('session.state'),
				c.request<StationList>('station.list'),
				c.request<ChannelTable>('channels.get'),
				c.request<RandomState>('random.state'),
				c.request<RandomConfigResult>('random.config'),
				c.request<RandomLogResult>('random.log', { since: 0 })
			]);
			this.syncError = null;
			this.setSession(session);
			// After a reconnect, the operator's unsent station choice and table edits are kept;
			// a table that moved meanwhile is shown as a change, never merged.
			setArming(null);
			this.onStations(stations);
			if (!this.server || !this.tableDirty) this.adoptTable(table);
			else this.onTable(table);
			this.onHeld(held, run);
			this.onState(run);
			this.log = log.entries.slice(-LOG_LIMIT);
			this.logNext = log.next;
			this.logRun = run.run_id;
		} catch (err) {
			this.syncError = toRefusal('Read the control service', err).message;
			return;
		}
		// An agent holds the seat: presenting the lease now would be a person's claim, which takes
		// the seat back. The lease waits for the seat to come back.
		if (this.lease && this.role !== 'controller') {
			if (this.session?.holder_kind === 'agent') this.handedAway = true;
			else if (!this.hadControl && (await this.seriesUnderWay())) this.asksBack = true;
			else await this.resume();
		}
		if (!this.drafts) return;
		this.scheduleTableCheck(0);
		this.scheduleSetupCheck(0);
	}

	// =========================================================================================
	// Session

	private setSession(s: SessionState) {
		this.handedAway = this.handedAwayAfter(this.role, s.role, s.holder_kind);
		this.session = s;
		this.agent.onSession(s);
		this.orphanDeadline = s.orphan_s === null ? null : Date.now() + s.orphan_s * 1000;
	}

	/** Each screen gets its own copy of the event, with its own role in it. */
	private onSession(d: SessionChanged) {
		const was = this.role;
		if (this.session) this.session = { ...this.session, role: d.role, controller: d.controller, orphan_s: d.orphan_s };
		this.agent.onSession(d);
		this.orphanDeadline = d.orphan_s === null ? null : Date.now() + d.orphan_s * 1000;
		// A screen that let go on purpose dropped its lease first; any other loss is news. A
		// hand-off to an agent is on purpose too (its answer can come after this event): the
		// lease is kept, and the seat comes back under it. A person taking the seat back from the
		// agent instead is a loss.
		const handed = this.handedAway;
		this.handedAway = this.handedAwayAfter(was, d.role, d.holder_kind);
		if (d.role === 'controller' && handed) {
			this.note = { tone: 'pass', text: 'The seat is back with this screen.' };
		} else if ((was === 'controller' || handed) && d.role !== 'controller' && this.lease !== null && d.holder_kind !== 'agent') {
			this.setLease(null);
			this.note = { tone: 'warn', text: d.controller ? `${d.controller.name} holds control now. The seat will not come back to this screen.` : 'This screen no longer holds control.' };
		}
	}

	/** Whether this screen handed the seat to an agent and keeps its lease for the seat's return. */
	private handedAway = false;

	/** An agent works at this station by this screen's hand-off. */
	get handedToAgent(): boolean {
		return this.handedAway;
	}

	private handedAwayAfter(was: string, role: string, holder: SessionState['holder_kind']): boolean {
		if (role === 'controller' || this.lease === null || holder !== 'agent') return false;
		return was === 'controller' || this.handedAway;
	}

	/** This page itself has held control: a page that was reloaded, or a copy of one, has not. */
	private hadControl = false;

	/**
	 * This page has the lease of one that held control, and a series is under way: taking the seat
	 * takes the series with it, so a person says so first.
	 */
	asksBack = $state(false);

	private async seriesUnderWay(): Promise<boolean> {
		try {
			const s = await this.control.request<{ state: string }>('series.status');
			return ['running', 'waiting_for_signature', 'stopped'].includes(s.state);
		} catch {
			return false;
		}
	}

	private setLease(lease: string | null) {
		if (lease === null) this.asksBack = false;
		this.lease = lease;
		write(this.sessionStore, LEASE_KEY, lease);
	}

	async claim(): Promise<boolean> {
		const res = await this.act<SessionClaimResult>('Take Control', 'session.claim', { name: this.name, ...(this.lease ? { lease: this.lease } : {}) });
		if (!res) return false;
		this.setLease(res.lease);
		this.holdSeat(res);
		this.note = res.resumed ? { tone: 'pass', text: 'Control resumed.' } : null;
		return true;
	}

	/** This screen holds the seat; who holds it and the orphan clock come with `session.changed`. */
	private holdSeat(res: SessionClaimResult) {
		this.hadControl = true;
		this.asksBack = false;
		this.session = { ...(this.session ?? { controller: null, orphan_s: null }), heartbeat_s: res.heartbeat_s, timeout_s: res.timeout_s, role: 'controller' };
	}

	/** A note that clears itself after `ms` unless something else has replaced it. */
	fleetingNote(n: NonNullable<typeof this.note>, ms = 8000) {
		this.note = n;
		// The state holds a proxy of `n`, never `n` itself: compare what it says.
		setTimeout(() => {
			if (this.note && this.note.tone === n.tone && this.note.text === n.text) this.note = null;
		}, ms);
	}

	/** After a drop: present the lease. The seat comes back if it was kept for this screen. */
	private async resume(): Promise<void> {
		try {
			const res = await this.control.request<SessionClaimResult>('session.claim', { name: this.name, lease: this.lease });
			this.setLease(res.lease);
			this.holdSeat(res);
			// Both end well: control is held. Said for a few seconds, then gone, not left on top of
			// the screen until dismissed (HMI review, 2026-12-12).
			this.fleetingNote(
				res.resumed
					? { tone: 'pass', text: 'The connection dropped and came back. This screen still holds control.' }
					: { tone: 'info', text: 'This screen was away for longer than the service keeps a seat, by a reload or a lost connection. It has taken control again.' }
			);
		} catch (err) {
			this.setLease(null);
			const r = toRefusal('Resume Control', err);
			this.note = { tone: 'warn', text: `The connection dropped and control was not resumed. ${r.message}` };
		}
	}

	async release(): Promise<void> {
		// Drop the lease first: the seat's change event can arrive before this answer, and a
		// screen without a lease let go of control on purpose.
		const lease = this.lease;
		this.setLease(null);
		const res = await this.act<SessionReleaseResult>('Release Control', 'session.release');
		if (!res) {
			this.setLease(lease);
			return;
		}
		if (this.session) this.session = { ...this.session, role: res.role, orphan_s: res.orphan_s };
		this.note = null;
	}

	/** After a refusal for want of control: the screen's view of the seat was out of date. */
	private async refreshSession() {
		try {
			this.setSession(await this.control.request<SessionState>('session.state'));
		} catch {
			/* the next event or sync brings it */
		}
	}

	// =========================================================================================
	// Stations

	private onStations(list: StationList, force = false) {
		const before = this.stations?.selected;
		this.stations = list;
		setRates(list.selected.sample_rates_hz);
		const followed =
			force ||
			!before ||
			isSelected(this.stationDraft, before);
		if (followed) this.stationDraft = draftOf(list.selected, this.stationDraft);
		this.refit();
		this.scheduleSetupCheck();
	}

	/**
	 * When the station changes, or a rescan finds other channels, fit the draft to the new hardware
	 * (`fitToHardware`): unbound rows take the free channels, and untouched rows it has no place for
	 * go. The table the service first reports is shown as it is.
	 */
	private refit() {
		const hw = this.hardware;
		const key = hardwareKey(hw);
		if (key === null || key === this.fittedFor) return;
		const first = this.fittedFor === null;
		this.fittedFor = key;
		if (first || !this.drafts || this.locked) return;
		const rows = $state.snapshot(this.rows) as ChannelRow[];
		const fitted = fitToHardware(rows, hw);
		if (!sameRows(rows, fitted)) this.rows = fitted;
	}

	chooseStation(kind: StationKind) {
		const sel = this.selected;
		const devices = (): string[] => {
			if (kind === 'sim') return [];
			if (sel?.kind === kind) return [...sel.devices];
			// the draft's devices are kept only within one kind: an NI id is not a DT9837A's
			if (this.stationDraft.kind === kind) return [...this.stationDraft.devices];
			// one DT9837A is a run's station, and one LAN-XI module can be; with one free, it is the choice
			const free = kind === 'dt9837' ? this.dt9837Devices : kind === 'lanxi' ? this.lanxiDevices.filter((d) => !d.in_use) : [];
			return free.length === 1 ? [free[0].id] : [];
		};
		this.stationDraft = { ...this.stationDraft, kind, devices: devices() };
	}

	/** Choose the one device of a draft whose station is one device. */
	chooseOnly(kind: 'dt9837' | 'lanxi', id: string) {
		this.stationDraft = { ...this.stationDraft, kind, devices: [id] };
	}

	/** Of several LAN-XI modules chosen, the one that gives the others the time: the first. */
	chooseMaster(id: string) {
		this.stationDraft.devices = [id, ...this.stationDraft.devices.filter((d) => d !== id)];
	}

	choosePtp(ptp: Partial<PtpChoice>) {
		this.stationDraft.ptp = { ...this.stationDraft.ptp, ...ptp };
	}

	/**
	 * Add a LAN-XI module by its address. The service checks the address, asks what is there and
	 * writes it in its own form, so the module added is the one the new list has and the old had not.
	 * It joins the modules chosen, unless one of them is an emulator and the other is not.
	 */
	async addModule(address: string): Promise<boolean> {
		const before = lanxiStationOf(this.stations)?.addresses ?? [];
		if (!(await this.setModules('Add Module', [...before, address]))) return false;
		const added = (lanxiStationOf(this.stations)?.addresses ?? []).find((a) => !before.includes(a));
		this.chooseStation('lanxi');
		const module = this.lanxiDevices.find((d) => d.id === added && !d.in_use);
		if (module) {
			const chosen = this.lanxiDevices.filter((d) => this.stationDraft.devices.includes(d.id));
			if (chosen.every((d) => d.simulated === module.simulated)) this.toggleDevice(module.id, true);
			else this.chooseOnly('lanxi', module.id);
		}
		return true;
	}

	/** Take a LAN-XI module's address off the list, and off the draft. */
	async removeModule(address: string): Promise<boolean> {
		const left = (lanxiStationOf(this.stations)?.addresses ?? []).filter((a) => a !== address);
		if (!(await this.setModules('Remove Module', left))) return false;
		if (this.stationDraft.kind === 'lanxi') {
			if (left.length === 0 && this.lanxiDevices.length === 0) this.revertStation();
			else this.toggleDevice(address, false);
		}
		return true;
	}

	private async setModules(verb: string, addresses: string[]): Promise<boolean> {
		const list = await this.act<StationList>(verb, 'station.addresses', { kind: 'lanxi', addresses });
		if (list) this.onStations(list);
		return !!list;
	}

	/** Choose a simulator model for the draft: a name from `station.list`, or null for the one of the table's size. */
	chooseModel(key: keyof SimModels, name: string | null) {
		this.stationDraft.simulator = { ...this.stationDraft.simulator, [key]: name };
	}

	toggleDevice(id: string, on?: boolean) {
		const has = this.stationDraft.devices.includes(id);
		const want = on ?? !has;
		if (want && !has) this.stationDraft.devices = [...this.stationDraft.devices, id];
		if (!want && has) this.stationDraft.devices = this.stationDraft.devices.filter((d) => d !== id);
	}

	revertStation() {
		const sel = this.selected;
		if (sel) this.stationDraft = draftOf(sel, this.stationDraft);
	}

	async rescan(): Promise<void> {
		this.scanning = true;
		try {
			const list = await this.act<StationList>('Rescan', 'station.list', { rescan: true });
			if (list) this.onStations(list);
		} finally {
			this.scanning = false;
		}
	}

	/** The control service runs simulations only: its station list is the simulator alone. */
	get simulateOnly(): boolean {
		return this.stations?.stations.length === 1;
	}

	/** The simulator's speed on a service that runs simulations only, in simulated seconds per second; 0 does not wait for the clock. */
	get simSpeed(): number | null {
		const sel = this.selected;
		return sel?.kind === 'sim' ? (sel.simulator?.speed ?? null) : null;
	}

	/** Select the simulator again as it is, at `speed`: a plant from a file is given again, so it is kept. */
	async useSpeed(speed: number): Promise<boolean> {
		const sel = this.selected;
		if (sel?.kind !== 'sim') return false;
		const { plant, speed: _was, ...models } = { ...NO_MODELS, ...(sel.simulator ?? {}) };
		const simulator = plant ? { plant: { path: plant.path, sha256: plant.sha256 }, speed } : { ...models, speed };
		const res = await this.act<{ selected: StationSelected }>('Set Speed', 'station.select', { kind: 'sim', simulator });
		if (!res) return false;
		if (this.stations) this.stations = { ...this.stations, selected: res.selected };
		this.stationDraft = draftOf(res.selected, this.stationDraft);
		return true;
	}

	/** The plant from a file the simulator holds, or null. */
	get plantHeld(): SimPlantHeld | null {
		const sel = this.selected;
		return sel?.kind === 'sim' ? (sel.simulator?.plant ?? null) : null;
	}

	/**
	 * Build the plant the open project gives for `params` (the values of `project.simulation_plant`)
	 * and select the simulator with it. The analysis service writes the file; the control service
	 * reads it and holds the plant until the simulator is selected again.
	 */
	async usePlant(params: Record<string, unknown>, speed: number | null = this.simSpeed): Promise<PlantFile | null> {
		if (!this.tableFiles) {
			this.refusal = toRefusal('Use Structure', new Error('No analysis service is connected, so there is no project to build a structure from.'));
			return null;
		}
		this.busy = 'Use Structure';
		this.refusal = null;
		let file: PlantFile;
		try {
			file = await this.tableFiles.request<PlantFile>('project.plant_file', { params }, { timeoutMs: 120_000 });
		} catch (err) {
			this.refusal = toRefusal('Use Structure', err);
			this.busy = null;
			return null;
		}
		const res = await this.act<{ selected: StationSelected }>('Use Structure', 'station.select', { kind: 'sim', simulator: { plant: { path: file.path, sha256: file.sha256 }, ...(speed === null ? {} : { speed }) } });
		if (!res) return null;
		if (this.stations) this.stations = { ...this.stations, selected: res.selected };
		this.stationDraft = draftOf(res.selected, this.stationDraft);
		this.refit();
		return file;
	}

	/**
	 * The SHA-256 of each of the open project's objects in `names` (`project.checksums`), or null
	 * when the analysis service could not be asked.
	 */
	async projectChecksums(names: string[]): Promise<Record<string, string> | null> {
		if (!this.tableFiles) return null;
		try {
			return (await this.tableFiles.request<{ checksums: Record<string, string> }>('project.checksums', { names })).checksums;
		} catch {
			return null;
		}
	}

	/**
	 * Select the drafted station. A physical LAN-XI module is an experimental station: the first time
	 * one is used in this window the operator is asked to confirm it (`experimentalAsk`), and the
	 * selection is sent with the acknowledgment only after `confirmExperimental`.
	 */
	async useStation(): Promise<boolean> {
		const d = this.stationDraft;
		// a plant from a file is given by Use This Structure alone; selecting the simulator's own models lets it go
		const { plant: _held, ...models } = d.simulator;
		let params: Record<string, unknown>;
		if (d.kind === 'sim') params = { kind: 'sim', simulator: models };
		else if (d.kind === 'ni') params = { kind: 'ni', devices: [...d.devices] };
		else {
			const experimental = [...this.dt9837Devices, ...this.lanxiDevices].filter((x) => x.experimental && d.devices.includes(x.id)).map((x) => x.id);
			const ask = experimental.find((id) => !this.experimentalConfirmed.has(id));
			if (ask) {
				this.experimentalAsk = ask;
				return false;
			}
			params = {
				kind: d.kind,
				devices: [...d.devices],
				...(experimental.length > 0 ? { acknowledge_experimental: true } : {}),
				...(d.kind === 'lanxi' && d.devices.length > 1 ? { ptp: { ...d.ptp } } : {})
			};
		}
		const res = await this.act<{ selected: StationSelected }>('Use Station', 'station.select', params);
		if (!res) return false;
		if (this.stations) this.stations = { ...this.stations, selected: res.selected };
		this.stationDraft = draftOf(res.selected, this.stationDraft);
		this.refit();
		if (res.selected.kind === 'ni') rememberHardware(res.selected.devices);
		return true;
	}

	/** The operator confirmed the experimental station: select it with the acknowledgment. */
	async confirmExperimental(): Promise<boolean> {
		const id = this.experimentalAsk;
		if (!id) return false;
		this.experimentalAsk = null;
		// asked once for all the modules chosen
		for (const each of [id, ...this.stationDraft.devices]) this.experimentalConfirmed.add(each);
		return this.useStation();
	}

	/** The operator did not confirm the experimental station: nothing is selected. */
	cancelExperimental() {
		this.experimentalAsk = null;
	}

	/**
	 * The NI devices this computer last chose, when the service is on the simulator now and every
	 * one of them is present: the service starts on the simulator after each restart (it never
	 * drives hardware unasked), and choosing the chassis again took four clicks in Configure every
	 * launch (HMI review, 2026-12-12). Null otherwise.
	 */
	get lastHardware(): NiDevice[] | null {
		const sel = this.selected;
		if (!sel || sel.kind !== 'sim') return null;
		const ids = recalledHardware();
		if (!ids.length) return null;
		const found = ids.map((id) => this.niDevices.find((d) => d.id === id));
		return found.every((d): d is NiDevice => !!d) ? found : null;
	}

	/** Whether this window has already put the remembered station back since it opened. */
	private restoredOnce = false;

	/**
	 * Put the remembered NI station back once, when this window holds control, no run is live and
	 * the service is on the simulator (Kevin, 2026-12-12: choosing it again every launch was "very
	 * annoying"). Choosing a station drives nothing: a run still needs its channel table applied
	 * and an Arm or Start. Once only, so a person who then picks the simulator keeps it.
	 */
	async restoreHardwareOnce(): Promise<boolean> {
		if (this.restoredOnce || !this.isController || this.isLive || !this.lastHardware) return false;
		this.restoredOnce = true;
		return this.useLastHardware();
	}

	/** Choose the remembered NI devices again. */
	async useLastHardware(): Promise<boolean> {
		const devices = this.lastHardware;
		if (!devices) return false;
		this.stationDraft = { ...this.stationDraft, kind: 'ni', devices: devices.map((d) => d.id) };
		return this.useStation();
	}

	// =========================================================================================
	// Channel table

	private adoptTable(t: ChannelTable) {
		this.server = t;
		noteApplied(t);
		this.base = t.revision;
		this.baseRows = structuredClone(t.channels);
		this.rows = structuredClone(t.channels);
		this.tableChange = null;
		this.tableCheck = null;
	}

	private onTable(t: ChannelTable) {
		const prev = this.server;
		this.server = t;
		noteApplied(t);
		const rows = $state.snapshot(this.rows) as ChannelRow[];
		// a draft that differs from the service's table only by being fitted to the station holds
		// no edit of this screen's: the service's table is taken, fitted the same way
		const fittedOnly = this.tableDirty && sameRows(rows, fitToHardware(this.baseRows, this.hardware));
		if (!this.tableDirty || fittedOnly || (prev && sameRows(rows, t.channels))) {
			this.adoptTable(t);
			const fitted = fittedOnly ? fitToHardware(structuredClone(t.channels), this.hardware) : t.channels;
			if (!sameRows(fitted, t.channels)) this.rows = fitted;
		} else if (t.revision !== this.base) {
			// Never merged silently: the table carries the abort limits.
			this.tableChange = { revision: t.revision, changes: tableChanges(this.baseRows, t.channels), server: structuredClone(t.channels) };
		}
		this.scheduleTableCheck();
		this.scheduleSetupCheck();
	}

	addRow(role: ChannelRole) {
		this.rows.push(newRow(nextIndex(this.rows), role));
	}

	removeRow(position: number) {
		this.rows.splice(position, 1);
	}

	/**
	 * An edit to the shown rows at `positions` (one, or every selected row), and to nothing else.
	 * Returns how many rows took it and how many could not (an output asked to be a control).
	 */
	editRows(positions: number[], edit: RowEdit): { changed: number; skipped: number } {
		const { rows, changed, skipped } = bulkEdit($state.snapshot(this.rows) as ChannelRow[], this.hardware, positions, edit);
		if (changed) this.rows = rows;
		return { changed, skipped };
	}

	/** Put the hardware's rows shown into the table, so the rows shown are the rows held, numbers and all. */
	materializeTable() {
		if (this.sized.some((s) => s.virtual)) this.rows = materialize(this.sized);
	}

	/** Move a row that is not on its hardware onto a free channel, settings and all. */
	moveRow(position: number, key: string) {
		this.rows = moveOnto($state.snapshot(this.rows) as ChannelRow[], this.hardware, position, key);
	}

	/**
	 * The table as a file is written from it: every row shown, each with every member it carries
	 * (the analysis columns included), and the control loops the file had. The analysis service
	 * maps the rows onto the file's columns.
	 */
	tableData(): TableData {
		return { columns: [], rows: [], channels: structuredClone(this.sized.map((s) => $state.snapshot(s.row) as ChannelRow)), environments: this.tableEnvironments };
	}

	/**
	 * A table read from a file in place of the draft: the control rows the analysis service read
	 * it as. Its rows meet the hardware by their physical channels; a row on a channel the station
	 * does not have is shown missing. Apply checks it.
	 */
	openTable(table: TableData, path: string | null = null) {
		if (!table.channels) throw new Error('The analysis service sent no channel rows for this file.');
		this.rows = structuredClone($state.snapshot(table.channels) as ChannelRow[]);
		this.tableEnvironments = table.environments ?? {};
		if (path !== null) this.tableFile = path;
		this.draftSource = fileSource(path ?? 'a table file');
	}

	/** Bind the unbound rows to the selected devices' free channels, in order. */
	bindRows(): number {
		const sel = this.selected;
		if (!sel || sel.kind === 'sim') return 0;
		const { rows, bound } = bindUnbound($state.snapshot(this.rows) as ChannelRow[], this.devicesOf(sel.kind), sel.devices);
		this.rows = rows;
		this.note = { tone: bound ? 'info' : 'warn', text: bound ? `Bound ${bound} ${bound === 1 ? 'row' : 'rows'} to free channels. Check them, then apply the table.` : 'No free channel of the right direction was left to bind.' };
		return bound;
	}

	discardTable() {
		if (!this.server) return;
		this.adoptTable(this.server);
		this.restoreEnvironments();
		this.draftSource = null;
	}

	/** Drop this screen's edits and load the service's table (after it changed underneath). */
	takeServerTable() {
		if (!this.server) return;
		this.adoptTable(this.server);
		this.restoreEnvironments();
		this.draftSource = null;
	}

	/** The control loops that go with the table this screen last applied, not with a file since dropped. */
	private restoreEnvironments() {
		this.tableEnvironments = this.appliedEnvironments;
	}

	/** Keep this screen's edits, now based on the service's present revision. The operator has seen what changed. */
	keepEditsOnServer() {
		const change = this.tableChange;
		if (!change) return;
		this.base = change.revision;
		this.baseRows = structuredClone(change.server);
		this.tableChange = null;
		this.scheduleTableCheck(0);
	}

	async applyTable(): Promise<boolean> {
		const rows = $state.snapshot(this.rows) as ChannelRow[];
		const source = this.draftSource;
		const res = await this.act<ChannelsSetResult>('Apply Table', 'channels.set', { revision: this.base, channels: rows, ...(source ? { source } : {}) });
		if (!res) {
			const r = this.refusal;
			if (r?.reason === 'stale_revision') await this.showServerChange();
			if (r?.reason === 'table_invalid' && r.detail) this.tableCheck = { errors: (r.detail.errors as ReportItem[]) ?? [], warnings: (r.detail.warnings as ReportItem[]) ?? [] };
			return false;
		}
		this.base = res.revision;
		this.baseRows = rows;
		this.server = { revision: res.revision, channels: rows, report: res.report };
		if (!source) {
			rememberApplied(rows);
			this.keepSeedTable(null);
		}
		this.tableCheck = res.report;
		this.tableChange = null;
		this.appliedEnvironments = this.tableEnvironments;
		this.draftSource = null;
		this.note = source
			? { tone: 'warn', text: `Channel table sent (revision ${res.revision}). It came from ${source.kind === 'project' ? 'the project' : 'a file'}, so it is restored until you review and apply it; no run arms on it before then.` }
			: { tone: 'pass', text: `Channel table applied (revision ${res.revision}).` };
		// the service's own word on what it now holds, restored or not
		void this.showServerTable();
		return true;
	}

	private async showServerTable() {
		try {
			const t = await this.control.request<ChannelTable>('channels.get');
			if (t.revision === this.base) {
				this.server = t;
				noteApplied(t);
			}
		} catch {
			/* the next channels.changed says the same */
		}
	}

	/**
	 * The operator applies the restored table they reviewed, at the revision shown. Applying
	 * changes no value; it lets runs arm on the table.
	 */
	async applyRestored(auto = false): Promise<boolean> {
		const t = this.server;
		if (!t?.restored) return false;
		const res = await this.act<ChannelsApplyResult>('Apply Restored Table', 'channels.apply', { revision: t.revision });
		if (!res) {
			if (this.refusal?.reason === 'stale_revision') {
				await this.showServerChange();
				// nobody pressed anything, and the newer table waits for its own review
				if (auto) this.refusal = null;
			}
			return false;
		}
		this.server = { ...t, restored: undefined, report: res.report };
		rememberApplied(t.channels);
		this.keepSeedTable(null);
		this.note = auto
			? { tone: 'pass', text: `Channel table revision ${res.revision} applied by itself: it is the table last applied on this computer.` }
			: { tone: 'pass', text: `Channel table revision ${res.revision} applied; runs may arm on it.` };
		return true;
	}

	/** The table the service holds is the one a seed sent. */
	get tableIsSeeds(): boolean {
		return !!this.server && !!this.seedTable && sameRows(this.server.channels, this.seedTable);
	}

	/** The table last applied on this computer, or null. */
	get lastApplied(): ChannelRow[] | null {
		return recalledApplied();
	}

	/** After a seed not taken, the table it changed is on the service again: applied at once where it is the one last applied here, or left for its review. */
	async settleTable(/** The table was the station's own, not an earlier seed's nobody had applied. */ own: boolean): Promise<boolean> {
		if (own) this.keepSeedTable(null);
		await this.showServerTable();
		return !this.server?.restored || (await this.applyLastTableOnce());
	}

	/** Whether the service holds, restored, the very table this computer last applied. */
	get restoredIsLastApplied(): boolean {
		const t = this.server;
		if (!t?.restored || this.tableIsSeeds) return false;
		// a seed at work sends tables of its own: one applied meanwhile would be refused as changed
		if (this.busy || this.draftsHeld || this.seedAwaited) return false;
		const last = recalledApplied();
		return last !== null && sameRows(t.channels, last);
	}

	/** The restored revision this window last applied by itself, so a refusal is not retried in a loop. */
	private autoAppliedRevision: number | null = null;

	/**
	 * Apply a restored table by itself when it is the table this computer last applied, every value
	 * the same (Kevin, 2026-12-13: applying it after every restart was "another annoyance"). Only
	 * when this window holds control and no run is live. A table that differs in any value, or one a
	 * seed sent, still waits for the review.
	 */
	async applyLastTableOnce(): Promise<boolean> {
		const t = this.server;
		if (!t || !this.isController || this.isLive || !this.restoredIsLastApplied) return false;
		if (this.autoAppliedRevision === t.revision) return false;
		this.autoAppliedRevision = t.revision;
		return this.applyRestored(true);
	}

	/** Why no several-shaker run arms yet: a control a seed put in the table has no abort limits. */
	get limitsWait(): string | null {
		const made = new Set([...this.seedControls, ...Object.values(this.origins).flatMap((o) => o.made_controls ?? [])]);
		const bare = (this.server?.channels ?? []).filter((r) => made.has(r.index) && withoutLimits(r)).map((r) => r.index);
		if (!bare.length) return null;
		return `Type a measured-level abort for channel ${bare.join(', ')} in the channel table and apply it first: a seed made ${bare.length === 1 ? 'it a control' : 'them controls'}, and the seed never sets one. The abort band about the reference is another protection.`;
	}

	/** Keep which channels a seed made controls, across a reload. */
	keepSeedControls(channels: number[]): void {
		this.seedControls = channels;
		write(this.localStore, SEED_CONTROLS_KEY, channels.length ? JSON.stringify(channels) : null);
	}

	private keepSeedTable(rows: ChannelRow[] | null): void {
		this.seedTable = rows;
		write(this.localStore, SEED_TABLE_KEY, rows && JSON.stringify(rows));
	}

	/**
	 * Send `rows`, which a seed asked for, as this station's table: the request a project's table is
	 * sent with (`takeProjectTable`), so the service holds it restored until the operator reviews and
	 * applies it, and it is not remembered as a table applied here. The draft of the table is put
	 * back when it is refused.
	 */
	async applySeededTable(rows: ChannelRow[], name: string): Promise<boolean> {
		this.rows = structuredClone(rows);
		this.draftSource = { kind: 'project', name };
		const was = this.seedTable;
		// before it is sent: the service's word that it holds the table can come ahead of its answer
		this.keepSeedTable(rows);
		if (await this.applyTable()) return true;
		this.keepSeedTable(was);
		this.discardTable();
		return false;
	}

	// ---- the project as the table's home ---------------------------------------------------

	private async projectTable(name: string | null): Promise<ProjectChannelTable> {
		if (!this.tableFiles) throw new Error('No analysis service is connected, so there is no project to read.');
		return this.tableFiles.request<ProjectChannelTable>('project.channel_table', name ? { name } : {});
	}

	/** Read the project's channel table and show what taking it would change; nothing is taken yet. */
	async reviewProjectTable(name: string | null = null): Promise<boolean> {
		this.homeProblem = null;
		this.homeReview = null;
		try {
			const t = await this.projectTable(name);
			const rows = t.channels;
			const check = await this.control.request<ChannelsSetResult>('channels.set', { revision: this.base, channels: rows, dry_run: true });
			this.homeReview = {
				direction: 'use',
				name: t.name,
				rows,
				environments: t.environments as Record<string, ChannelEnvironment>,
				changes: whatChanges(this.server?.channels ?? null, rows),
				tables: t.tables,
				warnings: t.warnings,
				report: check.report,
				replaces: false
			};
			return true;
		} catch (err) {
			this.homeProblem = `The project's channel table was not read: ${toRefusal('Use the Project\'s Channel Table', err).message}`;
			return false;
		}
	}

	/**
	 * Take the reviewed project table: it replaces the draft and is sent with the project as its
	 * source, so the service holds it restored until the operator applies it.
	 */
	async takeProjectTable(): Promise<boolean> {
		const r = this.homeReview;
		if (!r || r.direction !== 'use') return false;
		if (r.report && r.report.errors.length > 0) {
			this.homeProblem = `The control service refuses this table: ${r.report.errors.map((e) => e.message).join('; ')}`;
			return false;
		}
		this.rows = structuredClone(r.rows);
		this.tableEnvironments = r.environments;
		this.draftSource = { kind: 'project', name: r.name };
		this.homeReview = null;
		const ok = await this.applyTable();
		if (!ok && this.refusal) this.homeProblem = this.refusal.message;
		return ok;
	}

	/**
	 * Simulate: the project's channel table `name` sent and applied at once. A table from a project
	 * is otherwise held restored until it is reviewed, which protects hardware a simulation has none of.
	 */
	async applyProjectTable(name: string, rows: ChannelRow[] | null = null): Promise<boolean> {
		let t: ProjectChannelTable;
		try {
			t = await this.projectTable(name);
		} catch (err) {
			this.refusal = toRefusal('Apply Table', err);
			return false;
		}
		this.rows = structuredClone(rows ?? t.channels);
		this.tableEnvironments = t.environments as Record<string, ChannelEnvironment>;
		this.draftSource = null;
		return this.applyTable();
	}

	/** The names of the open project's channel tables, none with no project or none in it; and whether the one read was ever set up for a test: one that came with an imported recording never was. */
	async projectTables(name: string | null = null): Promise<{ names: string[]; forTest: boolean }> {
		try {
			const t = await this.projectTable(name);
			return { names: t.tables, forTest: t.warnings.length === 0 };
		} catch {
			return { names: [], forTest: false };
		}
	}

	/** The project's channel table `name` as the control service judges it, with nothing changed; null when it cannot be asked. */
	async checkProjectTable(name: string): Promise<ValidationReport | null> {
		try {
			const t = await this.projectTable(name);
			const res = await this.control.request<ChannelsSetResult>('channels.set', { revision: this.base, channels: t.channels, dry_run: true });
			return res.report;
		} catch {
			return null;
		}
	}

	/** Show what sending the service's table to the project would change; nothing is sent yet. */
	async reviewSendToProject(name: string | null = null): Promise<boolean> {
		this.homeProblem = null;
		this.homeReview = null;
		const t = this.server;
		if (!t) return false;
		let present: ProjectChannelTable | null = null;
		try {
			present = await this.projectTable(name);
		} catch (err) {
			const r = toRefusal('Send Table to Project', err);
			if (r.code !== 'not_found') {
				this.homeProblem = `The project's channel table was not read: ${r.message}`;
				return false;
			}
		}
		const target = present?.name ?? name ?? 'Channel Table';
		this.homeReview = {
			direction: 'send',
			name: target,
			rows: structuredClone(t.channels),
			environments: (present?.environments as Record<string, ChannelEnvironment> | undefined) ?? this.tableEnvironments,
			changes: whatChanges(present?.channels ?? null, t.channels),
			tables: present?.tables ?? [],
			warnings: present?.warnings ?? [],
			report: null,
			replaces: present !== null
		};
		return true;
	}

	/** Send the reviewed table, every analysis column with it, to the project. */
	async sendToProject(): Promise<boolean> {
		const r = this.homeReview;
		if (!r || r.direction !== 'send' || !this.tableFiles) return false;
		try {
			const res = await this.tableFiles.request<{ name: string; project: ProjectSummary }>('project.put_channel_table', {
				name: r.name,
				channels: r.rows,
				environments: r.environments,
				...(r.replaces ? { replace: true } : {})
			});
			if (res.project) this.onProject?.(res.project);
			this.homeReview = null;
			this.note = { tone: 'pass', text: `The channel table is in the project as "${res.name}". Save the project to keep it.` };
			return true;
		} catch (err) {
			this.homeProblem = `The table was not sent to the project: ${toRefusal('Send Table to Project', err).message}`;
			return false;
		}
	}

	cancelHome() {
		this.homeReview = null;
		this.homeProblem = null;
	}

	/** Read the table again and show what changed; never retried on the operator's behalf. */
	private async showServerChange() {
		try {
			const t = await this.control.request<ChannelTable>('channels.get');
			this.server = t;
			noteApplied(t);
			this.tableChange = { revision: t.revision, changes: tableChanges(this.baseRows, t.channels), server: structuredClone(t.channels) };
		} catch {
			/* the refusal is already on screen */
		}
	}

	scheduleTableCheck(delay = this.checkDelayMs) {
		if (this.tableTimer) clearTimeout(this.tableTimer);
		this.tableTimer = setTimeout(() => void this.checkTable(), delay);
	}

	/** The service's verdict on the draft table (`dry_run`: no control needed, nothing written). */
	async checkTable(): Promise<ValidationReport | null> {
		if (this.tableTimer) clearTimeout(this.tableTimer);
		this.tableTimer = null;
		if (!this.connected || !this.server) return null;
		const seq = ++this.tableSeq;
		try {
			const res = await this.control.request<ChannelsSetResult>('channels.set', { revision: this.base, channels: $state.snapshot(this.rows), dry_run: true });
			if (seq === this.tableSeq) this.tableCheck = res.report;
			return res.report;
		} catch {
			return null;
		}
	}

	// =========================================================================================
	// Setup

	scheduleSetupCheck(delay = this.checkDelayMs) {
		if (this.setupTimer) clearTimeout(this.setupTimer);
		this.setupTimer = setTimeout(() => void this.checkSetup(), delay);
	}

	/** The service's verdict on the draft setup and its derived numbers (`dry_run`). */
	async checkSetup(): Promise<RandomDryRunResult | null> {
		if (this.setupTimer) clearTimeout(this.setupTimer);
		this.setupTimer = null;
		if (!this.connected) return null;
		const seq = ++this.setupSeq;
		if (errorCount(this.local) > 0) {
			this.setupCheck = null;
			return null;
		}
		this.checking = true;
		const key = this.setupKey;
		try {
			const res = await this.control.request<RandomDryRunResult>('random.configure', { config: this.config, dry_run: true });
			if (seq === this.setupSeq) {
				this.setupCheck = res;
				this.checkedKey = key;
			}
			return res;
		} catch {
			return null;
		} finally {
			if (seq === this.setupSeq) this.checking = false;
		}
	}

	/** Put the editor back to the setup the service holds. */
	revertSetup() {
		const held = this.held;
		if (!held) return;
		this.setup = structuredClone(held.draft);
		this.setBase(held.key);
	}

	private setHeld(held: HeldSetup) {
		this.held = held;
		write(this.localStore, HELD_TABLE_KEY, JSON.stringify({ runId: held.runId, table: held.table }));
	}

	/** The table a run's setup was taken against, as this browser last knew it: a reload reads the setup back without it. */
	private heldTable(runId: string): number | null {
		if (this.held?.runId === runId) return this.held.table;
		try {
			const kept = JSON.parse(read(this.localStore, HELD_TABLE_KEY) ?? 'null') as { runId?: string; table?: number | null } | null;
			return kept?.runId === runId ? (kept.table ?? null) : null;
		} catch {
			return null;
		}
	}

	/**
	 * Keep `levels` as the Default Levels. A setup that is still as a new one is made takes them; one
	 * that was changed, opened or run keeps its own.
	 */
	setDefaultLevels(levels: number[]): string | null {
		const was = this.setupKey;
		const asNew = was === configKey(toConfig(defaultSetup()));
		const wrong = keepDefaultLevels(levels);
		if (wrong || !asNew || this.locked) return wrong;
		this.setup.schedule = defaultSetup().schedule;
		if (this.baseKey === was) this.setBase(this.setupKey);
		return null;
	}

	private setBase(key: string) {
		this.baseKey = key;
		write(this.localStore, BASE_KEY, key);
	}

	/** Send the setup (`random.configure`). It replaces what the service held. */
	async apply(): Promise<boolean> {
		if (this.standNow) {
			await this.standNow('random');
			if (!this.actions.apply.enabled) return false;
		}
		return this.send();
	}

	/**
	 * Send the table's edits and the setup for a stored model's load. After a run has ended the
	 * service already holds this setup and Apply Setup is off, but a model is loaded into a new run,
	 * so it is sent again.
	 */
	private async applyForModel(): Promise<boolean> {
		if (this.standNow) await this.standNow('random');
		if (this.locked || !this.isController || this.setupErrorCount > 0) return false;
		if (this.tableDirty && !(await this.applyTable())) return false;
		return this.send();
	}

	private async send(): Promise<boolean> {
		const config = this.config;
		const key = this.setupKey;
		const draft = $state.snapshot(this.setup) as SetupDraft;
		const views = this.checkedKey === key ? (this.setupCheck?.views ?? []) : [];
		const res = await this.act<RandomConfigureResult>('Apply Setup', 'random.configure', { config });
		if (!res) {
			const r = this.refusal;
			if (r?.reason === 'config_invalid' && r.detail) {
				this.setupCheck = { errors: (r.detail.errors as ReportItem[]) ?? [], warnings: (r.detail.warnings as ReportItem[]) ?? [], derived: null, views: [] };
				this.checkedKey = key;
			}
			if (r?.reason === 'table_invalid' && r.detail) {
				this.tableCheck = { errors: (r.detail.errors as ReportItem[]) ?? [], warnings: (r.detail.warnings as ReportItem[]) ?? [] };
			}
			return false;
		}
		const runId = res.state.run_id;
		this.setBase(key);
		this.applied?.('random', config, key);
		// What was sent is what the service holds; its own copy is read back to replace this one.
		if (runId) this.setHeld({ runId, config, derived: res.derived, views, draft, key, table: this.tableRevision });
		this.onState(res.state);
		if (runId) void this.readHeld(runId, true);
		return true;
	}

	/** Read back what the service holds for a run (`random.config`). One read per run at a time. */
	private async readHeld(runId: string, again = false): Promise<void> {
		if (this.heldReading === runId || (!again && this.held?.runId === runId)) return;
		this.heldReading = runId;
		try {
			this.onHeld(await this.control.request<RandomConfigResult>('random.config'), this.run);
		} catch {
			/* the status stays unread; the next state event or sync reads it again */
		} finally {
			if (this.heldReading === runId) this.heldReading = null;
		}
	}

	/**
	 * The service's setup for the present run. The editor takes it when the operator has changed
	 * nothing here since the setup it last started from (so a second screen, or a screen that was
	 * reloaded, shows what the run uses); an operator's own changes are never replaced.
	 */
	private onHeld(r: RandomConfigResult, run: RandomState | null) {
		if (!r.run_id || !r.config || !r.derived) {
			this.held = null;
			return;
		}
		// An answer about a run that has since been replaced: that run's own read follows.
		if (run && run.run_id !== r.run_id) return;
		let draft = fromConfig(r.config);
		let key = configKey(toConfig(draft));
		// a number read back one last digit off is the number that was sent: the editor's own stands
		if (this.held?.runId === r.run_id && sameKey(this.held.key, key)) ({ draft, key } = this.held);
		else if (sameKey(this.setupKey, key)) [draft, key] = [$state.snapshot(this.setup) as SetupDraft, this.setupKey];
		const table = this.heldTable(r.run_id) ?? this.tableRevision;
		this.setHeld({ runId: r.run_id, config: r.config, derived: r.derived, views: r.views, draft, key, table });
		if (key === this.setupKey) {
			this.setBase(key);
		} else if (this.setupKey === this.baseKey) {
			this.setup = structuredClone(draft);
			this.setBase(key);
		}
	}

	// =========================================================================================
	// Run

	private onState(s: RandomState) {
		const prev = this.run;
		// A reply older than the run's own word that it finished is not applied.
		if (regresses(prev, s)) return;
		this.run = s;
		if (!s.run_id || s.state === 'unconfigured') this.held = null;
		else if (this.held?.runId !== s.run_id) void this.readHeld(s.run_id);
		// A new run starts with an empty display; a finished run keeps its last frame.
		if (prev && prev.run_id !== s.run_id) this.live = null;
		// When a run starts driving, the live view comes forward once.
		const driving = (x: RandomState | null) => !!x && (x.state === 'running' || x.state === 'review' || x.state === 'stopping');
		if (driving(s) && (!driving(prev) || prev?.run_id !== s.run_id)) this.tab = 'live';
		this.model.onState(prev, s);
	}

	private onLive(l: RandomLiveHead) {
		if (this.run && l.run_id !== this.run.run_id) return;
		// Only the numbers: a screen's plots read their own data from the display.
		const { views: _v, plots: _p, ...head } = l as RandomLiveHead & { views?: unknown; plots?: unknown };
		this.live = head;
	}

	/** Each run has its own log, started at configure and at every new run. */
	private onLog(e: RandomLogEvent) {
		const restart = e.run_id !== this.logRun;
		this.logRun = e.run_id;
		// An entry the first read already brought is not shown twice.
		const fresh = restart ? e.entries : e.entries.filter((x) => x.seq >= this.logNext);
		if (restart) {
			this.log = [];
			this.logNext = 0;
		}
		if (!fresh.length) return;
		this.agent.onLog(fresh);
		this.log = [...this.log, ...fresh].slice(-LOG_LIMIT);
		this.logNext = fresh[fresh.length - 1].seq + 1;
	}

	async arm(overrideAck?: string): Promise<boolean> {
		const res = await this.act<RandomState>(overrideAck === undefined ? 'Arm' : 'Arm Past Feasibility', 'random.arm', overrideAck === undefined ? {} : { override_ack: overrideAck });
		if (res) this.onState(res);
		else this.askAboveSpec();
		return !!res;
	}

	/** An arm refused because the run goes above its test spec asks the operator (`AboveSpecDialog`). */
	private askAboveSpec() {
		if (this.refusal?.reason === 'above_spec_unconfirmed') this.aboveSpecAsk = (this.refusal.detail?.above_spec as AboveSpec | undefined) ?? null;
	}

	/** The operator confirmed that the run goes above the test spec: arm it. The service asks once a run. */
	async confirmAboveSpec(): Promise<boolean> {
		if (!this.aboveSpecAsk) return false;
		this.aboveSpecAsk = null;
		const res = await this.act<RandomState>('Arm', 'random.arm', { above_spec_confirmed: true });
		if (res) this.onState(res);
		return !!res;
	}

	/** The operator went back: nothing is armed. */
	cancelAboveSpec() {
		this.aboveSpecAsk = null;
		if (this.refusal?.reason === 'above_spec_unconfirmed') this.refusal = null;
	}

	async start(): Promise<boolean> {
		const res = await this.act<RandomState>('Start', 'random.start');
		if (!res) this.askAboveSpec();
		if (res) {
			this.onState(res);
			this.model.started();
		}
		return !!res;
	}

	async proceed(): Promise<boolean> {
		const res = await this.act<RandomState>('Proceed', 'random.proceed');
		if (res) this.onState(res);
		return !!res;
	}

	async level(deltaDb: number): Promise<number | null> {
		const res = await this.act<RandomLevelResult>(deltaDb > 0 ? 'Level Up' : 'Level Down', 'random.level', { delta_db: deltaDb });
		return res?.level_db ?? null;
	}

	async goTo(db: number): Promise<number | null> {
		const res = await this.act<RandomLevelResult>('Go to Level', 'random.level', { to_db: db });
		return res?.level_db ?? null;
	}

	async setMode(mode: LadderMode): Promise<boolean> {
		const res = await this.act<{ mode: LadderMode }>(mode === 'manual' ? 'Manual Ladder' : 'Automatic Ladder', 'random.mode', { mode });
		return !!res;
	}

	/** The controlled stop. Any connected screen may send it. Never waits on another request. */
	async stop(): Promise<boolean> {
		const res = await this.act<RandomState>('Stop', 'random.stop', {}, false);
		if (res) this.onState(res);
		return !!res;
	}

	/** Ends the run within one control loop, without the ramp. Any connected screen may send it. */
	async abort(): Promise<boolean> {
		const res = await this.act<RandomState>('Abort', 'random.abort', {}, false);
		if (res) this.onState(res);
		return !!res;
	}

	async reset(): Promise<boolean> {
		// A new run from the same setup: what the service held carries over to it, if it was this run's.
		const held = this.held?.runId === this.run?.run_id ? this.held : null;
		const res = await this.act<RandomState>('New Run', 'random.reset');
		if (!res) return false;
		if (held && res.run_id && this.held === held) this.setHeld({ ...held, runId: res.run_id });
		this.onState(res);
		return true;
	}

	async clear(): Promise<boolean> {
		const res = await this.act<RandomState>('Clear', 'random.clear');
		if (!res) return false;
		this.onState(res);
		return true;
	}

	dismissRefusal() {
		this.refusal = null;
	}

	dismissNote() {
		this.note = null;
	}

	/**
	 * One request with its refusal kept by reason. `exclusive` requests set `busy`; Stop and Abort
	 * are never held back by another request in flight, and never mark the screen busy.
	 */
	private async act<R>(verb: string, method: string, params: Record<string, unknown> = {}, exclusive = true): Promise<R | null> {
		if (exclusive) this.busy = verb;
		this.refusal = null;
		try {
			return await this.control.request<R>(method, params);
		} catch (err) {
			this.refusal = toRefusal(verb, err);
			if (this.refusal.reason === 'not_controller') void this.refreshSession();
			return null;
		} finally {
			if (exclusive && this.busy === verb) this.busy = null;
		}
	}
}

const LAST_HARDWARE = 'hertzforge.lastHardware';
const LAST_APPLIED_TABLE = 'hertzforge.lastAppliedTable';

/** Keep the table the service holds applied, as the one a restored table is matched against. */
function noteApplied(t: ChannelTable): void {
	if (!t.restored) rememberApplied(t.channels);
}

function rememberApplied(rows: ChannelRow[]): void {
	try {
		localStorage.setItem(LAST_APPLIED_TABLE, JSON.stringify(rows));
	} catch {
		/* nowhere to keep it: a restored table waits for the review */
	}
}

function recalledApplied(): ChannelRow[] | null {
	try {
		const v = JSON.parse(localStorage.getItem(LAST_APPLIED_TABLE) ?? 'null');
		return Array.isArray(v) ? (v as ChannelRow[]) : null;
	} catch {
		return null;
	}
}

function rememberHardware(devices: string[]): void {
	try {
		localStorage.setItem(LAST_HARDWARE, JSON.stringify(devices));
	} catch {
		/* nowhere to keep it: the person chooses in Configure next time */
	}
}

function recalledHardware(): string[] {
	try {
		const v = JSON.parse(localStorage.getItem(LAST_HARDWARE) ?? '[]');
		return Array.isArray(v) ? v.filter((d): d is string => typeof d === 'string') : [];
	} catch {
		return [];
	}
}
