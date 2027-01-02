/**
 * Mock control service.
 *
 * Two surfaces, sharing one run slot as the real service does:
 *
 * - `sim.*`: a fake random-vibration simulation that streams `random.display` at 5 Hz. One
 *   profile is built to abort, so the shell's abort path can be seen without hardware.
 * - The hardware and Random control methods (`session.*`, `station.*`, `channels.*`,
 *   `random.*`; schema/PROTOCOL.md, "Hardware and Random Control"): controller ownership with
 *   the safe stop of an unattended run, a station list with a simulator and an NI chassis, the
 *   channel table with revisions and named validation, and a believable closed-loop Random run
 *   (system identification, the coherence gate, the review hold, a soft start, the level ladder,
 *   full level, controlled stop, abort and protection trips) streaming `random.state`,
 *   `random.live` and `random.log`, and to a screen that subscribes (`random.subscribe`), its own
 *   `random.data` with only the plots it asked for.
 * - Classical shock (`shock.*` and the classical world of `laws.*`; `./shock`), SRS shock
 *   (`srs.*` and the SRS world; `./srs`), Sine (`sine.*` and the Sine world; `./sine`), time
 *   waveform replication (`twr.*` and the TWR world; `./twr`), Explorer (`explorer.*`;
 *   `./explorer`) and the Recorder (`recorder.*`; `./recorder`), on the same run slot and
 *   controller seat.
 *
 * Every value it produces is simulated. Its NI devices are driver-simulated unless a test asks
 * otherwise, so in the shell everything it sends is tagged `SIM`.
 */

import { offLists } from './shared';
import type {
	AboveSpec,
	AppliedScale,
	SpecScale,
	AgentSeatState,
	Alarm,
	BandDb,
	ChannelRow,
	RestoredTable,
	ChannelsSetParams,
	ClockDomain,
	ControlParams,
	DataPlot,
	DataSource,
	Derived,
	FeasibilityVerdict,
	IdentificationReview,
	Grid,
	LadderMode,
	LiveChannel,
	LogEntry,
	LogKind,
	NiDevice,
	NiStation,
	Dt9837Device,
	Dt9837Station,
	LanxiDevice,
	LanxiStation,
	PtpChoice,
	StationKind,
	RandomConfig,
	RandomData,
	RandomLive,
	RandomLiveHead,
	RandomOutcome,
	RandomPhase,
	RandomRunState,
	RandomState,
	RandomSubscribeResult,
	ReadingRow,
	RefusalReason,
	ReportItem,
	RunRecordRef,
	RunState,
	SessionState,
	SimModels,
	SimProfile,
	SimStation,
	SimulatorChoice,
	SpectrumView,
	StationClass,
	StationList,
	StationRef,
	StationSelected,
	SubscribePlot,
	Trip,
	ValidationReport,
	View
} from '../types';
import { controlErrorView, errorOf, limitAt } from './controlError';
import { MockConnection, MockError, type MockMethod, type MockServer } from './socket';
import { checksLogText, mockChecks, withChecks } from './prerun';
import { createShockMock } from './shock';
import { createSrsMock } from './srs';
import { createSineMock } from './sine';
import { createMixedMock } from './mixed';
import { createTwrMock } from './twr';
import { createExplorerMock } from './explorer';
import { createRecorderMock } from './recorder';
import { createModalTestMock } from './modalTest';
import { createModelFinderMock } from './modelFinder';
import { createMimoShockMock } from './mimoShock';
import { createMimoSineMock, MOCK_STRUCTURES, structureSize } from './mimoSine';
import { createMimoTwrMock } from './mimoTwr';
import { createMimoMixedMock } from './mimoMixed';
import { binEdges } from './bins';
import {
	breakpointArrays,
	frequencyLines,
	gauss,
	hashSeed,
	QUAL_SPEC,
	rms,
	rng,
	scaleSpec,
	sdofT2,
	specAt,
	specRms,
	WORKMANSHIP_SPEC,
	type Breakpoints
} from './synth';
import { spectrogram, timeWindow, windowOf } from './history';

export interface ControlServerOptions {
	/** Run seconds per real second for `random.*` runs (1 = real time). */
	speed?: number;
	/** Seconds an unattended live run, or a vanished controller's seat, is kept. */
	timeoutS?: number;
	/** Present the NI devices as physical (`HARDWARE`). Default: driver-simulated, tagged `SIM`. */
	niReal?: boolean;
	/** The NI-DAQmx runtime is installed. Default true. */
	niInstalled?: boolean;
	/** A physical DT9837A is attached, with its driver installed. Default false. */
	dt9837Card?: boolean;
	/** The DT9837A scan lists the emulator, as the service does with `HERTZFORGE_DT9837_EMULATOR=1`. Default false. */
	dt9837Emulator?: boolean;
	/** Run seconds after engaging at which a resonance near 420 Hz grows until the envelope abort trips. */
	abortDemoAtS?: number;
	/** Feasibility, when given, comes back exceeded, so the blocked path and the override can be seen. */
	feasibilityExceeds?: boolean;
	/** Band coherence system identification reaches (default 0.94). */
	coherence?: number;
	/** The Recorder's data volume, free bytes (default 100 GiB); null when it cannot be read. */
	recorderFreeBytes?: number | null;
	/** A MIMO Shock run's second level ends on an absolute abort line. */
	mimoShockAbsoluteAbort?: boolean;
	/** A MIMO TWR run's second rung trips: on the first control's envelope, or on the first limit channel's peak. */
	mimoTwrTrip?: 'envelope' | 'limit';
	/** The Model Finder burst that holds the run, from 1. */
	modelFinderAbruptAt?: number;
	/** What that burst holds as; an abrupt step when absent. */
	modelFinderHold?: 'abrupt' | 'not_judged' | 'far_over' | 'limit_gauge' | 'control_gauge';
	/** The service's register of holds cannot be written. */
	modelFinderNoRegister?: boolean;
	/** An earlier run left a hold open on the channels. */
	modelFinderEarlierHold?: boolean;
	/** The closing survey stays this far under its level, dB; and the first one is held over a limit. */
	modelFinderClosingStage?: -6 | -12;
	modelFinderClosingOverLimit?: boolean;
	/** The Model Finder's first survey cannot be used, for this reason. */
	modelFinderFails?: 'poor_coherence' | 'limit_in_noise' | 'control_gauge' | 'survey_too_low';
	/** The Model Finder's closing survey finds the article still on its way back. */
	modelFinderComingBack?: boolean;
	/** The article differs at the end of a run, and in this many surveys taken again after it. */
	modelFinderDiffers?: number;
	/** Model Finder is not armed without a ceiling a person typed for the article. */
	modelFinderNeedsCeiling?: boolean;
	/** Every connection is an agent's to the Model Finder, which refuses it what only a person may do. */
	modelFinderAgent?: boolean;
	/** Where a Random or Sine run's folder is made (default `~/Hertzforge_Data`). */
	dataRoot?: string;
	/** A Random, Sine, classical shock, SRS shock, MIMO Shock, TWR or Explorer run's record: refused at arm or start (`unwritable`), or a stream stops while it runs (`problem`). */
	record?: 'unwritable' | 'problem';
	/** The simulator's inputs and outputs (default 8 and 1), so a larger channel table can be seen. */
	simInputs?: number;
	simOutputs?: number;
	/** The station's agent seat, carried in `session.state` and `session.changed` when given; absent, as with no setting file (or a service from before the seat), they carry none. */
	agentSeat?: AgentSeatState;
	/** The agent clients `seat.clients` lists. */
	agentClients?: { name: string; ceiling: number; connected: boolean }[];
}

// ---------------------------------------------------------------------------------------------
// sim.* (unchanged surface)

interface Profile extends SimProfile {
	spec: Breakpoints;
	/** Elapsed time (s) at which a resonance starts to grow past the abort limit. */
	growsAt?: number;
}

const PROFILES: Profile[] = [
	{ id: 'qual', title: 'Qualification Random', summary: '20 to 2000 Hz, 0.04 g²/Hz plateau, 6.06 g rms at 0 dB.', spec: QUAL_SPEC },
	{ id: 'workmanship', title: 'Workmanship Screen', summary: '20 to 2000 Hz, 0.04 g²/Hz plateau to 500 Hz.', spec: WORKMANSHIP_SPEC },
	{
		id: 'abort-demo',
		title: 'Abort Demonstration',
		summary: 'Qualification profile with a resonance near 420 Hz that grows until the abort limit trips.',
		spec: QUAL_SPEC,
		growsAt: 4
	}
];

const TOLERANCE_DB = 3;
const ABORT_DB = 6;
const FRAME_MS = 200;

interface SimRun {
	id: string;
	profile: Profile;
	targetDb: number;
	speed: number;
	elapsed: number;
	frames: number;
	timer: ReturnType<typeof setInterval>;
}

// ---------------------------------------------------------------------------------------------
// Hardware and Random control: constants and defaults

const HEARTBEAT_S = 5;
const TIMEOUT_S = 30;
const SIM_INPUTS = 8;
const SIM_OUTPUTS = 1;
/** The simulator's plant: two resonances, as the real service's. */
const PLANT: [number, number][] = [
	[200, 8],
	[550, 10]
];
const G_IN_PER_S2 = 386.089;
const MIN_LINES = 8;
const MAX_LOOPS_PER_FRAME = 20;
const GATE_S = 0.5;
const SOFT_START_DEFAULT_S = 5;
/** What `random.subscribe` offers (PROTOCOL.md, "Live Data Subscriptions"). */
const QUANTITIES = ['control', 'control_error', 'drive', 'response', 'time', 'spectrogram', 'frf', 'coherence', 'readings'] as const;
const WITH_CHANNELS = new Set<string>(['response', 'time', 'spectrogram']);

/** The protocol's control defaults (PROTOCOL.md, "Random Test Configuration"). */
const CONTROL_DEFAULTS = {
	composite: 'weighted_avg',
	weights: [] as { channel: number; weight: number }[],
	control_dof: 120,
	damping: 4,
	max_lines_out: 10,
	max_loops_out: 5,
	max_sigma: 5 as number | null,
	drive_ceiling_vrms: 10,
	drive_abort_vrms: null as number | null,
	coherence_floor: 0.5,
	trust_coherence: 0.5,
	trust_h_floor_frac: 0,
	review_after_sysid: true,
	pretest: { averages: 4, level_db: -20, max_vrms: 1 as number | null, start_vrms: 0.01, shaped: false },
	soft_start_db: 9,
	soft_start_relax_db: 6,
	level_ramp_s: 3,
	shutdown_ramp_s: 3
};
type Control = typeof CONTROL_DEFAULTS;

function withDefaults(c: ControlParams | undefined): Control {
	const given = c ?? {};
	return { ...CONTROL_DEFAULTS, ...given, pretest: { ...CONTROL_DEFAULTS.pretest, ...(given.pretest ?? {}) } } as Control;
}

const NO_ABORT = { accel_g: null, velocity_ips: null, displacement_mil: null };

function newRow(index: number, description: string, role: ChannelRow['role'], units: string): ChannelRow {
	return {
		index,
		enabled: true,
		description,
		role,
		physical: null,
		interface: 'single_ended',
		iepe_bias_v: null,
		units,
		sensitivity_mv_per_eu: units === 'V' ? 1000 : 100,
		range_max: units === 'V' ? 10 : 100,
		polarity: 'positive',
		control_group: null,
		abort: { ...NO_ABORT }
	};
}

/** The scan the mock reports: one chassis, an input module and an output module. */
function scanDevices(real: boolean): NiDevice[] {
	const sn = (s: string) => (real ? s : '');
	const ch = (prefix: string) => [0, 1, 2, 3].map((k) => ({ id: `${prefix}${k}`, label: `${prefix}${k}` }));
	return [
		{ id: 'cDAQ1', product: 'cDAQ-9178', serial: sn('01C2D3E4'), simulated: !real, parent: null, slot: null, timing_family: 'cDAQ1', inputs: [], outputs: [] },
		{ id: 'cDAQ1Mod1', product: 'NI 9234', serial: sn('01A2B3C4'), simulated: !real, parent: 'cDAQ1', slot: 1, timing_family: 'cDAQ1', inputs: ch('ai'), outputs: [], capabilities: { input_ranges_v: [5], output_ranges_v: null, iepe: true, sample_rate_hz: { min: 1651.6129032258063, max: 51200 } } },
		{ id: 'cDAQ1Mod2', product: 'NI 9263', serial: sn('01A2B3C5'), simulated: !real, parent: 'cDAQ1', slot: 2, timing_family: 'cDAQ1', inputs: [], outputs: ch('ao'), capabilities: { input_ranges_v: null, output_ranges_v: [10], iepe: null, sample_rate_hz: { min: 0.02, max: 100000 } } }
	];
}

/**
 * The DT9837A scan the mock reports: a physical card, and the emulator when it is listed. Four
 * inputs and one output each, bound as `<device>/ai0` to `<device>/ai3` and `<device>/ao0`.
 */
function dt9837Devices(card: boolean, emulator: boolean): Dt9837Device[] {
	const dev = (id: string, serial: string, simulated: boolean): Dt9837Device => ({
		id,
		product: 'DT9837A',
		serial,
		simulated,
		parent: null,
		slot: null,
		timing_family: null,
		inputs: [0, 1, 2, 3].map((k) => ({ id: `${id}/ai${k}`, label: `ai${k}` })),
		outputs: [{ id: `${id}/ao0`, label: 'ao0' }],
		capabilities: { input_ranges_v: [1, 10], output_ranges_v: [10], iepe: true, sample_rate_hz: { min: 195.3125, max: 52734 } },
		experimental: false
	});
	return [...(card ? [dev('DT9837A-1', '1D2E3F4A', false)] : []), ...(emulator ? [dev('DT9837A-EMU', 'EMU0001', true)] : [])];
}

const LANXI_EMULATOR = '127.0.0.1:8090';

/**
 * The mock's network, asked only at the addresses added: a module at 192.168.1.20, a slower one
 * at 192.168.1.30, one another program has at 192.168.1.22 and the emulator. Nothing answers
 * anywhere else.
 */
function lanxiAt(address: string): LanxiDevice | null {
	const simulated = address === LANXI_EMULATOR;
	const serial = simulated ? '0' : { '192.168.1.20': '100123', '192.168.1.22': '100124', '192.168.1.30': '100130' }[address];
	if (serial === undefined) return null;
	return {
		id: address,
		product: simulated ? 'EMULATED' : '3050-B-040',
		serial,
		simulated,
		parent: null,
		slot: null,
		timing_family: null,
		inputs: [1, 2, 3, 4].map((k) => ({ id: `${address}/ai${k}`, label: `ai${k}` })),
		outputs: [],
		experimental: !simulated,
		firmware: simulated ? 'emulated' : '2.10.0.344',
		sample_rates_hz: [131072, 65536, 32768, 16384, 8192, 4096].slice(address === '192.168.1.30' ? 1 : 0),
		in_use: address === '192.168.1.22' ? 'RecorderRecording' : null
	};
}

/** The service's one form of an address: an IPv4 address, with its port where it is not 80. */
function lanxiAddress(text: unknown): string | null {
	const m = /^(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?$/.exec(typeof text === 'string' ? text.trim() : '');
	if (!m || m[1].split('.').some((n) => Number(n) > 255) || m[2] === '0' || Number(m[2] ?? 80) > 65535) return null;
	return m[2] === undefined || Number(m[2]) === 80 ? m[1] : `${m[1]}:${Number(m[2])}`;
}

/**
 * The rate a station programs for a request: NI's module ladder, or the request as asked on the
 * simulator and the DT9837A. The mock does not model the DT9837A's clock; the service reports
 * the rate the card programmed when the run arms.
 */
function stationRate(kind: StationKind, fs: number): number {
	return kind === 'ni' ? coerceRate(fs) : fs;
}

/** The input module's rate ladder: 51.2 kHz divided by 1 to 31. */
function coerceRate(fs: number): number {
	let best = 51200;
	for (let n = 1; n <= 31; n++) {
		const r = 51200 / n;
		if (Math.abs(r - fs) < Math.abs(best - fs)) best = r;
	}
	return best;
}

const fmt = (x: number, digits = 1) => `${x >= 0 ? '+' : ''}${x.toFixed(digits)}`;
const round = (x: number, digits: number) => Number(x.toFixed(digits));

function item(reason: ReportItem['reason'], message: string, where: Partial<ReportItem> = {}): ReportItem {
	return { reason, message, ...where };
}

function refuse(code: 'refused' | 'bad_request', reason: RefusalReason, message: string, detail?: Record<string, unknown>): never {
	throw new MockError(code, message, reason, detail);
}

// ---------------------------------------------------------------------------------------------
// The profile: anchors, power-law segments, rms, per-line bands

interface Resolved {
	/** [freq_hz, psd] per row, slopes resolved. */
	anchors: [number, number][];
	/** Each row's alarm and abort bands, the profile's where a row has none. */
	alarm: BandDb[];
	abort: BandDb[];
}

/** Check and normalize `random.subscribe` params, as the service does (PROTOCOL.md, "Live Data Subscriptions"). */
function subscribe(params: Record<string, unknown>): RandomSubscribeResult {
	const bad = (param: string, message: string): never => refuse('bad_request', 'bad_params', message, { param });
	const quantities = [...QUANTITIES];
	if (params.default !== undefined) {
		if (params.default !== true) bad('default', '"default" can only be true.');
		if (params.plots !== undefined || params.rate_hz !== undefined) bad('default', '"default" takes no other parameter.');
		return { default: true, rate_hz: 5, plots: null, quantities };
	}
	const rate = params.rate_hz === undefined ? 5 : params.rate_hz;
	if (typeof rate !== 'number' || !Number.isFinite(rate) || rate < 0.5 || rate > 10) bad('rate_hz', '"rate_hz" is a number from 0.5 to 10.');
	if (!Array.isArray(params.plots)) bad('plots', '"plots" is a list of plots.');
	const list = params.plots as unknown[];
	if (list.length > 64) bad('plots', 'At most 64 plots.');
	const seen = new Set<string>();
	const plots = list.map((raw, i): SubscribePlot => {
		const at = `plots[${i}]`;
		if (typeof raw !== 'object' || raw === null || Array.isArray(raw)) bad(at, `${at} is an object.`);
		const p = raw as Record<string, unknown>;
		if (typeof p.id !== 'string' || p.id.length < 1 || p.id.length > 64) bad(`${at}.id`, 'A plot id is 1 to 64 characters.');
		if (seen.has(p.id as string)) bad(`${at}.id`, `The plot id "${p.id}" is used twice.`);
		seen.add(p.id as string);
		if (!quantities.includes(p.quantity as (typeof QUANTITIES)[number])) bad(`${at}.quantity`, `"quantity" is one of ${quantities.join(', ')}.`);
		const quantity = p.quantity as SubscribePlot['quantity'];
		const out: SubscribePlot = { id: p.id as string, quantity, ...windowOf(quantity, p.window_s, (m) => bad(`${at}.window_s`, m)) };
		if (WITH_CHANNELS.has(quantity)) {
			const ch = p.channels ?? 'all';
			const ok = ch === 'all' || ch === 'control' || ch === 'limited' || (Array.isArray(ch) && ch.every((x) => Number.isInteger(x) && x >= 0) && new Set(ch).size === ch.length);
			if (!ok) bad(`${at}.channels`, '"channels" is a list of channel indexes, or "all", "control" or "limited".');
			out.channels = ch as SubscribePlot['channels'];
		} else if (p.channels !== undefined && p.channels !== null) bad(`${at}.channels`, `"channels" does not apply to ${quantity}.`);
		if (quantity === 'time') {
			const pts = p.points ?? 1024;
			if (typeof pts !== 'number' || !Number.isInteger(pts) || pts < 64 || pts > 8192) bad(`${at}.points`, '"points" is a whole number from 64 to 8192.');
			out.points = pts as number;
		} else if (p.points !== undefined && p.points !== null) bad(`${at}.points`, `"points" does not apply to ${quantity}.`);
		return out;
	});
	return { default: false, rate_hz: rate as number, plots, quantities };
}

/** What a scale multiplies the PSD by, 1 with none; a size the service refuses scales nothing. */
function psdFactor(scale: SpecScale | null | undefined): number {
	if (!scale || !scaleInRange(scale)) return 1;
	return scale.by === 'db' ? 10 ** (scale.value / 10) : scale.by === 'psd' ? scale.value : scale.value ** 2;
}

/** 0.001x to 4x on g RMS, the same said of the PSD and in dB. */
const SCALE_RANGE = { g_rms: [0.001, 4], psd: [1e-6, 16], db: [-60, 12] } as const;
const scaleInRange = ({ by, value }: SpecScale) => value >= SCALE_RANGE[by][0] && value <= SCALE_RANGE[by][1];

/** The profile as the run uses it: each anchor scaled, a slope row unchanged. */
function resolveProfile(config: RandomConfig, factor = psdFactor(config.profile.scale)): Resolved {
	const rows = config.profile.breakpoints;
	const alarmDefault = config.profile.alarm_db ?? [3, 3];
	const abortDefault = config.profile.abort_db ?? [6, 6];
	const anchors: [number, number][] = [];
	for (const row of rows) {
		if (row.psd_g2_hz !== undefined) anchors.push([row.freq_hz, row.psd_g2_hz * factor]);
		else {
			const [f0, p0] = anchors[anchors.length - 1];
			anchors.push([row.freq_hz, p0 * (row.freq_hz / f0) ** ((row.slope_db_oct ?? 0) / (10 * Math.log10(2)))]);
		}
	}
	return {
		anchors,
		alarm: rows.map((r) => r.alarm_db ?? alarmDefault),
		abort: rows.map((r) => r.abort_db ?? abortDefault)
	};
}

/** The band of the segment a line sits in: its lower row's own, else the profile's. */
function bandAt(resolved: Resolved, bands: BandDb[], f: number): BandDb {
	let i = 0;
	while (i + 1 < resolved.anchors.length && resolved.anchors[i + 1][0] <= f) i++;
	return bands[Math.min(i, Math.max(0, resolved.anchors.length - 2))] ?? bands[0];
}

/** Velocity (in/s) and displacement (mil) rms of an acceleration PSD, integrated on a log grid. */
function kinematics(spec: Breakpoints): { velocity: number; displacement: number } {
	const f0 = spec[0][0];
	const f1 = spec[spec.length - 1][0];
	const n = 4000;
	let v = 0;
	let d = 0;
	for (let i = 0; i < n; i++) {
		const fa = f0 * (f1 / f0) ** (i / n);
		const fb = f0 * (f1 / f0) ** ((i + 1) / n);
		const f = Math.sqrt(fa * fb);
		const g = specAt(spec, f) * (fb - fa);
		const w = 2 * Math.PI * f;
		v += (g * G_IN_PER_S2 ** 2) / w ** 2;
		d += (g * G_IN_PER_S2 ** 2) / w ** 4;
	}
	return { velocity: Math.sqrt(v), displacement: Math.sqrt(d) * 1000 };
}

function plantT2(f: number): number {
	return PLANT.reduce((acc, [fn, q]) => acc + sdofT2(f, fn, q), 0) / PLANT.length;
}

// ---------------------------------------------------------------------------------------------
// Validation (the item reasons of PROTOCOL.md, "Refusals")

/** The simulator's models for the multiple-drive modules, with the table size each plays (the service's `sim_model_list`). */
export const SIM_MODELS: SimModels = {
	shock_plant: [
		{ name: 'shock-linear-4x4', inputs: 4, drives: 4 },
		{ name: 'shock-jointed-4x4-moderate', inputs: 4, drives: 4 },
		{ name: 'shock-jointed-4x4-severe', inputs: 4, drives: 4 },
		{ name: 'shock-jointed-6x3', inputs: 6, drives: 3 }
	],
	sine_structure: MOCK_STRUCTURES.map((name) => {
		const [inputs, drives] = structureSize(name);
		return { name, inputs, drives };
	}),
	twr_structure: [
		{ name: 'twr-linear-4x4', inputs: 4, drives: 4 },
		{ name: 'twr-softening-4x4-mild', inputs: 4, drives: 4 },
		{ name: 'twr-softening-4x4-moderate', inputs: 4, drives: 4 },
		{ name: 'twr-tall-6x3', inputs: 6, drives: 3 },
		{ name: 'twr-wide-3x6', inputs: 3, drives: 6 },
		{ name: 'twr-base-article-5x4', inputs: 5, drives: 4 },
		{ name: 'twr-near-singular-4x4', inputs: 4, drives: 4 },
		{ name: 'twr-linear-24x12', inputs: 24, drives: 12 }
	]
};

/**
 * Read `simulator` from `station.select`, as the service's `SimModels::from_params`: absent or
 * null members are "sized to the table"; a name the simulator does not have is refused.
 */
function simModelsOf(v: unknown): SimulatorChoice {
	const none: SimulatorChoice = { shock_plant: null, sine_structure: null };
	if (v === undefined || v === null) return none;
	if (typeof v !== 'object' || Array.isArray(v)) refuse('bad_request', 'bad_params', '"simulator" is an object of model names.', { param: 'simulator' });
	const m = v as Record<string, unknown>;
	const extra = Object.keys(m).find((k) => k !== 'shock_plant' && k !== 'sine_structure' && k !== 'twr_structure');
	if (extra) refuse('bad_request', 'bad_params', `"simulator" has no member "${extra}".`, { param: 'simulator' });
	const name = (key: keyof SimModels): string | null => {
		const n = m[key];
		if (n === undefined || n === null) return null;
		const known = (SIM_MODELS[key] ?? []).map((x) => x.name);
		if (typeof n !== 'string') refuse('bad_request', 'bad_params', "A model is named by its text, or null for the table's size.", { param: `simulator.${key}` });
		if (!known.includes(n)) refuse('bad_request', 'bad_params', `The simulator has no model "${n}"; it has ${known.join(', ')}.`, { param: `simulator.${key}` });
		return n;
	};
	const twr = name('twr_structure');
	// The service names MIMO TWR's structure only when it is set.
	return { shock_plant: name('shock_plant'), sine_structure: name('sine_structure'), ...(twr ? { twr_structure: twr } : {}) };
}

export interface Selection {
	kind: StationKind;
	devices: string[];
	/** A physical LAN-XI module was selected with the operator's acknowledgment that it is experimental. */
	acknowledged?: boolean;
	/** How several LAN-XI modules keep time. */
	ptp?: PtpChoice;
}

/** The channel table's unit vocabulary (PROTOCOL.md, "Channel Table"): every name all three sides read as one quantity. */
export const UNIT_VOCABULARY = [
	'g', 'in/s**2', 'm/s**2', 'mm/s**2', 'in/s', 'm/s', 'mm/s', 'mil', 'in', 'm', 'mm', 'lbf', 'N', 'kN', 'psi', 'Pa', 'kPa', 'MPa', 'V', 'mV',
	'strain', 'microstrain', 'm/m', 'degC', 'degF', 'K', 'degR', 'in/s^2', 'm/s^2'
];

const hasAbort = (r: ChannelRow) => r.abort.accel_g !== null || r.abort.velocity_ips !== null || r.abort.displacement_mil !== null;

/** The row whose shape `channels.set` refuses `bad_params`, by the parameter it names; null when every row is well formed. */
/** The words refusing a negative sensitivity on an enabled row: the row, the column and the value. */
export function negativeSensitivity(index: number, value: number): string {
	return `channel ${index}'s sensitivity_mv_per_eu is ${value}, which is negative; a sensitivity is never negative on an enabled row, and a channel read inverted says so in its polarity column`;
}

export function badRowParam(rows: ChannelRow[]): string | null {
	for (const [i, r] of rows.entries()) {
		if (!Number.isInteger(r.index) || r.index < 0) return `channels[${i}].index`;
		if (typeof r.units !== 'string' || r.units === '') return `channels[${i}].units`;
	}
	return null;
}

export function validateTable(rows: ChannelRow[], selection: Selection, scan: NiDevice[]): ValidationReport {
	const errors: ReportItem[] = [];
	const warnings: ReportItem[] = [];
	const seen = new Set<number>();
	let anyEnabled = false;
	let control = 0;
	let reference = 0;
	for (const r of rows) {
		if (seen.has(r.index)) errors.push(item('duplicate_index', `duplicate channel index ${r.index}`, { channel: r.index }));
		seen.add(r.index);
		if (r.role === 'control') control++;
		if (r.role === 'reference') reference++;
		if (r.enabled) {
			anyEnabled = true;
			if (r.sensitivity_mv_per_eu < 0) errors.push(item('negative_sensitivity', negativeSensitivity(r.index, r.sensitivity_mv_per_eu), { channel: r.index }));
			if (r.role === 'drive') {
				warnings.push(item('drive_channel_present', `channel ${r.index} is a drive output; a hardware station checks Range x Sensitivity at arming`, { channel: r.index }));
			} else {
				if (r.sensitivity_mv_per_eu === 0) errors.push(item('zero_sensitivity', `channel ${r.index} has zero sensitivity`, { channel: r.index }));
				if (!(r.range_max > 0)) errors.push(item('non_positive_range', `channel ${r.index} has non-positive range`, { channel: r.index }));
			}
		}
		if (!UNIT_VOCABULARY.includes(r.units)) {
			warnings.push(item('unit_unknown', `channel ${r.index}'s unit is not one the program knows the quantity of; it runs in it as written`, { channel: r.index }));
		}
		if (r.enabled && r.role === 'drive' && r.units !== 'V') {
			warnings.push(item('drive_not_in_volts', `channel ${r.index} is a drive whose unit is not V; a drive is written in volts`, { channel: r.index }));
		}
		if (hasAbort(r) && r.units !== 'g') {
			warnings.push(item('abort_not_in_g', `channel ${r.index} has an abort limit and its unit is not g; the abort limits read it as g`, { channel: r.index }));
		}
		if (r.interface === 'single_ended' && r.iepe_bias_v !== null) {
			warnings.push(item('bias_on_single_ended', `channel ${r.index} is single-ended but has an IEPE bias set (ignored)`, { channel: r.index }));
		}
	}
	if (!anyEnabled) errors.push(item('no_channel_enabled', 'no channels are enabled', { channel: null }));
	const groups = [...new Set(rows.flatMap((r) => (r.control_group === null ? [] : [r.control_group])))].sort((a, b) => a - b);
	for (let g = 0; g < groups.length; g++) {
		if (groups[g] !== g) {
			errors.push(item('control_group_gap', `control-group ids are not contiguous (missing group ${g})`, { channel: null }));
			break;
		}
	}
	if (reference > 0 && control === 0) {
		errors.push(item('reference_without_control', 'reference channels exist but no control channel closes the loop', { channel: null }));
	}
	if (selection.kind !== 'sim') {
		const used = new Map<string, number>();
		const on = { ni: 'NI hardware', dt9837: 'the DT9837A', lanxi: 'the LAN-XI modules' }[selection.kind];
		for (const r of rows.filter((x) => x.enabled)) {
			const where = { channel: r.index };
			if (!r.physical) {
				errors.push(item('channel_unbound', `channel ${r.index} is not bound to a physical channel; on ${on} every enabled channel must be bound to one`, where));
				continue;
			}
			const key = `${r.physical.device}/${r.physical.channel}`;
			const device = scan.find((d) => d.id === r.physical?.device && selection.devices.includes(d.id));
			const isInput = device?.inputs.some((c) => c.id === r.physical?.channel) ?? false;
			const isOutput = device?.outputs.some((c) => c.id === r.physical?.channel) ?? false;
			if (!isInput && !isOutput) {
				errors.push(item('physical_channel_unknown', `channel ${r.index} is bound to ${key}, which the selected devices do not have`, where));
			} else if ((r.role === 'drive') !== isOutput) {
				errors.push(
					item('physical_channel_wrong_direction', `channel ${r.index} is ${r.role === 'drive' ? 'a drive output' : 'an input'} bound to ${key}, which is ${isOutput ? 'an output' : 'an input'}`, where)
				);
			}
			const other = used.get(key);
			if (other !== undefined) {
				errors.push(item('physical_channel_shared', `channel ${r.index} is bound to ${key}, which channel ${other} already uses; channels are never shared`, where));
			} else used.set(key, r.index);
		}
	}
	return { errors, warnings };
}

interface Checked {
	errors: ReportItem[];
	warnings: ReportItem[];
	derived: Derived | null;
}

function gridFor(config: RandomConfig, band: [number, number], fs: number, actual: boolean): Grid {
	const { n_pts, n_avg } = config.acquisition;
	const df = fs / n_pts;
	let lines = 0;
	for (let k = 1; k * df <= fs / 2; k++) if (k * df >= band[0] && k * df <= band[1]) lines++;
	return { fs_hz: round(fs, 4), n_pts, df_hz: round(df, 6), lines, loop_s: round((n_avg * n_pts) / fs, 4), actual };
}

function checkConfig(config: RandomConfig, rows: ChannelRow[]): Checked {
	const errors: ReportItem[] = [];
	const warnings: ReportItem[] = [];
	const range = (field: string, value: number | null | undefined, ok: (v: number) => boolean, text: string) => {
		if (value !== undefined && value !== null && !ok(value)) errors.push(item('out_of_range', `${field} is ${value}; ${text}`, { field }));
	};

	// profile
	const bp = config.profile.breakpoints ?? [];
	if (bp.length === 0) errors.push(item('profile_empty', 'breakpoint table is empty', { field: 'profile.breakpoints' }));
	bp.forEach((row, i) => {
		const anchor = row.psd_g2_hz !== undefined;
		const slope = row.slope_db_oct !== undefined;
		if (anchor === slope) errors.push(item('row_level_ambiguous', `row ${i}: give a PSD or a slope, not ${anchor ? 'both' : 'neither'}`, { row: i }));
		if (i === 0 && !anchor) errors.push(item('first_row_not_anchor', 'first breakpoint row must be a PSD anchor, not a slope', { row: 0 }));
		if (!(row.freq_hz > 0)) errors.push(item('frequency_not_positive', `row ${i}: frequency ${row.freq_hz} Hz must be strictly positive`, { row: i }));
		if (i > 0 && !(row.freq_hz > bp[i - 1].freq_hz)) {
			errors.push(item('frequency_not_ascending', `row ${i}: frequency ${row.freq_hz} Hz is not strictly greater than the previous row`, { row: i }));
		}
		if (anchor && (row.psd_g2_hz as number) < 0) errors.push(item('psd_negative', `row ${i}: PSD anchor ${row.psd_g2_hz} g²/Hz must not be negative`, { row: i }));
		if (anchor && row.psd_g2_hz === 0) errors.push(item('psd_zero', `row ${i}: an anchor of 0 g2/Hz gives the loop nothing to control to`, { row: i }));
		for (const [name, band] of [['alarm_db', row.alarm_db], ['abort_db', row.abort_db]] as const) {
			if (band && band[0] === 0 && band[1] === 0) errors.push(item('band_zero', `row ${i}: ${name} is [0, 0]: every line is outside it on every loop`, { row: i }));
		}
		const alarm = row.alarm_db ?? config.profile.alarm_db ?? [3, 3];
		const abort = row.abort_db ?? config.profile.abort_db ?? [6, 6];
		if (alarm[0] > abort[0] || alarm[1] > abort[1]) {
			warnings.push(item('alarm_wider_than_abort', `row ${i}: alarm band is wider than the abort band (alarm should trip first)`, { row: i }));
		}
	});

	for (const [field, band] of [['profile.alarm_db', config.profile.alarm_db], ['profile.abort_db', config.profile.abort_db]] as const) {
		if (band && band[0] === 0 && band[1] === 0) errors.push(item('band_zero', `${field} is [0, 0]: every line is outside it on every loop`, { field }));
	}

	const scaled = config.profile.scale;
	if (scaled && !scaleInRange(scaled)) {
		const [lo, hi] = SCALE_RANGE[scaled.by];
		errors.push(item('out_of_range', `profile.scale.value is ${scaled.value}; it runs from ${lo} to ${hi}${scaled.by === 'db' ? ' dB' : ' times'}`, { field: 'profile.scale.value' }));
	}

	// schedule
	const levels = config.schedule.levels ?? [];
	if (levels.length === 0) errors.push(item('levels_empty', 'the level schedule is empty', { field: 'schedule.levels' }));
	for (let i = 1; i < levels.length; i++) {
		if (levels[i].db < levels[i - 1].db) {
			errors.push(item('levels_not_ascending', `level ${i} (${levels[i].db} dB) is below the level before it`, { field: `schedule.levels.${i}` }));
		}
	}
	levels.slice(0, -1).forEach((l, i) => {
		if (l.dwell_s === undefined) errors.push(item('dwell_missing', `level ${i} (${l.db} dB) has no dwell_s; every level but the last needs one`, { field: `schedule.levels.${i}` }));
	});
	const lastLevel = levels.length - 1;
	if (lastLevel > 0 && levels[lastLevel].dwell_s !== undefined && levels[lastLevel].dwell_s !== null) {
		warnings.push(item('last_dwell_ignored', `level ${lastLevel} (${levels[lastLevel].db} dB) is full level, which is held for full_level_s; its dwell_s is not used`, { field: `schedule.levels.${lastLevel}.dwell_s` }));
	}
	const readable = bp.length > 0 && bp[0].psd_g2_hz !== undefined && levels.length > 0;
	const above = readable ? aboveSpecOf(config) : undefined;
	const scale = readable ? appliedScale(config) : undefined;
	if (scale && scale.db > 0) warnings.push(item('scale_above_spec', `${scale.message}${scale.by === 'db' ? ` Did you mean -${scale.value} dB?` : ''}`, { field: 'profile.scale.value' }));
	if (above) {
		const full = round(specRms(resolveProfile(config).anchors), 3);
		levels.forEach((l, i) => {
			if (l.db <= 0) return;
			const g = round(full * 10 ** (l.db / 20), 3);
			warnings.push(item('level_above_spec', `+${l.db} dB is above the test spec${scale ? ' as scaled' : ''}: ${g} g RMS, where the spec is ${full} g RMS. Did you mean -${l.db} dB?`, { field: `schedule.levels.${i}.db` }));
		});
	}
	if (config.schedule.mode === 'auto') {
		range('schedule.full_level_s', config.schedule.full_level_s, (v) => v > 0, 'an auto schedule holds full level for some time: it runs from above 0 to 86400 s');
	} else if (config.schedule.full_level_s === 0) {
		warnings.push(item('no_time_at_full_level', 'full_level_s is 0: if the ladder is handed to auto, the run ends as soon as it is at full level', { field: 'schedule.full_level_s' }));
	}

	// control
	const c = withDefaults(config.control);
	range('control.damping', c.damping, (v) => v >= 0 && v <= 10, 'it runs from 0 to 10');
	range('control.coherence_floor', c.coherence_floor, (v) => v >= 0 && v <= 1, 'it runs from 0 to 1');
	range('control.trust_coherence', c.trust_coherence, (v) => v >= 0 && v <= 1, 'it must be from 0 to 1');
	range('control.trust_h_floor_frac', c.trust_h_floor_frac, (v) => v >= 0 && v < 1, 'it must be from 0 up to (not including) 1');
	if (c.trust_h_floor_frac >= 0.5 && c.trust_h_floor_frac < 1)
		warnings.push(item('trust_floor_holds_band', `control.trust_h_floor_frac is ${c.trust_h_floor_frac}: the trust gate leaves uncorrected every line whose identified gain is under that fraction of the in-band peak, which on a resonant article is most of the band, and those lines can drift over the reference as well as under it`, { field: 'control.trust_h_floor_frac' }));
	range('control.drive_ceiling_vrms', c.drive_ceiling_vrms, (v) => v > 0, 'it must be above 0');
	range('control.drive_abort_vrms', c.drive_abort_vrms, (v) => v > 0, 'it must be above 0, or null for none');
	range('control.max_loops_out', c.max_loops_out, (v) => Number.isInteger(v) && v >= 1, 'it must be a whole number of at least 1');
	range('control.max_lines_out', c.max_lines_out, (v) => Number.isInteger(v) && v >= 0, 'it must be a whole number of at least 0');
	if (c.max_lines_out === 0) warnings.push(item('max_lines_out_zero', 'max_lines_out is 0: the envelope abort trips at 1 line outside the abort band, as if it were 1', { field: 'control.max_lines_out' }));
	if (c.drive_abort_vrms !== null && c.drive_abort_vrms > 0 && c.drive_ceiling_vrms > 0 && c.drive_abort_vrms > c.drive_ceiling_vrms) {
		warnings.push(item('abort_above_ceiling', `the drive abort, ${c.drive_abort_vrms} V rms, is above the drive ceiling, ${c.drive_ceiling_vrms} V rms, which holds the drive at or below it: the drive abort can never fire`, { field: 'control.drive_abort_vrms' }));
	}
	range('control.control_dof', c.control_dof, (v) => v >= 2, 'it must be at least 2');
	range('control.max_sigma', c.max_sigma, (v) => v >= 1, 'it must be at least 1, or null for no clip');
	range('control.pretest.averages', c.pretest.averages, (v) => Number.isInteger(v) && v >= 1, 'it must be a whole number of at least 1');
	range('control.pretest.level_db', c.pretest.level_db, (v) => v >= -60 && v <= 0, 'it runs from -60 to 0 dB');
	range('control.pretest.start_vrms', c.pretest.start_vrms, (v) => v > 0, 'it must be above 0');
	if (c.pretest.max_vrms !== null && c.pretest.max_vrms > 0)
		range(
			'control.pretest.start_vrms',
			c.pretest.start_vrms,
			(v) => v <= 0 || v <= (c.pretest.max_vrms as number),
			config.control?.pretest?.start_vrms === undefined || config.control?.pretest?.start_vrms === null
				? `that is the default start, as start_vrms was not given, and it must not exceed the largest identification drive, ${c.pretest.max_vrms} V rms (max_vrms): give a start_vrms at or below it`
				: `it must not exceed the largest identification drive, ${c.pretest.max_vrms} V rms`
		);
	if (c.drive_abort_vrms != null && c.drive_abort_vrms > 0 && c.pretest.start_vrms > 0 && c.drive_abort_vrms <= c.pretest.start_vrms)
		warnings.push(item('drive_abort_under_start', `control.drive_abort_vrms, ${c.drive_abort_vrms} V rms, is at or under the identification's start drive, control.pretest.start_vrms, ${c.pretest.start_vrms} V rms: the identification aborts if its level search reaches the abort`, { field: 'control.drive_abort_vrms' }));
	for (const key of ['soft_start_db', 'soft_start_relax_db', 'level_ramp_s', 'shutdown_ramp_s'] as const) {
		range(`control.${key}`, c[key], (v) => v >= 0, 'it must not be negative');
	}
	const controlRows = rows.filter((r) => r.enabled && r.role === 'control');
	if (controlRows.length === 0) errors.push(item('no_control_channel', 'the channel table has no enabled control channel', { field: 'control' }));
	for (const w of c.weights) {
		if (!controlRows.some((r) => r.index === w.channel)) {
			errors.push(item('weight_unknown_channel', `a weight names channel ${w.channel}, which is not an enabled control channel`, { channel: w.channel }));
		}
	}
	c.weights.forEach((w, i) => {
		if (w.weight < 0) errors.push(item('weight_negative', `the weight of channel ${w.channel} is ${w.weight}; a weight is 0 or above`, { field: `control.weights[${i}].weight` }));
	});
	const weightSum = controlRows.reduce((s, r) => s + (c.weights.find((w) => w.channel === r.index)?.weight ?? 1), 0);
	if (controlRows.length > 0 && !(weightSum > 0)) errors.push(item('weights_sum_not_positive', 'the control weights sum to zero or less', { field: 'control.weights' }));

	// limits
	(config.limits ?? []).forEach((lim, i) => {
		if (controlRows.some((r) => r.index === lim.channel)) {
			errors.push(item('limit_on_control_channel', `limit ${i} names channel ${lim.channel}, which is a control channel; a limit channel is another enabled input`, { channel: lim.channel }));
		} else if (!rows.some((r) => r.enabled && r.role !== 'drive' && r.index === lim.channel)) {
			errors.push(item('limit_unknown_channel', `limit ${i} names channel ${lim.channel}, which is not an enabled input`, { channel: lim.channel }));
		}
		for (let k = 1; k < lim.rows.length; k++) {
			if (!(lim.rows[k].freq_hz > lim.rows[k - 1].freq_hz)) {
				errors.push(item('limit_rows_not_ascending', `limit ${i}: row ${k} is not above the row before`, { field: `limits.${i}.rows.${k}` }));
				break;
			}
		}
	});

	// acquisition
	const { fs_hz, n_pts } = config.acquisition;
	if (!(n_pts > 0 && (n_pts & (n_pts - 1)) === 0)) errors.push(item('n_pts_not_power_of_two', `n_pts ${n_pts} is not a power of two`, { field: 'acquisition.n_pts' }));
	if (errors.length > 0) return { errors, warnings, derived: null };

	const band: [number, number] = [bp[0].freq_hz, bp[bp.length - 1].freq_hz];
	const top = fs_hz / 2.56;
	if (band[1] > top) {
		errors.push(
			item('band_above_grid', `the profile reaches ${band[1]} Hz but the grid at ${fs_hz} Hz resolves only to ${top.toFixed(1)} Hz; raise fs_hz or lower the top breakpoint`, {
				field: 'acquisition.fs_hz'
			})
		);
	}
	const grid = gridFor(config, band, fs_hz, false);
	if (grid.lines < MIN_LINES) {
		errors.push(item('too_few_lines', `${grid.lines} lines fall in ${band[0]} to ${band[1]} Hz at ${grid.df_hz} Hz spacing; at least ${MIN_LINES} are needed`, { field: 'acquisition.n_pts' }));
	}
	if (errors.length > 0) return { errors, warnings, derived: null };

	const spec = resolveProfile(config).anchors;
	const k = kinematics(spec);
	return {
		errors,
		warnings,
		derived: {
			grms_g: round(specRms(spec), 3),
			velocity_rms_ips: round(k.velocity, 3),
			displacement_rms_mil: round(k.displacement, 2),
			band_hz: band,
			grid,
			control_channels: controlRows.map((r) => r.index),
			...(scale ? { scale } : {}),
			...(above ? { above_spec: above } : {})
		}
	};
}

/** The scale on the test spec with the spec before and after it, as the service answers it. */
function appliedScale(config: RandomConfig): AppliedScale | undefined {
	const scale = config.profile.scale;
	if (!scale || psdFactor(scale) === 1) return undefined;
	const [before, after] = [resolveProfile(config, 1).anchors, resolveProfile(config).anchors];
	const db = round(10 * Math.log10(psdFactor(scale)), 3);
	const [spec_grms_g, grms_g] = [round(specRms(before), 3), round(specRms(after), 3)];
	const signed = `${db > 0 ? '+' : ''}${round(db, 2)} dB`;
	const how = scale.by === 'db' ? signed : `${scale.value}x on ${scale.by === 'psd' ? 'PSD' : 'g RMS'} (${signed})`;
	return {
		by: scale.by,
		value: scale.value,
		db,
		spec_grms_g,
		grms_g,
		rows: before.map(([freq_hz, spec_g2_hz], i) => ({ freq_hz, spec_g2_hz, g2_hz: after[i][1] })),
		message: `Scaled ${how}: ${grms_g} g RMS, where the test spec is ${spec_grms_g} g RMS.`
	};
}

/** How far the run's highest level goes over the test spec, as the service answers it. */
function aboveSpecOf(config: RandomConfig): AboveSpec | undefined {
	const top = Math.max(...config.schedule.levels.map((l) => l.db));
	const scaleDb = 10 * Math.log10(psdFactor(config.profile.scale));
	const total = round(top + scaleDb, 3);
	if (!(total > 0 || top > 0)) return undefined;
	// Under the spec as entered, a level over 0 dB is still over the spec as scaled.
	const [db, spec] = total > 0 ? [total, resolveProfile(config, 1)] : [top, resolveProfile(config)];
	const spec_grms_g = round(specRms(spec.anchors), 3);
	const grms_g = round(specRms(spec.anchors) * 10 ** (db / 20), 3);
	const wrong = top > 0 ? top : config.profile.scale?.by === 'db' ? config.profile.scale.value : null;
	return {
		db,
		spec_grms_g,
		grms_g,
		message: `This run goes to ${grms_g} g RMS, ${round(db, 2)} dB above the test spec${total > 0 ? '' : ' as scaled'} of ${spec_grms_g} g RMS.`,
		...(wrong !== null ? { question: `Did you mean -${wrong} dB?` } : {})
	};
}

/** The profile on the requested grid at 0 dB, each row's own bands applied, stepped. */
function referenceViews(config: RandomConfig, derived: Derived): SpectrumView[] {
	const resolved = resolveProfile(config);
	const [lo, hi] = derived.band_hz;
	const { fs_hz, n_pts } = derived.grid;
	const df = fs_hz / n_pts;
	const freqs: number[] = [];
	for (let k = 1; k * df <= fs_hz / 2; k++) if (k * df >= lo && k * df <= hi) freqs.push(k * df);
	const f = Float64Array.from(freqs);
	const edges = binEdges(f);
	const ref = Float64Array.from(freqs, (x) => specAt(resolved.anchors, x));
	const band = (bands: BandDb[], high: boolean) =>
		Float64Array.from(freqs, (x, i) => {
			const b = bandAt(resolved, bands, x);
			return ref[i] * 10 ** ((high ? b[1] : -b[0]) / 10);
		});
	const stepped = (name: string, role: SpectrumView['series'][number]['role'], y: Float64Array) => ({
		name,
		role,
		x: f.slice(),
		y,
		shape: 'steps' as const,
		edges: edges.slice()
	});
	return [
		{
			view: 'spectrum',
			title: 'Reference',
			x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
			y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' },
			series: [
				stepped('Reference', 'reference', ref),
				stepped('Alarm high', 'tolerance', band(resolved.alarm, true)),
				stepped('Alarm low', 'tolerance', band(resolved.alarm, false)),
				stepped('Abort high', 'abort', band(resolved.abort, true)),
				stepped('Abort low', 'abort', band(resolved.abort, false))
			],
			link: 'frequency'
		}
	];
}

// ---------------------------------------------------------------------------------------------
// One Random run

interface Lines {
	f: Float64Array;
	edges: Float64Array;
	/** Reference at 0 dB, and each line's bands in dB. */
	ref: Float64Array;
	alarm: BandDb[];
	abort: BandDb[];
}

interface RandomRun {
	id: string;
	config: RandomConfig;
	ctl: Control;
	derived: Derived;
	aboveSpecConfirmed?: boolean;
	state: RandomRunState;
	phase: RandomPhase;
	mode: LadderMode;
	station: StationRef;
	source: DataSource;
	stationClass: StationClass;
	grid: Grid;
	clock: ClockDomain | null;
	feasibility: FeasibilityVerdict | null;
	end: { outcome: RandomOutcome; message: string; at_s: number | null; level_db: number | null; trip: Trip | null } | null;
	lines: Lines | null;
	/** Run seconds since start, and in the present phase. */
	t: number | null;
	phaseT: number;
	engagedT: number;
	/** The level the loop runs at now, the commanded level it walks to, and the walk rate (dB/s). */
	level: number;
	target: number;
	rate: number;
	levelIndex: number;
	atLevelT: number;
	stopOutcome: RandomOutcome;
	/** The level the controlled stop began at; the end reports it, not the ramp's floor. */
	stopFrom: number | null;
	/** The client that stopped or aborted the run, named in the log and the end message. */
	endedBy: string | null;
	loops: number;
	loopAcc: number;
	coherence: number;
	overload: Set<number>;
	/** What the identification predicts of the test, once it is done. */
	review?: IdentificationReview;
	alarmLines: number;
	abortLines: number;
	worstAlarmDb: number;
	controlPsd: Float64Array | null;
	/** The limited channel holding each line down (0 where none does), and how far it is from its limit, dB. */
	held?: { channel: Int32Array; db: Float64Array };
	drivePsd: Float64Array | null;
	controlRms: number | null;
	driveRms: number | null;
	channelRms: Map<number, number>;
	timer: ReturnType<typeof setInterval> | null;
	/** The run's record, from arm on. */
	record: RunRecordRef | null;
}

/** A run folder's name: the time it armed in UTC, the test and the run's id. */
export function runFolderName(at: Date, runId: string, test = 'random'): string {
	const p = (n: number) => String(n).padStart(2, '0');
	const stamp = `${at.getUTCFullYear()}${p(at.getUTCMonth() + 1)}${p(at.getUTCDate())}-${p(at.getUTCHours())}${p(at.getUTCMinutes())}${p(at.getUTCSeconds())}`;
	return `${stamp}_${test}_${runId}`;
}

const LIVE_STATES: RandomRunState[] = ['armed', 'running', 'review', 'stopping'];
const DRIVING: RandomPhase[] = ['engaged', 'full_level'];

/** The mock control service, and a way to change the station's seat setting while it serves. */
export interface ControlMock extends MockServer {
	/** The setting changes (`undefined`: the setting file is removed): every connection is sent `session.changed`. */
	setAgentSeat(seat: AgentSeatState | undefined): void;
	/** An agent client holding the seat gives it back, as at the end of a `run` scope: to the person who handed it off if connected, else to nobody. */
	returnSeat(): void;
	/** How many `session.claim`s came in while an agent held the seat (each one a take-back). */
	claimsWhileAgent(): number;
}

export function createControlServer(options: ControlServerOptions = {}): ControlMock {
	const speed = options.speed ?? 1;
	const timeoutS = options.timeoutS ?? TIMEOUT_S;
	const niReal = options.niReal ?? false;
	const niInstalled = options.niInstalled ?? true;
	const simInputs = options.simInputs ?? SIM_INPUTS;
	const simOutputs = options.simOutputs ?? SIM_OUTPUTS;
	const connections = new Set<MockConnection>();
	const names = new Map<MockConnection, string>();
	/** Each subscribed connection's plots, rate and when it was last sent a frame (ms). */
	const subs = new Map<MockConnection, { rate: number; plots: SubscribePlot[]; last: number }>();
	let clients = 0;

	// ---- sim.* --------------------------------------------------------------------------------
	let simState: RunState = 'idle';
	let simRun: SimRun | null = null;
	let lastSimId: string | null = null;
	let simCount = 0;
	const f = frequencyLines();

	function broadcast(topic: string, data: Record<string, unknown>) {
		for (const c of connections) c.emit(topic, data);
	}

	/** Controllers start low and step up: -6 dB, then +3 dB every 1.5 s to the target. */
	function currentLevel(r: SimRun): number {
		const steps = Math.floor(r.elapsed / 1.5);
		return Math.min(r.targetDb, r.targetDb - 6 + 3 * steps);
	}

	function frame(r: SimRun, final: RunState, abortNote?: string) {
		const level = currentLevel(r);
		const spec = scaleSpec(r.profile.spec, level);
		const next = rng(hashSeed(r.id, r.frames));
		const scatterDb = 1.1 / Math.sqrt(1 + r.frames / 3) + 0.35;
		const growth = r.profile.growsAt !== undefined ? Math.max(0, r.elapsed - r.profile.growsAt) * 1.5 : 0;
		const control = new Float64Array(f.length);
		let out = 0;
		let peakDev = 0;
		let peakF = f[0];
		// The abort test uses the estimate without its scatter, as a controller's averaged one would.
		let trendPeak = 0;
		let trendF = f[0];
		for (let i = 0; i < f.length; i++) {
			const ripple = 0.35 * Math.sin(Math.log(f[i]) * 6.1 + r.frames * 0.05);
			const bump = growth * Math.exp(-(((Math.log(f[i]) - Math.log(420)) / 0.05) ** 2));
			const trend = ripple + bump;
			const dev = trend + scatterDb * gauss(next);
			if (Math.abs(trend) > Math.abs(trendPeak)) {
				trendPeak = trend;
				trendF = f[i];
			}
			control[i] = specAt(spec, f[i]) * 10 ** (dev / 10);
			if (Math.abs(dev) > TOLERANCE_DB) out++;
			if (Math.abs(dev) > Math.abs(peakDev)) {
				peakDev = dev;
				peakF = f[i];
			}
		}
		const controlRms = rms(f, control);
		const refRms = specRms(spec);
		const errDb = 20 * Math.log10(controlRms / refRms);
		const band = (d: number) => breakpointArrays(scaleSpec(spec, d));

		const spectrum: SpectrumView = {
			view: 'spectrum',
			title: 'Control Against Reference',
			x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
			y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' },
			series: [
				{ name: 'Control', role: 'measured', x: f.slice(), y: control, shape: 'steps', edges: binEdges(f) },
				{ name: 'Reference', role: 'reference', ...breakpointArrays(spec) },
				{ name: `+${TOLERANCE_DB} dB Tolerance`, role: 'tolerance', ...band(TOLERANCE_DB) },
				{ name: `-${TOLERANCE_DB} dB Tolerance`, role: 'tolerance', ...band(-TOLERANCE_DB) },
				{ name: `+${ABORT_DB} dB Abort`, role: 'abort', ...band(ABORT_DB) },
				{ name: `-${ABORT_DB} dB Abort`, role: 'abort', ...band(-ABORT_DB) }
			],
			link: 'live-frequency'
		};
		const rows: ReadingRow[] = [
			{ label: 'Control rms', value: Number(controlRms.toFixed(2)), unit: 'g', status: Math.abs(errDb) <= 1 ? 'pass' : Math.abs(errDb) <= 3 ? 'warn' : 'fail' },
			{ label: 'Reference rms', value: Number(refRms.toFixed(2)), unit: 'g', status: 'info' },
			{ label: 'Control error', value: `${errDb >= 0 ? '+' : ''}${errDb.toFixed(2)}`, unit: 'dB', status: Math.abs(errDb) <= 1 ? 'pass' : 'warn' },
			{ label: 'Level', value: `${level >= 0 ? '+' : ''}${level.toFixed(1)} of ${r.targetDb >= 0 ? '+' : ''}${r.targetDb.toFixed(1)}`, unit: 'dB', status: level < r.targetDb ? 'info' : 'pass' },
			{ label: 'Lines out of tolerance', value: out, unit: null, status: out === 0 ? 'pass' : out < 12 ? 'warn' : 'fail' },
			{
				label: 'Largest deviation',
				value: `${peakDev >= 0 ? '+' : ''}${peakDev.toFixed(1)} dB at ${peakF} Hz`,
				unit: null,
				status: Math.abs(peakDev) <= TOLERANCE_DB ? 'pass' : Math.abs(peakDev) <= ABORT_DB ? 'warn' : 'fail'
			},
			{ label: 'Drive rms', value: Number((0.42 * 10 ** (level / 20) * (1 + 0.02 * gauss(next))).toFixed(3)), unit: 'V', status: 'info' }
		];
		if (abortNote) rows.unshift({ label: 'Abort', value: abortNote, unit: null, status: 'fail' });
		return {
			data: {
				run_id: r.id,
				source: 'SIM',
				state: final,
				elapsed_s: Number(r.elapsed.toFixed(1)),
				level_db: level,
				views: [spectrum, { view: 'reading', title: 'Control Readings', rows }]
			},
			trendPeak,
			trendF
		};
	}

	function simTick() {
		const r = simRun;
		if (!r) return;
		r.elapsed += r.speed === 0 ? 1.0 : FRAME_MS / 1000;
		r.frames += 1;
		const { data, trendPeak, trendF } = frame(r, 'running');
		if (Math.abs(trendPeak) > ABORT_DB) {
			const note = `Control exceeded the ${ABORT_DB} dB abort limit at ${trendF} Hz (${trendPeak >= 0 ? '+' : ''}${trendPeak.toFixed(2)} dB).`;
			simFinish(r, note);
			return;
		}
		broadcast('random.display', data);
	}

	function simFinish(r: SimRun, abortNote?: string) {
		clearInterval(r.timer);
		simRun = null;
		simState = 'stopped';
		broadcast('random.display', frame(r, 'stopped', abortNote).data);
	}

	// ---- controller and observers -------------------------------------------------------------
	let seat: { conn: MockConnection | null; name: string; lease: string } | null = null;
	let leases = 0;
	let seatDeadline: number | null = null;
	let seatTimer: ReturnType<typeof setTimeout> | null = null;

	const isLive = () => random !== null && LIVE_STATES.includes(random.state);
	/** A run of any test type is live (the seat's countdown runs for every one). */
	const anyLive = () => isLive() || mimoShock.isLive() || shock.isLive() || srs.isLive() || sine.isLive() || twr.isLive() || explorer.isLive() || recorder.isLive() || mixed.isLive() || mimoSine.isLive() || mimoMixed.isLive() || modalTest.isLive() || mimoTwr.isLive() || modelFinder.isLive();
	const orphanS = () => (seatDeadline !== null && anyLive() ? round(Math.max(0, (seatDeadline - Date.now()) / 1000), 1) : null);
	const seatView = () => (seat ? { name: seat.name, present: seat.conn !== null } : null);

	// ---- the agent seat: an agent client holding the seat, as the protocol's "Agent Seat" ---------
	// The mock has no agent clients of its own: a hand-off names one, and the seat is held by a
	// stand-in connection no screen is. A person's claim while it holds is a take-back.
	const AGENT = { agent: true } as unknown as MockConnection;
	let agentHold: { level: number; scope: string; stop_on: string[]; handedBy: { conn: MockConnection | null; name: string; lease: string } } | null = null;
	let claimsWhileAgent = 0;
	const holderMembers = () =>
		agentHold ? { holder_kind: 'agent', level: agentHold.level, handed_level: agentHold.level, scope: agentHold.scope, handed_by: agentHold.handedBy.name, stop_on: agentHold.stop_on, suspended: null } : {};

	/** A person takes the seat from the agent: the one who handed it off gets their own lease back. */
	function takeBack(conn: MockConnection, name: string | undefined) {
		const by = agentHold?.handedBy;
		const lease = by && (by.conn === conn || by.conn === null) && conn ? by.lease : `L-${++leases}`;
		seat = { conn, name: name ?? (by?.conn === conn ? by.name : (names.get(conn) ?? 'client')), lease };
		agentHold = null;
		disarmSeatClock();
		sessionChanged();
		return { role: 'controller', lease, resumed: false, heartbeat_s: HEARTBEAT_S, timeout_s: timeoutS };
	}

	/** Every connection gets its own copy, with its own role. */
	function sessionChanged() {
		const controller = seatView();
		const orphan_s = orphanS();
		const agent = options.agentSeat ? { agent_seat: options.agentSeat } : {};
		for (const c of connections) c.emit('session.changed', { role: seat?.conn === c ? 'controller' : 'observer', controller, orphan_s, ...holderMembers(), ...agent });
	}

	function armSeatClock() {
		if (seatTimer) clearTimeout(seatTimer);
		seatDeadline = Date.now() + timeoutS * 1000;
		seatTimer = setTimeout(seatExpired, timeoutS * 1000);
	}

	function disarmSeatClock() {
		if (seatTimer) clearTimeout(seatTimer);
		seatTimer = null;
		seatDeadline = null;
	}

	function seatExpired() {
		seatTimer = null;
		seatDeadline = null;
		if (seat && seat.conn === null) seat = null;
		if (!seat && random && isLive()) requestStop(random, 'safe_stop');
		if (!seat) {
			shock.seatExpired();
			srs.seatExpired();
			sine.seatExpired();
			mixed.seatExpired();
			twr.seatExpired();
			explorer.seatExpired();
			recorder.seatExpired();
			mimoShock.seatExpired();
			mimoSine.seatExpired();
			mimoTwr.seatExpired();
			mimoMixed.seatExpired();
			modalTest.seatExpired();
			modelFinder.seatExpired();
		}
		sessionChanged();
	}

	function own(conn: MockConnection) {
		if (seat?.conn === conn) return;
		const holder = seat?.name ?? null;
		refuse(
			'refused',
			'not_controller',
			holder ? `${holder} controls this service; take control once it is released.` : 'This screen does not hold control; take control first.',
			{ holder }
		);
	}

	/** How the log names a connection: the controller by its claimed name, others by the peer. */
	function clientName(conn: MockConnection): string {
		return seat?.conn === conn ? `${seat.name} (controller)` : `${names.get(conn) ?? 'a client'} (observer)`;
	}

	// ---- classical and SRS shock and Sine, on the same run slot and seat ------------------------
	const shock = createShockMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? modalTest.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'classical_shock')}`,
		record: options.record,
		feasibilityExceeds: options.feasibilityExceeds ?? false
	});
	const srs = createSrsMock({
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'srs')}`,
		record: options.record,
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? modalTest.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		feasibilityExceeds: options.feasibilityExceeds ?? false
	});
	const sine = createSineMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? modalTest.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		feasibilityExceeds: options.feasibilityExceeds ?? false,
		dataRoot: options.dataRoot,
		record: options.record,
		folderName: runFolderName
	});
	const twr = createTwrMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? modalTest.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'twr')}`,
		record: options.record,
		feasibilityExceeds: options.feasibilityExceeds ?? false
	});

	const explorer = createExplorerMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? modalTest.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		feasibilityExceeds: options.feasibilityExceeds ?? false,
		record: options.record
	});

	const recorder = createRecorderMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? mixed.liveId() ?? modalTest.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		feasibilityExceeds: options.feasibilityExceeds ?? false,
		freeBytes: options.recorderFreeBytes
	});
	const mixed = createMixedMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? modalTest.liveId() ?? mimoTwr.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		feasibilityExceeds: options.feasibilityExceeds ?? false,
		toneLaws: () => sine.laws(),
		dataRoot: options.dataRoot,
		record: options.record,
		folderName: runFolderName
	});
	// ---- MIMO Shock, on the same run slot and seat ----------------------------------------------
	const mimoShock = createMimoShockMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? mimoSine.liveId() ?? mimoMixed.liveId() ?? modalTest.liveId() ?? mimoTwr.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		models: () => ({ ...simModels }),
		clientName,
		absoluteAbort: options.mimoShockAbsoluteAbort ?? false,
		record: options.record,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'mimo_shock')}`
	});
	// ---- MIMO Sine, on the same run slot and seat -----------------------------------------------
	const mimoSine = createMimoSineMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? mimoShock.liveId() ?? mimoMixed.liveId() ?? modalTest.liveId() ?? mimoTwr.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		models: () => ({ ...simModels }),
		clientName,
		record: options.record,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'mimo_sine')}`
	});
	// ---- MIMO Mixed Mode, on the same run slot and seat -----------------------------------------
	const mimoMixed = createMimoMixedMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? mimoShock.liveId() ?? mimoSine.liveId() ?? modalTest.liveId() ?? mimoTwr.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		models: () => ({ ...simModels }),
		clientName,
		toneLaws: () => mimoSine.laws(),
		record: options.record,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'mimo_mixed')}`
	});
	// ---- MIMO TWR, on the same run slot and seat ------------------------------------------------
	const mimoTwr = createMimoTwrMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? mimoShock.liveId() ?? mimoSine.liveId() ?? mimoMixed.liveId() ?? modalTest.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		structure: () => (selection.kind === 'sim' ? (simModels.twr_structure ?? null) : null),
		clientName,
		trip: options.mimoTwrTrip,
		record: options.record,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'mimo_twr')}`
	});
	const modalTest = createModalTestMock({
		speed,
		timeoutS,
		own,
		hasController: () => !!seat?.conn,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? mimoShock.liveId() ?? mimoSine.liveId() ?? mimoMixed.liveId() ?? mimoTwr.liveId() ?? modelFinder.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		connections: () => connections,
		rows: () => rows,
		station: () => {
			const sel = selected();
			const devices = devicesOf(sel);
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices } };
		},
		clientName,
		feasibilityExceeds: false,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'modal_test')}`
	});

	const modelFinder = createModelFinderMock({
		speed,
		own,
		otherRun: () => (random && isLive() ? random.id : simRun ? simRun.id : (shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? mimoShock.liveId() ?? mimoSine.liveId() ?? mimoMixed.liveId() ?? modalTest.liveId() ?? mimoTwr.liveId())),
		broadcast: (topic, data) => broadcast(topic, data),
		rows: () => rows,
		station: () => {
			const sel = selected();
			return { source: sel.source, ref: { kind: sel.kind, class: sel.class, devices: [] } };
		},
		clientName,
		abruptAt: options.modelFinderAbruptAt,
		holdWhat: options.modelFinderHold,
		get noRegister() {
			return options.modelFinderNoRegister;
		},
		earlierHold: options.modelFinderEarlierHold,
		closingStageDb: options.modelFinderClosingStage,
		closingOverLimit: options.modelFinderClosingOverLimit,
		failsAs: options.modelFinderFails,
		comingBack: options.modelFinderComingBack,
		differs: options.modelFinderDiffers,
		needsCeiling: options.modelFinderNeedsCeiling,
		isAgent: options.modelFinderAgent ? () => true : undefined,
		recordFolder: (runId) => `${(options.dataRoot ?? '~/Hertzforge_Data').replace(/[\\/]+$/, '')}/${runFolderName(new Date(), runId, 'model_finder')}`
	});

	// ---- stations and the channel table -------------------------------------------------------
	let selection: Selection = { kind: 'sim', devices: [] };
	/** The simulator's models, kept while NI is selected so returning to the simulator states them again. */
	let simModels: SimulatorChoice = { shock_plant: null, sine_structure: null };
	const scan = niInstalled ? scanDevices(niReal) : [];
	const dtScan = dt9837Devices(options.dt9837Card ?? false, options.dt9837Emulator ?? false);
	let lanxiAddresses: string[] = [];
	const lanxiDevices = (): LanxiDevice[] => lanxiAddresses.map(lanxiAt).filter((d) => d !== null);
	/** The scan of a station kind; the simulator has no devices. */
	const scanOf = (kind: StationKind): NiDevice[] => ({ sim: [], ni: scan, dt9837: dtScan, lanxi: lanxiDevices() })[kind];
	const devicesOf = (sel: ReturnType<typeof selected>) => scanOf(sel.kind).filter((d) => sel.devices.includes(d.id)).map((d) => ({ id: d.id, serial: d.serial }));
	const scannedAt = Math.floor(Date.now() / 1000);
	let revision = 1;
	let rows: ChannelRow[] = [newRow(1, 'Control', 'control', 'g'), newRow(2, 'Drive', 'drive', 'V')];
	/** Set while the table came from a project or a file and the operator has not applied it. */
	let restored: RestoredTable | null = null;

	const niClass = (): StationClass => (niReal ? 'ni_real' : 'ni_simulated');
	const simStation: SimStation = { kind: 'sim', title: 'Simulator', available: true, class: 'sim', inputs: simInputs, outputs: simOutputs, clock: 'shared', models: SIM_MODELS };

	function niStation(): NiStation {
		if (!niInstalled) {
			return {
				kind: 'ni',
				title: 'NI-DAQmx',
				available: false,
				unavailable: {
					reason: 'ni_driver_unavailable',
					message: 'The NI-DAQmx runtime is not installed on this computer, so no NI station can be used. Install it, or run on the Simulator.'
				},
				scanned_unix: null,
				devices: []
			};
		}
		return { kind: 'ni', title: 'NI-DAQmx', available: true, unavailable: null, scanned_unix: scannedAt, devices: scan };
	}

	function dt9837Station(): Dt9837Station {
		if (dtScan.length === 0) {
			return {
				kind: 'dt9837',
				title: 'DT9837A',
				experimental: false,
				available: false,
				unavailable: { reason: 'dt9837_driver_unavailable', message: 'The DT9837A driver is not installed on this computer, so no DT9837A can be used.' },
				scanned_unix: null,
				devices: []
			};
		}
		return { kind: 'dt9837', title: 'DT9837A', experimental: false, available: true, unavailable: null, scanned_unix: scannedAt, devices: dtScan };
	}

	function lanxiStation(): LanxiStation {
		const devices = lanxiDevices();
		const none = lanxiAddresses.length === 0;
		return {
			kind: 'lanxi',
			title: 'LAN-XI',
			experimental: true,
			available: devices.length > 0,
			unavailable: devices.length
				? null
				: none
					? { reason: 'no_lanxi_addresses', message: 'No LAN-XI module has been added. A module is added by its address on the network.' }
					: { reason: 'lanxi_no_answer', message: 'No LAN-XI module answered at the addresses given.' },
			scanned_unix: none ? null : scannedAt,
			addresses: [...lanxiAddresses],
			devices,
			unanswered: lanxiAddresses.filter((a) => !lanxiAt(a)).map((a) => ({ address: a, message: `no LAN-XI module answers at ${a}: connection timed out.` }))
		};
	}

	/** As the service offers them: a DT9837A and the simulator the usual ones, NI its module's ladder, LAN-XI those its modules share. */
	function ratesOffered(): number[] {
		if (selection.kind === 'ni') return [25, 20, 16, 12, 10, 8, 6, 5, 4, 3, 2, 1].map((n) => 51200 / n);
		if (selection.kind !== 'lanxi') return [1024, 2048, 4096, 8192, 12800, 16384, 25600, 51200];
		const each = (scanOf('lanxi') as LanxiDevice[]).filter((d) => selection.devices.includes(d.id)).map((d) => d.sample_rates_hz);
		return (each[0] ?? []).filter((r) => each.every((o) => o.includes(r))).sort((a, b) => a - b);
	}

	const selected = (): StationSelected => ({ ...chosenStation(), sample_rates_hz: ratesOffered() });

	function chosenStation(): StationSelected {
		if (selection.kind === 'sim') return { kind: 'sim', devices: [], class: 'sim', source: 'SIM', inputs: simInputs, outputs: simOutputs, timing_family: null, simulator: { ...simModels } };
		if (selection.kind === 'dt9837' || selection.kind === 'lanxi') {
			const on = scanOf(selection.kind).filter((x) => selection.devices.includes(x.id));
			const real = on.length > 0 && !on[0].simulated;
			const count = (of: 'inputs' | 'outputs') => on.reduce((n, d) => n + d[of].length, 0);
			return {
				kind: selection.kind,
				devices: [...selection.devices],
				class: `${selection.kind}_${real ? 'real' : 'emulated'}`,
				source: real ? 'HARDWARE' : 'SIM',
				inputs: count('inputs'),
				outputs: count('outputs'),
				timing_family: null,
				experimental: real && selection.kind === 'lanxi',
				acknowledged_experimental: !!selection.acknowledged,
				...(selection.ptp ? { ptp: { master: selection.devices[0], ...selection.ptp } } : {})
			};
		}
		const devices = scan.filter((d) => selection.devices.includes(d.id));
		const cls = niClass();
		return {
			kind: 'ni',
			devices: [...selection.devices],
			class: cls,
			source: cls === 'ni_real' ? 'HARDWARE' : 'SIM',
			inputs: devices.reduce((n, d) => n + d.inputs.length, 0),
			outputs: devices.reduce((n, d) => n + d.outputs.length, 0),
			timing_family: devices[0]?.timing_family ?? null
		};
	}

	const stationList = (): StationList => ({ stations: [simStation, niStation(), dt9837Station(), lanxiStation()], selected: selected() });
	const tableReport = () => validateTable(rows, selection, scanOf(selection.kind));
	const channelsResult = () => ({ revision, channels: structuredClone(rows), report: tableReport(), ...(restored ? { restored: { ...restored } } : {}) });

	const utcWords = (unix: number) => `${new Date(Math.floor(unix) * 1000).toISOString().slice(0, 19).replace('T', ' ')} UTC`;
	const sourceWords = (r: RestoredTable) => (r.source === 'kept' ? `the table this service kept (${r.name})` : r.source === 'project' ? `the project table "${r.name}"` : `the file "${r.name}"`);

	/** The one check every arm, and every start that arms, makes, as the service's `Table::arm_gate`. */
	function tableGate() {
		if (!restored) return;
		refuse('refused', 'table_not_applied', `The channel table (revision ${revision}) was restored from ${sourceWords(restored)} at ${restored.at} and has not been applied; review it and apply it before arming.`, {
			revision,
			restored: { ...restored }
		});
	}

	/** The arms and the starts that arm, each held behind the one table check. */
	const GATED = ['random.arm', 'random.start', 'shock.arm', 'shock.start', 'srs.arm', 'srs.start', 'sine.arm', 'sine.start', 'mixed.arm', 'mixed.start', 'twr.arm', 'twr.start', 'explorer.start', 'recorder.start', 'mimo_shock.arm', 'mimo_shock.start', 'mimo_sine.arm', 'mimo_sine.start', 'mimo_mixed.arm', 'mimo_mixed.start', 'mimo_twr.arm', 'mimo_twr.start', 'modal_test.start', 'modal_test.arm', 'modal_test.drive_start', 'model_finder.arm', 'model_finder.start'];
	function gated(methods: Record<string, MockMethod>): Record<string, MockMethod> {
		const out: Record<string, MockMethod> = { ...methods };
		for (const name of GATED) {
			const handler = out[name];
			if (!handler) continue;
			out[name] = (params, conn) => {
				own(conn);
				tableGate();
				return handler(params, conn);
			};
		}
		return out;
	}

	// ---- the Random run -----------------------------------------------------------------------
	let random: RandomRun | null = null;
	let runCount = 0;
	let log: LogEntry[] = [];
	let lastStateKey = '';

	function addLog(kind: LogKind, text: string) {
		const entry: LogEntry = { seq: log.length, at_unix: round(Date.now() / 1000, 3), kind, text };
		log.push(entry);
		if (random) broadcast('random.log', { run_id: random.id, entries: [entry] });
	}

	function timingOf(r: RandomRun): { at: number | null; remaining: number | null } {
		if (!DRIVING.includes(r.phase)) return { at: null, remaining: null };
		const at = round(r.atLevelT, 2);
		if (r.mode === 'manual') return { at, remaining: null };
		const levels = r.config.schedule.levels;
		const hold = headedFull(r) ? r.config.schedule.full_level_s : (levels[r.levelIndex].dwell_s ?? 0);
		return { at, remaining: round(Math.max(0, hold - r.atLevelT), 2) };
	}

	/** The time the schedule holds the present level, while driving in auto; else null. */
	function levelTime(r: RandomRun): number | null {
		if (!DRIVING.includes(r.phase) || r.mode === 'manual') return null;
		return headedFull(r) ? r.config.schedule.full_level_s : (r.config.schedule.levels[r.levelIndex].dwell_s ?? null);
	}

	/** The run is headed for full level (it may still be ramping there). */
	function headedFull(r: RandomRun): boolean {
		const levels = r.config.schedule.levels;
		return r.target >= levels[levels.length - 1].db - 1e-9;
	}

	/** `full_level` only once the drive has reached full level; `engaged` while it ramps there. */
	function settle(r: RandomRun) {
		if (!DRIVING.includes(r.phase)) return;
		setPhase(r, 'running', headedFull(r) && r.level === r.target ? 'full_level' : 'engaged');
	}

	function stateOf(r: RandomRun | null): RandomState {
		if (!r) {
			return {
				run_id: null,
				state: 'unconfigured',
				phase: 'idle',
				title: null,
				source: null,
				station: null,
				grid: null,
				clock: null,
				mode: null,
				levels_db: null,
				level_db: null,
				full_level_s: null,
				elapsed_s: null,
				at_level_s: null,
				remaining_at_level_s: null,
				alarm: false,
				feasibility: null,
				end: null
			};
		}
		const driving = r.state === 'running' || r.state === 'stopping';
		const timing = timingOf(r);
		return {
			run_id: r.id,
			state: r.state,
			phase: r.phase,
			title: r.config.title,
			source: r.source,
			station: r.station,
			grid: r.grid,
			clock: r.clock,
			mode: r.mode,
			levels_db: r.config.schedule.levels.map((l) => l.db),
			...offLists(r.config.schedule),
			...(r.derived.scale ? { spec_scale_db: r.derived.scale.db } : {}),
			level_db: driving ? round(r.phase === 'sysid' || r.phase === 'coherence_gate' ? r.ctl.pretest.level_db : r.target, 2) : null,
			full_level_s: r.config.schedule.full_level_s,
			elapsed_s: r.t === null ? null : round(r.t, 2),
			at_level_s: timing.at,
			remaining_at_level_s: timing.remaining,
			alarm: r.alarmLines > 0 || r.overload.size > 0,
			feasibility: r.feasibility,
			end: r.end,
			...(r.review ? { review: r.review } : {}),
			...(r.record ? { record: { ...r.record } } : {})
		};
	}

	/** Send `random.state` when anything the run bar shows has changed. */
	function stateChanged(force = false) {
		const state = stateOf(random);
		const key = JSON.stringify([state.run_id, state.state, state.phase, state.mode, state.level_db, state.alarm, state.end, state.feasibility, state.clock, state.record, state.review]);
		if (!force && key === lastStateKey) return;
		lastStateKey = key;
		broadcast('random.state', state as unknown as Record<string, unknown>);
	}

	function setPhase(r: RandomRun, state: RandomRunState, phase: RandomPhase) {
		if (r.state === state && r.phase === phase) return;
		if (r.phase !== phase) addLog('state', `${r.phase.replaceAll('_', ' ')} to ${phase.replaceAll('_', ' ')}`);
		r.state = state;
		r.phase = phase;
		r.phaseT = 0;
	}

	function buildLines(r: RandomRun): Lines {
		const resolved = resolveProfile(r.config);
		const [lo, hi] = r.derived.band_hz;
		const df = r.grid.fs_hz / r.grid.n_pts;
		const freqs: number[] = [];
		for (let k = 1; k * df <= r.grid.fs_hz / 2; k++) if (k * df >= lo && k * df <= hi) freqs.push(k * df);
		const fl = Float64Array.from(freqs);
		return {
			f: fl,
			edges: binEdges(fl),
			ref: Float64Array.from(freqs, (x) => specAt(resolved.anchors, x)),
			alarm: freqs.map((x) => bandAt(resolved, resolved.alarm, x)),
			abort: freqs.map((x) => bandAt(resolved, resolved.abort, x))
		};
	}

	function newRun(config: RandomConfig, derived: Derived): RandomRun {
		const sel = selected();
		const devices = devicesOf(sel);
		const ctl = withDefaults(config.control);
		return {
			id: `r-${String(++runCount).padStart(4, '0')}`,
			config: structuredClone(config),
			ctl,
			derived,
			state: 'configured',
			phase: 'idle',
			mode: config.schedule.mode,
			station: { kind: sel.kind, class: sel.class, devices },
			source: sel.source,
			stationClass: sel.class,
			grid: derived.grid,
			clock: null,
			feasibility: null,
			end: null,
			lines: null,
			t: null,
			phaseT: 0,
			engagedT: 0,
			level: ctl.pretest.level_db,
			target: ctl.pretest.level_db,
			rate: Infinity,
			levelIndex: 0,
			atLevelT: 0,
			stopOutcome: 'operator_stop',
			stopFrom: null,
			endedBy: null,
			loops: 0,
			loopAcc: 0,
			coherence: options.coherence ?? 0.94,
			overload: new Set(),
			alarmLines: 0,
			abortLines: 0,
			worstAlarmDb: 0,
			controlPsd: null,
			drivePsd: null,
			controlRms: null,
			driveRms: null,
			channelRms: new Map(),
			timer: null,
			record: null
		};
	}

	/** Claim the run's folder at arm, or refuse the arm as the service does when it cannot be written. */
	function claimRecord(r: RandomRun) {
		if (r.record) return;
		const root = options.dataRoot ?? '~/Hertzforge_Data';
		const folder = `${root.replace(/[\\/]+$/, '')}/${runFolderName(new Date(), r.id)}`;
		if (options.record === 'unwritable') {
			const reason = 'Permission denied';
			refuse('refused', 'record_unwritable', `The run's record could not be written, so the run did not arm: ${folder} (${reason}). Choose a data folder that can be written.`, { path: folder, reason });
		}
		const streams = r.config.record?.streams === false ? 'off' : 'on';
		r.record = { folder, streams, problem: null };
		if (streams === 'off') addLog('record', 'the time histories are not recorded: switched off in the setup');
	}

	/** Feasibility, the station's actual rate and grid, and the arm gate. Nothing is driven. */
	function arm(r: RandomRun, ack: string | undefined, by?: string) {
		if (r.config.feasibility) {
			if (options.feasibilityExceeds && ack === undefined) {
				r.feasibility = { verdict: 'exceeded', message: 'The profile exceeds the shaker ratings given; arming needs an acknowledgement.' };
				addLog('feasibility', r.feasibility.message);
				setPhase(r, 'blocked', 'feasibility_blocked');
				stateChanged();
				refuse('refused', 'feasibility_exceeded', 'Feasibility exceeded: the profile asks more of the shaker than its ratings. Review it, or arm with an acknowledgement.', {
					feasibility: r.feasibility
				});
			}
			r.feasibility = options.feasibilityExceeds
				? { verdict: 'exceeded', message: 'Armed past a feasibility exceedance on an acknowledgement.' }
				: { verdict: 'advisory', message: 'The mock service does not evaluate shaker ratings.' };
		} else {
			r.feasibility = { verdict: 'not_evaluated', message: 'No shaker was given, so the profile was not checked against shaker ratings.' };
		}
		if (ack !== undefined) addLog('override', `acknowledgement from ${by}: ${ack}`);
		const above = r.derived.above_spec;
		if (above && !r.aboveSpecConfirmed) refuse('refused', 'above_spec_unconfirmed', `${above.message} Confirm it to arm.`, { above_spec: above });
		if (r.station.kind !== 'sim') {
			const report = tableReport();
			if (report.errors.length > 0) {
				refuse('bad_request', 'table_invalid', `The channel table has ${report.errors.length} error(s) on this station, so the run cannot arm.`, { ...report });
			}
		}
		const fs = stationRate(r.station.kind, r.config.acquisition.fs_hz);
		const grid = gridFor(r.config, r.derived.band_hz, fs, true);
		if (r.derived.band_hz[1] > fs / 2.56) {
			refuse(
				'refused',
				'arm_refused',
				`arm refused: the control band reaches ${r.derived.band_hz[1]} Hz but the station's ${grid.fs_hz} Hz at nfft ${grid.n_pts} resolves only to ${(fs / 2.56).toFixed(1)} Hz. Lower the profile's top breakpoint or raise the rate, and arm again.`
			);
		}
		if (grid.lines < MIN_LINES) {
			refuse('refused', 'arm_refused', `arm refused: the station configured ${grid.fs_hz} Hz, which leaves ${grid.lines} control lines in the band (minimum ${MIN_LINES}).`);
		}
		claimRecord(r);
		r.grid = grid;
		r.clock = 'shared';
		r.lines = buildLines(r);
		addLog('station', `armed on ${r.station.class} at ${grid.fs_hz} Hz, ${grid.df_hz} Hz lines, ${grid.lines} in the band, shared clock`);
		setPhase(r, 'armed', 'armed');
	}

	function start(r: RandomRun) {
		r.t = 0;
		r.level = r.ctl.pretest.level_db;
		r.target = r.level;
		setPhase(r, 'running', 'sysid');
		r.timer = setInterval(() => tick(r), FRAME_MS);
	}

	function command(r: RandomRun, db: number) {
		const step = Math.abs(db - r.level);
		r.target = db;
		r.rate = r.ctl.level_ramp_s > 0 ? Math.max(step / r.ctl.level_ramp_s, 1e-6) : Infinity;
		r.atLevelT = 0;
		addLog('level', `level ${fmt(db)} dB`);
	}

	function engage(r: RandomRun) {
		const levels = r.config.schedule.levels;
		r.level = levels[0].db - r.ctl.soft_start_db;
		r.levelIndex = 0;
		r.engagedT = 0;
		setPhase(r, 'running', 'engaged');
		command(r, levels[0].db);
		if (r.ctl.soft_start_db > 0) r.rate = r.ctl.soft_start_db / (r.ctl.level_ramp_s > 0 ? r.ctl.level_ramp_s : SOFT_START_DEFAULT_S);
	}

	function requestStop(r: RandomRun, outcome: RandomOutcome) {
		if (DRIVING.includes(r.phase) && r.ctl.shutdown_ramp_s > 0) {
			r.stopOutcome = outcome;
			r.stopFrom = r.level;
			r.target = r.level - 40;
			r.rate = 40 / r.ctl.shutdown_ramp_s;
			addLog('note', `controlled stop: ramping down over ${r.ctl.shutdown_ramp_s} s`);
			setPhase(r, 'stopping', 'ramping_down');
			stateChanged();
			return;
		}
		finish(r, outcome, 'stopped');
	}

	/** Where the end began: a controlled stop's starting level, a trip's level, else the level now. */
	function endLevel(r: RandomRun, outcome: RandomOutcome, trip: Trip | null): number {
		if ((outcome === 'operator_stop' || outcome === 'safe_stop') && r.stopFrom !== null) return r.stopFrom;
		if (trip) return trip.at_level_db;
		return r.level;
	}

	function endMessage(r: RandomRun, outcome: RandomOutcome, trip: Trip | null): string {
		const at = `${fmt(endLevel(r, outcome, trip))} dB after ${(r.t ?? 0).toFixed(1)} s`;
		switch (outcome) {
			case 'completed':
				return `Test complete: ${r.config.schedule.full_level_s} s held at full level.`;
			case 'operator_stop':
				return `Stopped by ${r.endedBy ?? 'a sender the run was not told of'} at ${at}.`;
			case 'operator_abort':
				return `Aborted by ${r.endedBy ?? 'a sender the run was not told of'} at ${at}.`;
			case 'safe_stop':
				return `Nobody held control for ${timeoutS} s, so the run was stopped with its shutdown ramp, from ${at}.`;
			case 'held':
				return `Coherence gate held: band coherence ${r.coherence.toFixed(2)} is below the floor ${r.ctl.coherence_floor.toFixed(2)}; the run never drove at test level.`;
			case 'fault':
				return 'The control loop stopped on a fault.';
			case 'law_fault':
				return trip?.kind === 'law_fault'
					? `The control law did not produce a usable drive for ${trip.consecutive} loops in a row; the run stopped, at ${fmt(trip.at_level_db)} dB.`
					: 'The control law did not produce a usable drive; the run stopped.';
			case 'aborted':
				if (!trip) return 'Aborted.';
				switch (trip.kind) {
					case 'envelope':
						return `Envelope abort: ${trip.abort_lines} lines outside the abort band, worst ${fmt(trip.worst_db)} dB, at ${fmt(trip.at_level_db)} dB.`;
					case 'kinematic':
						return `Kinematic abort on channel ${trip.channel}: ${trip.value.toFixed(1)} g peak against a ${trip.limit} g limit, at ${fmt(trip.at_level_db)} dB.`;
					case 'drive_vrms':
						return `Drive abort: ${trip.realized_vrms.toFixed(3)} V rms at or above the ${trip.limit_vrms} V limit, at ${fmt(trip.at_level_db)} dB.`;
					case 'divergence':
						return `Divergence abort: ${trip.divergent_bins} lines diverged for ${trip.consecutive_loops} loops in a row.`;
					case 'law_fault':
						return `The control law did not produce a usable drive for ${trip.consecutive} loops in a row; the run stopped.`;
				}
		}
		return 'Ended.';
	}

	function finish(r: RandomRun, outcome: RandomOutcome, phase: RandomPhase, trip: Trip | null = null) {
		const atLevel = DRIVING.includes(r.phase) || r.phase === 'ramping_down';
		const from = endLevel(r, outcome, trip);
		r.end = { outcome, message: endMessage(r, outcome, trip), at_s: r.t === null ? null : round(r.t, 2), level_db: atLevel ? round(from, 2) : null, trip };
		if (trip) addLog('trip', r.end.message);
		const streaming = r.timer !== null;
		setPhase(r, 'finished', phase);
		addLog('note', r.end.message);
		if (r.timer) clearInterval(r.timer);
		r.timer = null;
		if (streaming && r.lines) publish(r, true);
		if (seat?.conn) disarmSeatClock();
		stateChanged();
	}

	/** One control loop: the measured spectra, the protections, and the alarms. */
	function controlLoop(r: RandomRun) {
		const L = r.lines;
		if (!L) return;
		r.loops += 1;
		const next = rng(hashSeed(r.id, r.loops));
		const sysid = r.phase === 'sysid';
		const driving = DRIVING.includes(r.phase);
		const level = sysid ? r.ctl.pretest.level_db : r.level;
		const k = 10 ** (level / 10);
		const scatter = sysid ? 2.0 : 1.1 / Math.sqrt(1 + r.loops / 3) + 0.3;
		const growth = options.abortDemoAtS !== undefined && driving ? Math.max(0, r.engagedT - options.abortDemoAtS) * 1.5 : 0;
		const relax = driving && r.level < r.config.schedule.levels[0].db - 1e-9 ? r.ctl.soft_start_relax_db : 0;
		const n = L.f.length;
		const control = new Float64Array(n);
		const drive = new Float64Array(n);
		let alarmLines = 0;
		let abortLines = 0;
		let worstAlarm = 0;
		let worstAbort = 0;
		for (let i = 0; i < n; i++) {
			const fi = L.f[i];
			const ripple = (sysid ? 1.5 : 0.3) * Math.sin(Math.log(fi) * 6.1 + r.loops * 0.05);
			const bump = growth * Math.exp(-(((Math.log(fi) - Math.log(420)) / 0.1) ** 2));
			const dev = ripple + bump + scatter * gauss(next);
			control[i] = L.ref[i] * k * 10 ** (dev / 10);
			drive[i] = (control[i] / plantT2(fi)) * 4.6e-4;
			if (dev > L.alarm[i][1] + relax || dev < -(L.alarm[i][0] + relax)) {
				alarmLines++;
				if (Math.abs(dev) > Math.abs(worstAlarm)) worstAlarm = dev;
			}
			if (dev > L.abort[i][1] + relax || dev < -(L.abort[i][0] + relax)) {
				abortLines++;
				if (Math.abs(dev) > Math.abs(worstAbort)) worstAbort = dev;
			}
		}
		const held = { channel: new Int32Array(n), db: new Float64Array(n) };
		for (const limit of sysid ? [] : (r.config.limits ?? [])) {
			const lo = limit.rows[0]?.freq_hz ?? Infinity;
			const hi = limit.rows[limit.rows.length - 1]?.freq_hz ?? 0;
			for (let i = 0; i < n; i++) {
				if (L.f[i] < lo || L.f[i] > hi) continue;
				const dev = 10 * Math.log10(control[i] / (L.ref[i] * k));
				const at = L.ref[i] * k * besideControl(L.f[i], limit.channel);
				const over = at / limitAt(limit.rows, L.f[i]);
				if (over <= 1) continue;
				control[i] /= over;
				drive[i] /= over;
				held.channel[i] = limit.channel;
				held.db[i] = dev;
			}
		}
		r.held = held;
		const df = r.grid.df_hz;
		let driveRms = Math.sqrt(drive.reduce((s, x) => s + x, 0) * df);
		if (driveRms > r.ctl.drive_ceiling_vrms) {
			const g = (r.ctl.drive_ceiling_vrms / driveRms) ** 2;
			for (let i = 0; i < n; i++) drive[i] *= g;
			driveRms = r.ctl.drive_ceiling_vrms;
		}
		const controlRms = Math.sqrt(control.reduce((s, x) => s + x, 0) * df);
		r.controlPsd = control;
		r.drivePsd = drive;
		r.controlRms = controlRms;
		r.driveRms = driveRms;
		const wasAlarm = r.alarmLines > 0;
		r.alarmLines = sysid ? 0 : alarmLines;
		r.abortLines = sysid ? 0 : abortLines;
		r.worstAlarmDb = worstAlarm;
		if (!wasAlarm && r.alarmLines > 0) addLog('alarm', `${r.alarmLines} lines outside the alarm band, worst ${fmt(worstAlarm)} dB`);

		for (const row of rows.filter((x) => x.enabled && x.role !== 'drive')) {
			const gain = row.role === 'control' ? 1 + 0.01 * gauss(next) : 1.21 + 0.02 * gauss(next);
			const value = controlRms * gain;
			r.channelRms.set(row.index, value);
			if (!r.overload.has(row.index) && value * 3 >= 0.9 * row.range_max) {
				r.overload.add(row.index);
				addLog('overload', `channel ${row.index} reached the top of its range (90 % of its range in the run, or 98 % at the station)`);
			}
			if (driving && row.abort.accel_g !== null && value * 3 > row.abort.accel_g) {
				finish(r, 'aborted', 'aborted', { kind: 'kinematic', channel: row.index, axis: 'accel', value: Number((value * 3).toPrecision(3)), limit: row.abort.accel_g, at_level_db: round(r.level, 2), at_loop: r.loops });
				return;
			}
		}
		if (driving && r.ctl.drive_abort_vrms !== null && driveRms >= r.ctl.drive_abort_vrms) {
			finish(r, 'aborted', 'aborted', { kind: 'drive_vrms', realized_vrms: round(driveRms, 4), limit_vrms: r.ctl.drive_abort_vrms, at_level_db: round(r.level, 2), at_loop: r.loops });
			return;
		}
		if (driving && r.abortLines > r.ctl.max_lines_out) {
			finish(r, 'aborted', 'aborted', { kind: 'envelope', abort_lines: r.abortLines, worst_db: round(worstAbort, 2), at_level_db: round(r.level, 2), at_loop: r.loops });
		}
	}

	function walk(r: RandomRun, dt: number) {
		if (r.level === r.target) return;
		const stepDb = r.rate === Infinity ? Math.abs(r.target - r.level) : r.rate * dt;
		r.level = r.level < r.target ? Math.min(r.target, r.level + stepDb) : Math.max(r.target, r.level - stepDb);
	}

	/** The run is over, or another has replaced it (a call, not a comparison, so it is read fresh). */
	function ended(r: RandomRun): boolean {
		return random !== r || r.state === 'finished';
	}

	function tick(r: RandomRun) {
		if (ended(r)) return;
		const dt = (FRAME_MS / 1000) * speed;
		const loopS = r.grid.loop_s;
		const levels = r.config.schedule.levels;
		r.t = (r.t ?? 0) + dt;
		r.phaseT += dt;
		switch (r.phase) {
			case 'sysid':
				if (r.phaseT >= Math.max(2, r.ctl.pretest.averages * loopS)) {
					addLog('gate', `system identification done; band coherence ${r.coherence.toFixed(2)}`);
					r.review = reviewOf(r);
					setPhase(r, 'running', 'coherence_gate');
				}
				break;
			case 'coherence_gate':
				if (r.phaseT >= GATE_S) {
					const checks = mockChecks('random', r.ctl.drive_ceiling_vrms);
					r.feasibility = withChecks(r.feasibility, checks);
					addLog('feasibility', checksLogText(checks));
					if (r.coherence < r.ctl.coherence_floor) finish(r, 'held', 'coherence_hold');
					else if (r.ctl.review_after_sysid) setPhase(r, 'review', 'awaiting_review');
					else engage(r);
				}
				break;
			case 'engaged':
			case 'full_level': {
				if (options.record === 'problem' && r.record && r.record.streams === 'on' && r.record.problem === null && r.engagedT >= 2) {
					const problem = 'the inputs stream stopped: no space left on the disk';
					r.record = { ...r.record, problem };
					addLog('record', problem);
				}
				r.engagedT += dt;
				r.atLevelT += dt;
				walk(r, dt);
				settle(r);
				const last = levels.length - 1;
				if (r.mode === 'auto') {
					if (r.phase === 'engaged' && r.levelIndex < last && r.atLevelT >= (levels[r.levelIndex].dwell_s ?? 0)) {
						r.levelIndex += 1;
						command(r, levels[r.levelIndex].db);
						settle(r);
					} else if (r.phase === 'full_level' && r.level === r.target && r.atLevelT >= r.config.schedule.full_level_s) {
						finish(r, 'completed', 'stopped');
					}
				}
				break;
			}
			case 'ramping_down':
				walk(r, dt);
				if (r.level === r.target) finish(r, r.stopOutcome, 'stopped');
				break;
			default:
				break;
		}
		if (ended(r)) return;
		if (r.phase === 'sysid' || DRIVING.includes(r.phase) || r.phase === 'ramping_down') {
			r.loopAcc += dt;
			let loops = 0;
			while (r.loopAcc >= loopS && loops < MAX_LOOPS_PER_FRAME) {
				r.loopAcc -= loopS;
				loops += 1;
				controlLoop(r);
				if (ended(r)) return;
			}
			if (loops === MAX_LOOPS_PER_FRAME) r.loopAcc = 0;
		}
		publish(r, false);
		stateChanged();
	}

	/**
	 * Send the frame each connection asked for: `random.live` to every connection on the default
	 * subscription, and `random.data` to each subscribed one at its own rate (always on the final
	 * frame).
	 */
	function publish(r: RandomRun, final: boolean) {
		let frame: RandomLive | null = null;
		const now = Date.now();
		for (const c of connections) {
			const sub = subs.get(c);
			if (!sub) {
				frame ??= live(r);
				c.emit('random.live', frame as unknown as Record<string, unknown>);
				continue;
			}
			if (!final && now - sub.last < 1000 / sub.rate - FRAME_MS / 2) continue;
			sub.last = now;
			frame ??= live(r);
			c.emit('random.data', data(r, frame, sub.plots) as unknown as Record<string, unknown>);
		}
	}

	/** One subscribed connection's frame: the live head, then each plot it asked for. */
	function data(r: RandomRun, frame: RandomLive, plots: SubscribePlot[]): RandomData {
		const { views, ...head } = frame;
		return { ...head, plots: plots.map((p) => plotData(r, head, views, p)) };
	}

	/** The rows a channel selector names, in table order; unknown indexes are left out. */
	function resolveChannels(r: RandomRun, sel: SubscribePlot['channels']): ChannelRow[] {
		const inputs = rows.filter((x) => x.enabled && x.role !== 'drive');
		if (Array.isArray(sel)) return inputs.filter((x) => sel.includes(x.index));
		if (sel === 'control') return inputs.filter((x) => x.role === 'control');
		if (sel === 'limited') return inputs.filter((x) => (r.config.limits ?? []).some((l) => l.channel === x.index));
		return inputs;
	}

	function plotData(r: RandomRun, head: RandomLiveHead, views: RandomLive['views'], p: SubscribePlot): DataPlot {
		const base = { id: p.id, quantity: p.quantity };
		switch (p.quantity) {
			case 'control':
				return { ...base, channels: null, views: [views[0]] };
			case 'control_error':
				return { ...base, channels: null, views: [errorView(r)] };
			case 'drive':
				return { ...base, channels: null, views: [views[1]] };
			case 'readings':
				return { ...base, channels: null, views: [views[2]] };
			case 'frf':
				return { ...base, channels: null, views: [frfView(r)] };
			case 'coherence':
				return { ...base, channels: null, views: [coherenceView(r)] };
			case 'response':
			case 'time':
			case 'spectrogram': {
				const chosen = resolveChannels(r, p.channels ?? 'all');
				const out: View[] = chosen.map((row) => (p.quantity === 'response' ? responseView(r, row) : p.quantity === 'time' ? timeView(r, row, p.points ?? 1024, p.window_s) : gramView(r, row, p.window_s ?? 30)));
				void head;
				return { ...base, channels: chosen.map((x) => x.index), views: out };
			}
		}
	}

	const channelTitle = (row: ChannelRow) => `Channel ${row.index}: ${row.description || row.role}`;
	const freqAxis = { label: 'Frequency', unit: 'Hz', scale: 'log' as const };

	/** A monitor's PSD against the control's: it sits on the fixture's resonance. */
	const besideControl = (f: number, index: number) => 1.21 ** 2 * (1 + 2.2 * Math.exp(-(((Math.log(f) - Math.log(320 + 40 * index)) / 0.18) ** 2)));

	/** The control's error on each line, dB, and the limited channel's on the lines its limit holds. */
	function errorView(r: RandomRun): SpectrumView {
		const L = r.lines as Lines;
		const k = 10 ** ((r.phase === 'sysid' ? r.ctl.pretest.level_db : r.level) / 10);
		const held = r.held;
		return controlErrorView({
			x: freqAxis,
			points: L.f,
			edges: L.edges,
			controls: r.controlPsd ? [{ name: 'Control', db: r.controlPsd.map((c, i) => errorOf(c, L.ref[i] * k, 10)) }] : [],
			held: [...new Set(r.controlPsd && held ? Array.from(held.channel).filter(Boolean) : [])].map((channel) => ({
				channel,
				description: rows.find((x) => x.index === channel)?.description,
				db: Array.from(held?.db ?? [], (db, i) => (held?.channel[i] === channel ? db : NaN))
			})),
			bounds: [{ at: (i) => [-L.alarm[i][0], L.alarm[i][1], -L.abort[i][0], L.abort[i][1]] }]
		});
	}

	/** A channel's PSD on the run's lines (a monitor sits on the fixture's resonance), and its limit. */
	function responseView(r: RandomRun, row: ChannelRow): SpectrumView {
		const L = r.lines as Lines;
		const series: SpectrumView['series'] = [];
		if (r.controlPsd) {
			const control = r.controlPsd;
			const y = Float64Array.from(L.f, (f, i) => {
				if (row.role === 'control') return control[i];
				return control[i] * besideControl(f, row.index);
			});
			series.push({ name: `Channel ${row.index}`, role: 'measured', x: L.f.slice(), y, shape: 'steps', edges: L.edges.slice() });
		}
		const limit = (r.config.limits ?? []).find((l) => l.channel === row.index);
		if (limit && limit.rows.length) {
			const lo = limit.rows[0].freq_hz;
			const hi = limit.rows[limit.rows.length - 1].freq_hz;
			const idx: number[] = [];
			L.f.forEach((f, i) => {
				if (f >= lo && f <= hi) idx.push(i);
			});
			if (idx.length) {
				series.push({
					name: 'Limit',
					role: 'limit',
					x: Float64Array.from(idx, (i) => L.f[i]),
					y: Float64Array.from(idx, (i) => limitAt(limit.rows, L.f[i])),
					shape: 'steps',
					edges: Float64Array.from([...idx.map((i) => L.edges[i]), L.edges[idx[idx.length - 1] + 1]])
				});
			}
		}
		return { view: 'spectrum', title: channelTitle(row), x: freqAxis, y: { label: 'PSD', unit: `${row.units}²/Hz`, scale: 'log' }, series, link: 'frequency' };
	}

	/** The last loop's samples of a channel, decimated to `points` as a minimum and a maximum per interval. */
	/** The run's own time: its loops so far. */
	const loopTime = (r: RandomRun) => (r.loops * r.grid.n_pts) / r.grid.fs_hz;

	/** A channel's spectra over the last seconds, each a single reading of its present density. */
	function gramView(r: RandomRun, row: ChannelRow, seconds: number): View {
		const now = responseView(r, row).series.find((s) => s.role === 'measured');
		const lines = r.lines as Lines;
		const at = (hz: number) => {
			const i = Array.prototype.findIndex.call(now?.x ?? [], (f: number) => f >= hz);
			return now && i > 0 ? (now.y[i] as number) : 1e-9;
		};
		const f = lines.f;
		return spectrogram(r, { title: channelTitle(row), unit: row.units, now: loopTime(r), fs: r.grid.fs_hz }, seconds, [f[0], f[f.length - 1]], true, (lo, hi) => at((lo + hi) / 2) * (0.4 + 1.2 * Math.random()));
	}

	function timeView(r: RandomRun, row: ChannelRow, points: number, seconds?: number): SpectrumView {
		if (seconds !== undefined) {
			const rms = r.channelRms.get(row.index) ?? 0;
			const s = { title: channelTitle(row), unit: row.units, now: loopTime(r), fs: r.grid.fs_hz, name: `Channel ${row.index}` };
			return timeWindow(s, seconds, points, () => rms * gauss(Math.random), () => rms * (1.6 + 1.4 * Math.random() ** 3));
		}
		const fs = r.grid.fs_hz;
		const n = r.grid.n_pts;
		const series: SpectrumView['series'] = [];
		const value = r.channelRms.get(row.index);
		if (value !== undefined) {
			const next = rng(hashSeed(`${r.id}:${row.index}`, r.loops));
			const raw = Float64Array.from({ length: n }, () => value * gauss(next));
			const xs: number[] = [];
			const ys: number[] = [];
			if (n <= points) {
				raw.forEach((v, i) => {
					xs.push(i / fs);
					ys.push(v);
				});
			} else {
				const per = Math.ceil(n / Math.max(1, Math.floor(points / 2)));
				for (let a = 0; a < n; a += per) {
					let lo = a;
					let hi = a;
					for (let i = a; i < Math.min(n, a + per); i++) {
						if (raw[i] < raw[lo]) lo = i;
						if (raw[i] > raw[hi]) hi = i;
					}
					for (const i of lo <= hi ? [lo, hi] : [hi, lo]) {
						xs.push(i / fs);
						ys.push(raw[i]);
					}
				}
			}
			series.push({ name: `Channel ${row.index}`, role: 'measured', x: Float64Array.from(xs), y: Float64Array.from(ys) });
		}
		return { view: 'spectrum', title: channelTitle(row), x: { label: 'Time', unit: 's', scale: 'linear' }, y: { label: 'Amplitude', unit: row.units, scale: 'linear' }, series };
	}

	/** The control's response per volt of drive, building as it is identified. */
	function frfView(r: RandomRun): SpectrumView {
		const L = r.lines as Lines;
		const { controlPsd, drivePsd } = r;
		const series: SpectrumView['series'] = controlPsd && drivePsd ? [{ name: 'Control', role: 'measured', x: L.f.slice(), y: Float64Array.from(L.f, (_, i) => Math.sqrt(controlPsd[i] / drivePsd[i])) }] : [];
		return { view: 'spectrum', title: 'Drive to control', x: freqAxis, y: { label: 'Magnitude', unit: 'g/V', scale: 'log' }, series, link: 'frequency' };
	}

	/** The review of the identification: every channel heard, each limit predicted to act. */
	function reviewOf(r: RandomRun): IdentificationReview {
		const level_db = Math.max(...r.config.schedule.levels.map((l) => l.db));
		const limits = r.config.limits ?? [];
		const inputs = rows.filter((x) => x.enabled && x.role !== 'drive');
		const list: IdentificationReview['rows'] = inputs.map((x) => {
			const limited = limits.some((l) => l.channel === x.index);
			const control = x.role === 'control';
			const rms = r.channelRms.has(x.index) ? round((r.channelRms.get(x.index) as number) * 10 ** ((level_db - r.ctl.pretest.level_db) / 20), 3) : null;
			return {
				channel: x.index,
				description: x.description,
				control,
				limited,
				unit: x.units,
				snr_db: 30,
				rms,
				peak: rms === null ? null : round(rms * 4.5, 3),
				mark: limited ? 'limiting' : control ? 'ok' : 'plain',
				flags: limited ? ['Limit will be active from 310 to 322 Hz: it holds the drive down on 4 lines, by up to 1.2 dB'] : []
			};
		});
		const counts: IdentificationReview['counts'] = { dead: 0, abort: 0, alarm: 0, check: 0, limiting: 0, ok: 0, plain: 0 };
		for (const x of list) counts[x.mark] += 1;
		return {
			level_db,
			summary: counts.limiting ? `${list.length} channel${list.length === 1 ? '' : 's'}: ${counts.limiting} limiting, ${counts.ok + counts.plain} with nothing wrong` : `${list.length} channel${list.length === 1 ? '' : 's'}, nothing wrong`,
			counts,
			drive: { rms_v: r.driveRms === null ? null : round(r.driveRms * 10 ** ((level_db - r.ctl.pretest.level_db) / 20), 4), ceiling_v: r.ctl.drive_ceiling_vrms, mark: 'plain', flags: [] },
			controls: [...list.filter((x) => x.limited), ...list.filter((x) => x.control && !x.limited)].map((x) => x.channel),
			rows: list,
			basis: 'Predicted from this identification, taking the article to respond in proportion to the drive.'
		};
	}

	/** The system identification's coherence on the band's lines, once it has been measured. */
	function coherenceView(r: RandomRun): SpectrumView {
		const L = r.lines as Lines;
		const measured = r.phase !== 'sysid' && r.t !== null;
		const series: SpectrumView['series'] = measured
			? [
					{
						name: 'Coherence',
						role: 'measured',
						x: L.f.slice(),
						y: Float64Array.from(L.f, (f) => Math.min(0.999, Math.max(0, r.coherence + 0.04 * Math.sin(Math.log(f) * 5) - 0.25 * Math.exp(-(((Math.log(f) - Math.log(550)) / 0.04) ** 2)))))
					}
				]
			: [];
		return { view: 'spectrum', title: 'Coherence', x: freqAxis, y: { label: 'Coherence', unit: null, scale: 'linear' }, series };
	}

	/** The `random.live` payload: three views, every series stepped on the run's lines. */
	function live(r: RandomRun): RandomLive {
		const L = r.lines as Lines;
		const driving = r.state === 'running' || r.state === 'stopping';
		const level = r.phase === 'sysid' || r.phase === 'coherence_gate' ? r.ctl.pretest.level_db : r.level;
		const k = 10 ** (level / 10);
		const at = (band: (i: number) => number) => Float64Array.from(L.ref, (ref, i) => ref * k * 10 ** (band(i) / 10));
		const stepped = (name: string, role: SpectrumView['series'][number]['role'], y: Float64Array) => ({
			name,
			role,
			x: L.f.slice(),
			y,
			shape: 'steps' as const,
			edges: L.edges.slice()
		});
		const controlSeries = [
			...(r.controlPsd ? [stepped('Control', 'measured', r.controlPsd.slice())] : []),
			stepped('Reference', 'reference', at(() => 0)),
			stepped('Alarm high', 'tolerance', at((i) => L.alarm[i][1])),
			stepped('Alarm low', 'tolerance', at((i) => -L.alarm[i][0])),
			stepped('Abort high', 'abort', at((i) => L.abort[i][1])),
			stepped('Abort low', 'abort', at((i) => -L.abort[i][0]))
		];
		const freq = { label: 'Frequency', unit: 'Hz', scale: 'log' as const };
		const referenceRms = Math.sqrt(L.ref.reduce((s, x) => s + x, 0) * r.grid.df_hz * k);
		const channels: LiveChannel[] = rows
			.filter((x) => x.enabled && x.role !== 'drive')
			.map((x) => ({
				index: x.index,
				description: x.description,
				role: x.role as LiveChannel['role'],
				rms: r.channelRms.has(x.index) ? round(r.channelRms.get(x.index) as number, 3) : null,
				unit: x.units,
				overload: r.overload.has(x.index)
			}));
		const alarms: Alarm[] = [
			...(r.alarmLines > 0 ? [{ kind: 'envelope' as const, lines: r.alarmLines, worst_db: round(r.worstAlarmDb, 2) }] : []),
			...[...r.overload].map((channel) => ({ kind: 'overload' as const, channel }))
		];
		const timing = timingOf(r);
		const controlErrDb = r.controlRms === null ? null : 20 * Math.log10(r.controlRms / referenceRms);
		const readings: ReadingRow[] = [
			controlErrDb === null
				? { label: 'Control rms', value: 'pending', unit: null, status: 'info' }
				: { label: 'Control rms', value: round(r.controlRms as number, 3), unit: 'g', status: Math.abs(controlErrDb) <= 1 ? 'pass' : 'warn' },
			{ label: 'Reference rms', value: round(referenceRms, 3), unit: 'g', status: 'info' },
			r.driveRms === null ? { label: 'Drive rms', value: 'pending', unit: null, status: 'info' } : { label: 'Drive rms', value: round(r.driveRms, 3), unit: 'V', status: 'info' },
			{ label: 'Level', value: `${fmt(level)} dB`, unit: null, status: 'info' },
			{ label: 'Lines in alarm', value: `${r.alarmLines} of ${L.f.length}`, unit: null, status: r.alarmLines === 0 ? 'pass' : 'warn' },
			{ label: 'Elapsed', value: round(r.t ?? 0, 1), unit: 's', status: 'info' }
		];
		return {
			run_id: r.id,
			source: r.source,
			class: r.stationClass,
			state: r.state as RandomLive['state'],
			phase: r.phase,
			mode: r.mode,
			elapsed_s: round(r.t ?? 0, 2),
			level_db: driving ? round(level, 2) : null,
			commanded_db: driving ? round(r.phase === 'sysid' || r.phase === 'coherence_gate' ? r.ctl.pretest.level_db : r.target, 2) : null,
			at_level_s: timing.at,
			remaining_at_level_s: timing.remaining,
			level_s: levelTime(r),
			loop: r.loops,
			control_rms_g: r.controlRms === null ? null : round(r.controlRms, 3),
			reference_rms_g: round(referenceRms, 3),
			control_error_db: controlErrDb === null ? null : round(controlErrDb, 2),
			drive_rms_v: r.driveRms === null ? null : round(r.driveRms, 4),
			lines: { in_band: L.f.length, alarm: r.alarmLines, abort: r.abortLines },
			channels,
			alarms,
			views: [
				{ view: 'spectrum', title: 'Control', x: freq, y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' }, series: controlSeries, link: 'frequency' },
				{
					view: 'spectrum',
					title: 'Drive',
					x: freq,
					y: { label: 'PSD', unit: 'V²/Hz', scale: 'log' },
					series: r.drivePsd ? [stepped('Drive', 'drive', r.drivePsd.slice())] : [],
					link: 'frequency'
				},
				{ view: 'reading', title: 'Run', rows: readings }
			]
		};
	}

	function needRun(): RandomRun {
		if (!random) refuse('refused', 'not_configured', 'Random is not configured; configure a test first.');
		return random;
	}

	function notWhileLive(what: string) {
		if (random && isLive()) refuse('refused', 'run_active', `Run ${random.id} is ${random.state}; stop it before ${what}.`, { run_id: random.id });
		notWhileShock(what);
	}

	function notWhileShock(what: string) {
		const id = shock.liveId() ?? srs.liveId() ?? sine.liveId() ?? twr.liveId() ?? explorer.liveId() ?? recorder.liveId() ?? mixed.liveId() ?? mimoShock.liveId() ?? mimoSine.liveId() ?? mimoMixed.liveId() ?? modalTest.liveId() ?? mimoTwr.liveId() ?? modelFinder.liveId();
		if (id) refuse('refused', 'run_active', `Run ${id} is live; stop it before ${what}.`, { run_id: id });
	}

	function notWhileSim() {
		if (simRun) refuse('refused', 'run_active', `Simulation ${simRun.id} is running; stop it first.`, { run_id: simRun.id });
	}

	function wrongState(r: RandomRun, verb: string): never {
		refuse('refused', 'wrong_state', `${verb} does not apply while the run is ${r.state} (${r.phase.replaceAll('_', ' ')}).`, { state: r.state, phase: r.phase });
	}

	const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
	const busy = (r: RandomRun) => r.state === 'running' || r.state === 'review' || r.state === 'stopping';

	return {
		hello: { type: 'hello', protocol: 'sds/1', service: 'control', version: '0.1.0-mock' },
		latencyMs: () => 25,
		setAgentSeat: (seat) => {
			options.agentSeat = seat;
			sessionChanged();
		},
		returnSeat: () => {
			if (!agentHold) return;
			const by = agentHold.handedBy;
			agentHold = null;
			seat = by.conn ? { conn: by.conn, name: by.name, lease: by.lease } : null;
			sessionChanged();
		},
		claimsWhileAgent: () => claimsWhileAgent,
		attach: (c) => {
			connections.add(c);
			names.set(c, `client ${++clients}`);
		},
		detach: (c) => {
			connections.delete(c);
			subs.delete(c);
			shock.detach(c);
			srs.detach(c);
			sine.detach(c);
			mixed.detach(c);
			twr.detach(c);
			explorer.detach(c);
			recorder.detach(c);
			mimoShock.detach(c);
			mimoSine.detach(c);
			mimoTwr.detach(c);
			mimoMixed.detach(c);
			modalTest.detach(c);
			if (agentHold?.handedBy.conn === c) agentHold.handedBy.conn = null;
			if (seat?.conn === c) {
				// The mock cannot tell a clean close from a drop, so every close is treated as a
				// drop: the run goes on, and the seat is kept (absent) for the timeout. A claim
				// without the lease still takes it, as it does from a vanished holder.
				seat.conn = null;
				armSeatClock();
				sessionChanged();
			}
		},
		methods: gated({
			...shock.methods,
			...srs.methods,
			...sine.methods,
			...mixed.methods,
			...twr.methods,
			...explorer.methods,
			...recorder.methods,
			...mimoShock.methods,
			...mimoSine.methods,
			...mimoTwr.methods,
			...mimoMixed.methods,
			...modalTest.methods,
			...modelFinder.methods,
			// Station calibration drives the station against a reference meter: the mock has
			// neither, so it holds no calibration and no records.
			'calibrate.state': () => ({ run_id: null, state: 'none' }),
			'calibrate.records': () => ({ records: [], simulated: [], unusable: [] }),
			'calibrate.plan': () => {
				throw new MockError('refused', 'This demonstration service calibrates nothing: connect the control service to calibrate a station.');
			},
			'calibrate.configure': () => {
				throw new MockError('refused', 'This demonstration service calibrates nothing: connect the control service to calibrate a station.');
			},
			// Sensor calibration compares two gauges on a shaker: the mock has none, so it holds no
			// sensor calibration.
			'calibrate.sensor.state': () => ({ run_id: null, state: 'none' }),
			'calibrate.sensor.configure': () => {
				throw new MockError('refused', 'This demonstration service calibrates nothing: connect the control service to calibrate a sensor.');
			},
			// Playback reads a drive folder from the disk of the computer that runs the test: the
			// mock has none, so it holds no run and checks no drive.
			'playback.state': () => ({ run_id: null, state: 'unconfigured' }),
			'playback.config': () => ({ run_id: null, config: null, check: null, derived: null }),
			'playback.log': () => ({ entries: [], next: 0 }),
			'playback.configure': () => {
				throw new MockError('refused', 'This demonstration service reads no drive files: connect the control service to check and play one.');
			},
			// The law catalog holds both shock worlds, Sine's and TWR's: each lists its own, and a law
			// file goes to the world it implements (the mock tells an SRS, a Sine or a TWR law file by
			// its name).
			'laws.list': (params, conn) => {
				const world = params.world;
				const classical = (shock.methods['laws.list'](params, conn) as { laws: unknown[] }).laws;
				const all = world === undefined || world === null;
				return {
					laws: [...classical, ...(all || world === 'single' ? mixed.floorLaws() : []), ...(all || world === 'shock_srs' ? srs.laws() : []), ...(all || world === 'sine' ? sine.laws() : []), ...(all || world === 'twr' ? twr.laws() : []), ...(all || world === 'shock_mimo' ? mimoShock.laws() : []), ...(all || world === 'sine_mimo' ? mimoSine.laws() : []), ...(all || world === 'twr_mimo' ? mimoTwr.laws() : []), ...(all || world === 'mimo' ? mimoMixed.floorLaws() : [])],
					problems: []
				};
			},
			'laws.import': (params, conn) => {
				const name = typeof params.path === 'string' ? (params.path.split(/[\\/]/).pop() ?? '') : '';
				if (/mimo[-_]?twr|twr[-_]?mimo/i.test(name)) return mimoTwr.methods['laws.import'](params, conn);
				if (/twr/i.test(name)) return twr.methods['laws.import'](params, conn);
				if (/sine/i.test(name)) return sine.methods['laws.import'](params, conn);
				return /srs/i.test(name) ? srs.methods['laws.import'](params, conn) : shock.methods['laws.import'](params, conn);
			},
			// ---- sim.* (superseded for running tests; kept for the Simulate workspace) ----------
			'sim.profiles': () => ({ profiles: PROFILES.map(({ id, title, summary }) => ({ id, title, summary })) }),
			'sim.state': () => ({ state: simState, run_id: simRun?.id ?? lastSimId }),
			'sim.start': (params) => {
				if (simRun) throw new MockError('refused', 'A simulation is already running; stop it before starting another.');
				if (random && isLive()) refuse('refused', 'run_active', `Run ${random.id} holds the station; stop it before starting a simulation.`, { run_id: random.id });
				notWhileShock('starting a simulation');
				const profile = PROFILES.find((p) => p.id === params.profile);
				if (!profile) throw new MockError('not_found', `No profile named "${String(params.profile)}"; sim.profiles lists them.`);
				const level = Number(params.level_db);
				if (!Number.isFinite(level) || level < -24 || level > 6) {
					throw new MockError('bad_request', 'Level must be between -24 and +6 dB.');
				}
				const runSpeed = params.speed === 0 ? 0 : 1;
				const id = `sim-${String(++simCount).padStart(4, '0')}`;
				lastSimId = id;
				simState = 'running';
				simRun = { id, profile, targetDb: level, speed: runSpeed, elapsed: 0, frames: 0, timer: setInterval(simTick, FRAME_MS) };
				return { run_id: id };
			},
			'sim.stop': () => {
				if (simRun) simFinish(simRun);
				return { state: simState };
			},

			// ---- controller and observers -------------------------------------------------------
			// The mock runs no series: the board opens with none loaded.
			'series.status': () => ({ state: 'none', name: null, digest: null, step: null, steps: [], runs: { done: 0, of: 0 }, stops: 0, model: null, untouched: null, stop: null, to_sign: null, started_unix: null, started_by: null, signatures: [], folder: null, given: null, saved: [] }),
			'session.state': (_params, conn): SessionState => ({
				role: seat?.conn === conn ? 'controller' : 'observer',
				controller: seatView(),
				orphan_s: orphanS(),
				heartbeat_s: HEARTBEAT_S,
				timeout_s: timeoutS,
				...(holderMembers() as Partial<SessionState>),
				...(options.agentSeat ? { agent_seat: options.agentSeat } : {})
			}),
			'session.claim': (params, conn) => {
				if (params.name !== undefined && (typeof params.name !== 'string' || !params.name)) refuse('bad_request', 'bad_params', '"name" must be a non-empty string.', { param: 'name' });
				if (agentHold) {
					claimsWhileAgent++;
					return takeBack(conn, params.name as string | undefined);
				}
				// The holder's own lease moves the seat to a new connection even while the old one is
				// still present: the same screen, back before the service saw it go.
				if (seat?.conn && seat.conn !== conn && seat.conn !== AGENT && params.lease === seat.lease) {
					seat = { conn, name: typeof params.name === 'string' ? params.name : seat.name, lease: seat.lease };
					disarmSeatClock();
					sessionChanged();
					return { role: 'controller', lease: seat.lease, resumed: true, heartbeat_s: HEARTBEAT_S, timeout_s: timeoutS };
				}
				if (seat?.conn && seat.conn !== conn) {
					refuse('refused', 'controller_held', `Another client controls this service (${seat.name}). Close that client, or wait for it to release control.`, { holder: seat.name });
				}
				if (seat?.conn === conn) return { role: 'controller', lease: seat.lease, resumed: false, heartbeat_s: HEARTBEAT_S, timeout_s: timeoutS };
				const resumed = seat !== null && seat.conn === null && params.lease === seat.lease;
				const lease = resumed && seat ? seat.lease : `L-${++leases}`;
				seat = { conn, name: typeof params.name === 'string' ? params.name : (names.get(conn) ?? 'client'), lease };
				disarmSeatClock();
				sessionChanged();
				return { role: 'controller', lease, resumed, heartbeat_s: HEARTBEAT_S, timeout_s: timeoutS };
			},
			'seat.clients': () => ({ enabled: options.agentSeat?.enabled ?? false, site_ceiling: options.agentSeat?.ceiling ?? 0, listen: null, clients: options.agentClients ?? [], walk_away: false, notify: [] }),
			'seat.hand_off': (params, conn): SessionState => {
				own(conn);
				if (typeof params.to !== 'string' || !params.to) refuse('bad_request', 'bad_params', '"to" must name a connected agent client.', { param: 'to' });
				const level = typeof params.level === 'number' ? params.level : -1;
				if (level > (options.agentSeat?.ceiling ?? 0)) refuse('refused', 'above_site_ceiling' as RefusalReason, `Level ${level} is above the site's ceiling (${options.agentSeat?.ceiling ?? 0}).`);
				const by = seat as { conn: MockConnection | null; name: string; lease: string };
				agentHold = { level, scope: String(params.scope), stop_on: Array.isArray(params.stop_on) ? (params.stop_on as string[]) : [], handedBy: { ...by } };
				seat = { conn: AGENT, name: params.to as string, lease: `L-${++leases}` };
				sessionChanged();
				return { role: 'observer', controller: seatView(), orphan_s: orphanS(), heartbeat_s: HEARTBEAT_S, timeout_s: timeoutS, ...(holderMembers() as Partial<SessionState>), ...(options.agentSeat ? { agent_seat: options.agentSeat } : {}) };
			},
			'seat.take_back': (params, conn) => {
				if (!agentHold) refuse('refused', 'not_controller', 'No agent client holds the seat.');
				return takeBack(conn, params.name as string | undefined);
			},
			'session.release': (_params, conn) => {
				if (seat?.conn === conn) {
					seat = null;
					disarmSeatClock();
					if (anyLive()) armSeatClock();
					sessionChanged();
				}
				return { role: 'observer', orphan_s: orphanS() };
			},

			// ---- stations -----------------------------------------------------------------------
			'station.list': () => stationList(),
			'station.addresses': (params, conn) => {
				own(conn);
				notWhileLive('changing the station');
				const bad = (message: string): never => refuse('bad_request', 'bad_params', message, { param: 'addresses' });
				if (params.kind !== 'lanxi') refuse('bad_request', 'bad_params', 'Only LAN-XI modules are added by address.', { param: 'kind' });
				const given = Array.isArray(params.addresses) ? params.addresses : bad('"addresses" is a list of the modules\' addresses.');
				if (given.length > 16) bad(`The list holds 16 LAN-XI addresses at most, not ${given.length}.`);
				const next = given.map((a) => lanxiAddress(a) ?? bad(`"${String(a)}" is not a LAN-XI module's address: give its IPv4 address, with a port only where it is not 80.`));
				const twice = next.find((a, i) => next.indexOf(a) !== i);
				if (twice) bad(`${twice} is in the list twice.`);
				const used = selection.kind === 'lanxi' ? selection.devices.find((d) => !next.includes(d)) : undefined;
				if (used) bad(`The module at ${used} is in the selected station; select another before taking its address off the list.`);
				lanxiAddresses = next;
				broadcast('station.changed', stationList() as unknown as Record<string, unknown>);
				return stationList();
			},
			'station.select': (params, conn) => {
				own(conn);
				notWhileLive('changing the station');
				const kind = params.kind;
				if (kind === 'sim') {
					simModels = simModelsOf(params.simulator);
					selection = { kind: 'sim', devices: [] };
				} else if (kind === 'ni') {
					if (params.simulator !== undefined && params.simulator !== null) {
						refuse('bad_request', 'bad_params', "The simulator's models are set with the simulator, not with NI.", { param: 'simulator' });
					}
					const devices = params.devices;
					if (!Array.isArray(devices) || devices.length === 0 || !devices.every((d) => typeof d === 'string')) {
						refuse('bad_request', 'bad_params', 'Selecting NI hardware needs at least one device.', { param: 'devices' });
					}
					if (!niInstalled) refuse('refused', 'ni_driver_unavailable', niStation().unavailable?.message ?? 'NI-DAQmx is not installed.');
					const found = scan.map((d) => d.id);
					const missing = (devices as string[]).filter((d) => !found.includes(d));
					if (missing.length > 0) {
						refuse('refused', 'devices_absent', `Selected device not present: ${missing.join(', ')}. The scan reports ${found.join(', ')}.`, { missing, found });
					}
					selection = { kind: 'ni', devices: [...(devices as string[])] };
				} else if (kind === 'dt9837') {
					if (params.simulator !== undefined && params.simulator !== null) {
						refuse('bad_request', 'bad_params', "The simulator's models are set with the simulator, not with the DT9837A.", { param: 'simulator' });
					}
					const devices = params.devices;
					if (!Array.isArray(devices) || devices.length !== 1 || typeof devices[0] !== 'string') {
						refuse('bad_request', 'bad_params', 'Selecting the DT9837A needs exactly one device.', { param: 'devices' });
					}
					const station = dt9837Station();
					if (!station.available) refuse('refused', 'dt9837_driver_unavailable', station.unavailable?.message ?? 'The DT9837A driver is not installed.');
					const id = (devices as string[])[0];
					const found = dtScan.map((d) => d.id);
					if (!found.includes(id)) refuse('refused', 'devices_absent', `Selected device not present: ${id}. The scan reports ${found.join(', ')}.`, { missing: [id], found });
					selection = { kind: 'dt9837', devices: [id], acknowledged: params.acknowledge_experimental === true };
				} else if (kind === 'lanxi') {
					const devices = params.devices;
					if (!Array.isArray(devices) || devices.length === 0) refuse('bad_request', 'bad_params', 'Selecting LAN-XI modules names the address of each.', { param: 'devices' });
					const ids = (devices as unknown[]).map((d) => lanxiAddress(d) ?? refuse('bad_request', 'bad_params', 'A LAN-XI module is selected by its address.', { param: 'devices' }));
					const given = (params.ptp ?? null) as Partial<PtpChoice> | null;
					if (given && ids.length === 1) refuse('bad_request', 'bad_params', 'One LAN-XI module keeps its own time; "ptp" is for several.', { param: 'ptp' });
					const ptp: PtpChoice = { domain: 45, switch: 'ptp', ...given };
					if (!Number.isInteger(ptp.domain) || ptp.domain < 0 || ptp.domain > 127) refuse('bad_request', 'bad_params', 'The PTP domain is a whole number from 0 to 127.', { param: 'ptp.domain' });
					const on = ids.map((id) => lanxiAt(id) ?? refuse('refused', 'lanxi_no_answer', `no LAN-XI module answers at ${id}: connection timed out.`, { address: id }));
					if (new Set(on.map((d) => d.simulated)).size > 1) refuse('refused', 'mixed_simulated_and_real', 'An emulated LAN-XI module and a physical one cannot be in one run.');
					for (const d of on) if (d.in_use) refuse('refused', 'hardware_busy', `The LAN-XI module at ${d.id} is in use: another program has it (${d.in_use}).`, { device: d.id });
					const experimental = on.some((d) => d.experimental);
					const acknowledged = params.acknowledge_experimental === true;
					if (experimental && !acknowledged) {
						refuse('refused', 'experimental_not_acknowledged', `${ids.join(', ')} is an experimental station of physical LAN-XI modules: confirm it before selecting it.`, { device: ids.join(', ') });
					}
					for (const id of ids) if (!lanxiAddresses.includes(id)) lanxiAddresses.push(id);
					selection = { kind: 'lanxi', devices: ids, acknowledged: experimental && acknowledged, ...(ids.length > 1 ? { ptp } : {}) };
				} else {
					refuse('bad_request', 'bad_params', `"kind" is "sim", "ni", "dt9837" or "lanxi", not ${JSON.stringify(kind)}.`, { param: 'kind' });
				}
				broadcast('station.changed', stationList() as unknown as Record<string, unknown>);
				broadcast('channels.changed', channelsResult());
				return { selected: selected() };
			},

			// ---- the channel table --------------------------------------------------------------
			'channels.get': () => channelsResult(),
			'channels.set': (params, conn) => {
				const p = params as unknown as ChannelsSetParams;
				if (!Array.isArray(p.channels) || typeof p.revision !== 'number') {
					refuse('bad_request', 'bad_params', 'A table edit names the revision it was made from and carries its rows.', { param: Array.isArray(p.channels) ? 'revision' : 'channels' });
				}
				const bad = badRowParam(p.channels);
				if (bad) refuse('bad_request', 'bad_params', `A channel row is not well formed at ${bad}.`, { param: bad });
				const source = p.source ?? null;
				if (source !== null && (typeof source !== 'object' || (source.kind !== 'project' && source.kind !== 'file') || typeof source.name !== 'string' || !source.name.trim())) {
					refuse('bad_request', 'bad_params', '"source" is {"kind": "project" or "file", "name": the table\'s or the file\'s name}.', { param: 'source' });
				}
				const report = validateTable(p.channels, selection, scanOf(selection.kind));
				if (p.dry_run) return { revision, report };
				own(conn);
				notWhileLive('changing the channel table');
				if (p.revision !== revision) {
					refuse('refused', 'stale_revision', `The table changed since revision ${p.revision} (it is now ${revision}); read it again and review the change before sending.`, {
						current: revision,
						provided: p.revision
					});
				}
				if (report.errors.length > 0) {
					refuse('bad_request', 'table_invalid', `The channel table has ${report.errors.length} error(s), so it was not written.`, { ...report });
				}
				rows = structuredClone(p.channels);
				revision += 1;
				const now = Date.now() / 1000;
				restored = source ? { source: source.kind, name: source.name.trim(), at_unix: now, at: utcWords(now) } : null;
				broadcast('channels.changed', channelsResult());
				return { revision, report };
			},
			'channels.apply': (params, conn) => {
				if (typeof params.revision !== 'number') refuse('bad_request', 'bad_params', 'Applying a table names the revision the operator was shown.', { param: 'revision' });
				own(conn);
				notWhileLive('applying the channel table');
				if (params.revision !== revision) {
					refuse('refused', 'stale_revision', `The table changed since revision ${String(params.revision)} (it is now ${revision}); read it again and review it before applying.`, { current: revision, provided: params.revision });
				}
				if (!restored) refuse('refused', 'nothing_to_apply', `The channel table (revision ${revision}) is not a restored table; it is already applied.`);
				const report = tableReport();
				if (report.errors.length > 0) refuse('bad_request', 'table_invalid', `The channel table has ${report.errors.length} error(s), so it cannot be applied.`, { ...report });
				const applied = { ...(restored as RestoredTable) };
				restored = null;
				broadcast('channels.changed', channelsResult());
				return { revision, applied, report };
			},

			// ---- Random -------------------------------------------------------------------------
			'random.configure': (params, conn) => {
				if (!isObject(params.config)) refuse('bad_request', 'bad_params', 'Configuring needs a test configuration.', { param: 'config' });
				const config = params.config as unknown as RandomConfig;
				for (const key of ['profile', 'acquisition', 'schedule'] as const) {
					if (!isObject(config[key])) refuse('bad_request', 'bad_params', `the configuration has no "${key}".`, { param: `config.${key}` });
				}
				const table = tableReport();
				const checked = checkConfig(config, rows);
				if (params.dry_run === true) {
					const derived = table.errors.length > 0 ? null : checked.derived;
					return {
						errors: [...table.errors, ...checked.errors],
						warnings: [...table.warnings, ...checked.warnings],
						derived,
						views: derived ? referenceViews(config, derived) : []
					};
				}
				own(conn);
				notWhileLive('configuring');
				if (table.errors.length > 0) refuse('bad_request', 'table_invalid', `The channel table has ${table.errors.length} error(s) on this station.`, { ...table });
				if (checked.errors.length > 0 || !checked.derived) {
					refuse('bad_request', 'config_invalid', `The configuration has ${checked.errors.length} error(s).`, { errors: checked.errors, warnings: checked.warnings });
				}
				random = newRun(config, checked.derived);
				log = [];
				addLog('state', `configured "${config.title}" on ${random.station.class}`);
				stateChanged(true);
				return { state: stateOf(random), derived: checked.derived, warnings: checked.warnings };
			},
			'random.arm': (params, conn) => {
				own(conn);
				const r = needRun();
				const ack = params.override_ack;
				if (ack !== undefined && (typeof ack !== 'string' || ack.trim() === '')) {
					refuse('bad_request', 'bad_params', "An override acknowledgement is the operator's own words; it cannot be empty.", { param: 'override_ack' });
				}
				if (r.state === 'finished') refuse('refused', 'run_finished', 'This run has finished; reset or configure again to run.', { outcome: r.end?.outcome });
				notWhileLive('arming again');
				notWhileSim();
				if (ack !== undefined && r.state !== 'blocked') refuse('refused', 'override_not_needed', 'The run is not blocked by feasibility; arm without an acknowledgement.');
				if (params.above_spec_confirmed === true && r.derived.above_spec && !r.aboveSpecConfirmed) {
					r.aboveSpecConfirmed = true;
					addLog('note', `confirmed by ${clientName(conn)}: ${r.derived.above_spec.message}`);
				}
				arm(r, ack as string | undefined, clientName(conn));
				stateChanged();
				return stateOf(r);
			},
			'random.start': (_params, conn) => {
				own(conn);
				const r = needRun();
				if (r.state === 'finished') refuse('refused', 'run_finished', 'This run has finished; reset or configure again to run.', { outcome: r.end?.outcome });
				if (busy(r)) notWhileLive('starting again');
				notWhileShock('starting');
				notWhileSim();
				if (r.state === 'configured' || r.state === 'blocked') arm(r, undefined);
				start(r);
				stateChanged();
				return stateOf(r);
			},
			'random.proceed': (_params, conn) => {
				own(conn);
				const r = needRun();
				if (r.state !== 'review') wrongState(r, 'Proceeding');
				addLog('note', `${clientName(conn)} reviewed system identification and proceeded`);
				engage(r);
				stateChanged();
				return stateOf(r);
			},
			'random.level': (params, conn) => {
				own(conn);
				const r = needRun();
				const hasDelta = typeof params.delta_db === 'number' && Number.isFinite(params.delta_db);
				const hasTo = typeof params.to_db === 'number' && Number.isFinite(params.to_db);
				if (hasDelta === hasTo) refuse('bad_request', 'bad_params', 'A level change gives either a step in dB or a level of the schedule.', { param: 'delta_db' });
				if (r.mode !== 'manual') refuse('refused', 'manual_mode_required', 'Level changes need the manual ladder; switch the ladder to manual first.', { mode: r.mode });
				if (!DRIVING.includes(r.phase)) wrongState(r, 'A level change');
				const levels = r.config.schedule.levels.map((l) => l.db);
				let target: number;
				if (hasTo) {
					const i = levels.findIndex((l) => Math.abs(l - (params.to_db as number)) < 1e-9);
					if (i < 0) refuse('bad_request', 'not_a_rung', `${params.to_db} dB is not a level of the schedule (${levels.join(', ')} dB).`, { levels_db: levels });
					r.levelIndex = i;
					target = levels[i];
				} else {
					target = Math.min(levels[levels.length - 1], Math.max(levels[0], r.target + (params.delta_db as number)));
				}
				command(r, target);
				settle(r);
				stateChanged();
				return { level_db: round(target, 2) };
			},
			'random.mode': (params, conn) => {
				own(conn);
				const r = needRun();
				const mode = params.mode;
				if (mode !== 'auto' && mode !== 'manual') refuse('bad_request', 'bad_params', '"mode" is "auto" or "manual".', { param: 'mode' });
				if (mode === r.mode) return { mode };
				r.mode = mode;
				addLog('note', `ladder mode ${mode}`);
				if (mode === 'auto' && DRIVING.includes(r.phase)) {
					// resume from the present level: on a level of the schedule, hold it out; between
					// two, hold the lower one's dwell and then move to the one above
					const levels = r.config.schedule.levels.map((l) => l.db);
					const on = levels.findIndex((l) => Math.abs(l - r.target) < 1e-9);
					const above = levels.findIndex((l) => l > r.target + 1e-9);
					r.levelIndex = on >= 0 ? on : above > 0 ? above - 1 : above === 0 ? 0 : levels.length - 1;
					r.atLevelT = 0;
					settle(r);
				}
				stateChanged(true);
				return { mode };
			},
			// Stop and abort are open to every connection, controller or observer: they only ever
			// end a run, and the service listens on loopback only (PROTOCOL.md, "Controller and
			// Observers"). The log and the end message name who sent them.
			'random.stop': (_params, conn) => {
				if (random && isLive()) {
					random.endedBy = clientName(conn);
					addLog('note', `stop requested by ${random.endedBy}`);
					requestStop(random, 'operator_stop');
				}
				return stateOf(random);
			},
			'random.abort': (_params, conn) => {
				if (random && isLive()) {
					random.endedBy = clientName(conn);
					addLog('note', `abort requested by ${random.endedBy}`);
					finish(random, 'operator_abort', 'aborted');
				}
				return stateOf(random);
			},
			'random.reset': (_params, conn) => {
				own(conn);
				const r = needRun();
				if (busy(r)) notWhileLive('resetting');
				if (r.timer) clearInterval(r.timer);
				random = newRun(r.config, checkConfig(r.config, rows).derived ?? r.derived);
				log = [];
				addLog('state', `reset; configured "${r.config.title}" again`);
				stateChanged(true);
				return stateOf(random);
			},
			'random.clear': (_params, conn) => {
				own(conn);
				if (random && busy(random)) notWhileLive('clearing');
				random = null;
				log = [];
				stateChanged(true);
				return stateOf(null);
			},
			'random.state': () => stateOf(random),
			'random.subscribe': (params, conn) => {
				const result = subscribe(params);
				if (result.default) subs.delete(conn);
				else subs.set(conn, { rate: result.rate_hz, plots: result.plots ?? [], last: 0 });
				// A plot added mid-run, or a window opened after the run, fills at once.
				const r = random;
				if (!result.default && r && r.lines && r.t !== null) {
					setTimeout(() => {
						const sub = subs.get(conn);
						if (!sub || random !== r) return;
						sub.last = Date.now();
						conn.emit('random.data', data(r, live(r), sub.plots) as unknown as Record<string, unknown>);
					}, 30);
				}
				return result;
			},
			'random.config': () =>
				random
					? { run_id: random.id, config: random.config, derived: random.derived, views: referenceViews(random.config, random.derived) }
					: { run_id: null, config: null, derived: null, views: [] },
			'random.log': (params) => {
				const since = typeof params.since === 'number' ? Math.max(0, Math.floor(params.since)) : 0;
				return { entries: log.slice(since), next: log.length };
			}
		})
	};
}
