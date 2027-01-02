/**
 * MIMO TWR in mock mode (PROTOCOL.md, "MIMO TWR"): a made-up run that walks every state the screens
 * show. Configure and its dry run check what the section names; Start identifies the structure,
 * predicts what the drives can reach and holds where a control cannot reach its reference; the
 * ladder climbs while each control's error falls play by play, full level passes, and the repeats
 * play. The setup's shape picks the story:
 *
 * - As many controls as drives, or fewer: every control is reachable; the run goes to review after
 *   the prediction, and passes each rung within a few plays.
 * - More controls than drives: every second control has a part of its reference no drive can reach,
 *   over its gate, and the run holds (`prediction_hold`) until each held control has its choice.
 *
 * A host option ends a run on its second rung: on the first control's envelope (`envelope`) or on
 * the first limit channel's peak (`limit`). A law file imported here is not checked, so an arm on a
 * hardware station refuses it; a law that does not accept the setup's shape, or whose record cap the
 * setup is over, is named by the dry run and refused by configure and arm.
 *
 * Reference sets are not in the section's methods yet: `mimo_twr.reference.import` takes a path and
 * answers with a made-up set (its rate from a `<n>hz` in the name, else 8192 Hz). Nothing here is a
 * measurement: the numbers are made up so that every screen can be reached.
 */

import { offLists } from './shared';
import type { ChannelRow, DataSource, LogEntry, LogKind, RefusalReason, RunRecordRef, Series, SpectrumView, StationRef, View } from '../types';
import type { MimoShape } from '../mimo';
import type {
	MimoTwrChannelVerdict,
	MimoTwrConfig,
	MimoTwrControlPrediction,
	MimoTwrDerived,
	MimoTwrEnd,
	MimoTwrIdentificationFacts,
	MimoTwrLawEntry,
	MimoTwrOutcome,
	MimoTwrPhase,
	MimoTwrPlayKind,
	MimoTwrPlayRow,
	MimoTwrPrediction,
	MimoTwrQuantity,
	MimoTwrReferenceFacts,
	MimoTwrReportItem,
	MimoTwrRunState,
	MimoTwrState,
	MimoTwrSubscribePlot,
	MimoTwrTrip,
	MimoTwrUnseenHold,
	MimoTwrUnseenHoldChoice
} from '../mimoTwr';
import { MIMO_TWR_CHECK_VERSION, MIMO_TWR_DEFAULT_LIMITS, MIMO_TWR_DEFAULT_TOLERANCES } from '../mimoTwr';
import { controlErrorView } from './controlError';
import { MockError, type MockConnection, type MockMethod } from './socket';

export interface MimoTwrMockHost {
	speed: number;
	timeoutS: number;
	own(conn: MockConnection): void;
	hasController(): boolean;
	otherRun(): string | null;
	broadcast(topic: string, data: Record<string, unknown>): void;
	rows(): ChannelRow[];
	station(): { source: DataSource; ref: StationRef };
	/** The simulator structure the station names; null on hardware or when none is chosen. */
	structure?(): string | null;
	clientName(conn: MockConnection): string;
	/** The run's second rung trips: on the first control's envelope, or on the first limit channel's peak. */
	trip?: 'envelope' | 'limit';
	/** The run's record: refused at arm or start (`unwritable`), or a stream stops while it runs (`problem`). */
	record?: 'unwritable' | 'problem';
	/** Where a run's folder goes, by its id. */
	recordFolder?(runId: string): string;
}

export interface MimoTwrMock {
	methods: Record<string, MockMethod>;
	isLive(): boolean;
	liveId(): string | null;
	detach(conn: MockConnection): void;
	seatExpired(): void;
	laws(): MimoTwrLawEntry[];
}

const TICK_MS = 50;
const LIVE_MS = 200;
/** Run seconds the identification and the prediction take here, whatever the setup says. */
const SYSID_S = 1.5;
const PREDICT_S = 0.4;
/** Run seconds a play takes here, and the pause between plays. */
const PLAY_S = 0.8;
const GAP_S = 0.2;
const LIVE: MimoTwrRunState[] = ['armed', 'running', 'held', 'review', 'stopping'];
/** A law file's call carries at most this many samples (PROTOCOL.md, "MIMO TWR Configuration"). */
const CALL_CAP = 4194304;
/** A built-in law's whole record. */
const BUILTIN_CAP = 16777216;
const MAX_FRAMES = 1 << 20;

function refuse(code: 'refused' | 'bad_request' | 'not_found', reason: string, message: string, detail?: Record<string, unknown>): never {
	throw new MockError(code, message, reason as RefusalReason, detail);
}

const round = (v: number, d = 3) => Math.round(v * 10 ** d) / 10 ** d;
const isObject = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const pow2 = (n: number) => 2 ** Math.ceil(Math.log2(Math.max(2, n)));

export function shapeOf(controls: number, drives: number): MimoShape {
	return controls === drives ? 'square' : controls > drives ? 'more_controls_than_drives' : 'fewer_controls_than_drives';
}

// ---------------------------------------------------------------------------------------------
// The law catalog of the twr_mimo world: the three built-ins as the laws crate declares them

const GAIN = { key: 'gain', label: 'Gain', help: "The share of each play's correction applied to the next drive, 0.05 to 1. Lower is slower and more forgiving of an identification error.", kind: 'number', unit: '', min: 0.05, max: 1, step: 0.01, default: 0.5 } as const;
const START = { key: 'start_scale_db', label: 'First drive scale', help: "The first drive's back-off from the model's inverse of the reference, dB.", kind: 'number', unit: 'dB', min: -12, max: 0, step: 0.5, default: 0 } as const;
const LINE = { key: 'max_db_per_play', label: 'Line growth limit', help: "The most a line's drive may grow in one play, dB, across the drives together.", kind: 'number', unit: 'dB', min: 1, max: 9, step: 0.5, default: 6 } as const;
const PEAK = { key: 'max_peak_db_per_play', label: 'Peak growth limit', help: "The most each drive's peak may grow in one play, dB.", kind: 'number', unit: 'dB', min: 1, max: 12, step: 0.5, default: 6 } as const;
const FLOOR = { key: 'growth_floor_db', label: 'Growth floor', help: "How far under the drive's largest line a line may always grow to, dB, so a line the mask has just admitted is not held at zero.", kind: 'number', unit: 'dB', min: 10, max: 120, step: 1, default: 40 } as const;
/** `matrix`'s growth limits as the laws crate declares them: 120 dB a line and a peak, where neither binds, and a 40 dB floor. */
const MATRIX_LINE = { ...LINE, max: 120, default: 120 } as const;
const MATRIX_PEAK = { ...PEAK, max: 120, default: 120 } as const;
const VALUES: MimoTwrLawEntry['diagnostics'] = [
	{ key: 'corrected_lines', label: 'Lines corrected', unit: '', help: 'Record lines the law changed on this call.', layout: null },
	{ key: 'clamped_lines', label: 'Lines clamped', unit: '', help: 'Record lines whose growth hit the line growth limit on this call.', layout: null },
	{ key: 'peak_scale', label: 'Peak scale', unit: '', help: "The smallest factor a drive's step was scaled by to meet the peak growth limit, 1 where none was.", layout: null },
	{ key: 'dropped_lines', label: 'Lines dropped', unit: '', help: "Record lines in the band the law left uncorrected on this call because the identification's matrix there gives no inverse; the drive in force is kept there.", layout: null }
];
const ALL_SHAPES: MimoShape[] = ['square', 'more_controls_than_drives', 'fewer_controls_than_drives'];

/** Why each simulator-only built-in never drives hardware, as the service says it. */
const SIMULATOR_ONLY_WHY: Record<string, string> = {
	gradient: "its first step is too small: it reaches full level but stays far over the gate.",
	paired: 'it ignores the coupling between pairs, so it fails on a coupled structure.'
};

/** A built-in's check as the service lists it: `matrix` arms on hardware as a built-in; `gradient` and `paired` never on hardware. */
function builtInCheck(id: string): MimoTwrLawEntry['check'] {
	const why = SIMULATOR_ONLY_WHY[id];
	return why
		? { status: 'built_in', date: null, tool_version: null, cases: [], hardware: false, message: `Built in, on the simulator only: ${why}` }
		: { status: 'built_in', date: null, tool_version: null, cases: [], hardware: true, message: 'Built in: cleared for hardware.' };
}

const builtIn = (id: string, summary: string, shapes: MimoShape[], params: MimoTwrLawEntry['params'], limits: string): MimoTwrLawEntry => ({
	id,
	world: 'twr_mimo',
	builtin: true,
	name: id,
	version: '0.1.0',
	author: 'Hertzforge',
	summary,
	sha256: null,
	check: builtInCheck(id),
	params,
	diagnostics: VALUES,
	shapes,
	needs: null,
	changes_model: false,
	max_record_len: MAX_FRAMES,
	segmented: true,
	limits
});

const BUILTINS: MimoTwrLawEntry[] = [
	builtIn(
		'matrix',
		'Corrects the drive between plays through the regularized inverse of the identification on every trusted line in the band (the inverse on a square setup, weighted least squares with more controls than drives, least norm with more drives), with a growth limit per line and on each drive\'s peak.',
		ALL_SHAPES,
		[
			{ ...GAIN, default: 0.25 },
			{ key: 'regularization', label: 'Regularization', help: '`tikhonov` shrinks every direction by s / (s^2 + mu^2), mu the floor times the band\'s largest singular value; `truncate` drops the directions under the largest over the condition limit.', kind: 'choice', options: ['tikhonov', 'truncate'], default: 'tikhonov' },
			{ key: 'floor', label: 'Tikhonov floor', help: "With `tikhonov`, mu as a fraction of the band's largest singular value, 0.01 to 0.3.", kind: 'number', unit: '', min: 0.01, max: 0.3, step: 0.01, default: 0.01 },
			{ key: 'floor_relative_to', label: 'Floor relative to', help: "With `tikhonov`, what the floor is a fraction of: `band`, the band's largest singular value, one mu on every line; or `line`, each line's own largest, so a weak line is regularized relative to itself.", kind: 'choice', options: ['band', 'line'], default: 'band' },
			{ key: 'condition_limit', label: 'Condition limit', help: 'With `truncate`, the largest ratio of the largest singular value to one kept, 10 to 10000.', kind: 'number', unit: '', min: 10, max: 10000, step: 10, default: 1000 },
			START,
			MATRIX_LINE,
			MATRIX_PEAK,
			FLOOR
		] as MimoTwrLawEntry['params'],
		'This law assumes the structure responds at test level as it did during the low-level identification. On a structure that changes with level it corrects toward the identified structure, not the one under test, and a resonance that has moved can be over- or under-driven. Where the identification is poorly conditioned the regularization limits the correction, so those frequencies may not reach the reference.'
	),
	builtIn(
		'gradient',
		'Corrects the drive between plays by a step along the adjoint of the identification on every trusted line in the band, scaled by the line\'s largest gain, so no inverse is formed and nothing is amplified where the setup is ill-conditioned.',
		ALL_SHAPES,
		[GAIN, START, LINE, PEAK, FLOOR] as MimoTwrLawEntry['params'],
		'No inverse is formed, so nothing is amplified where the setup is ill-conditioned, but it is slow in weak directions: a frequency where the drives barely reach the controls may take many plays to come up, or not come up within a rung\'s plays.'
	),
	builtIn(
		'paired',
		"Corrects each drive between plays from one paired control through that pair's own response, with no cross terms. Square and tall setups; a setup with more drives than controls is refused.",
		['square', 'more_controls_than_drives'],
		[
			GAIN,
			{ key: 'floor', label: 'Pair floor', help: "eps of each pair as a fraction of that pair's largest response in the band, squared, 0.01 to 0.3.", kind: 'number', unit: '', min: 0.01, max: 0.3, step: 0.01, default: 0.05 },
			{ key: 'pairing', label: 'Pairing', help: 'Which control each drive is paired with: `in_order` pairs drive j with control j; `spread` spreads the drives over the controls of a tall setup. The same on a square setup.', kind: 'choice', options: ['in_order', 'spread'], default: 'spread' },
			START,
			LINE,
			PEAK,
			FLOOR
		] as MimoTwrLawEntry['params'],
		"No model of the coupling between pairs: each drive is corrected from its own control through that pair's response only. It is for structures whose pairs are weakly coupled; on a strongly coupled structure it is expected to fail, which is what it is there to show. It refuses a setup with more drives than controls. It is the template to start a law from."
	)
];

/** A made-up SHA-256 for a path: 64 lowercase hex digits, the same for the same path. */
function hashOf(text: string): string {
	let h = 2166136261;
	let out = '';
	for (let k = 0; out.length < 64; k++) {
		for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619) >>> 0;
		h = Math.imul(h ^ k, 16777619) >>> 0;
		out += h.toString(16).padStart(8, '0');
	}
	return out.slice(0, 64);
}

/** The made-up reference set a path names; its columns' names and units. */
const SET_COLUMNS: [string, string][] = [
	['front_z', 'g'],
	['rear_z', 'g'],
	['left_y', 'g'],
	['right_y', 'g'],
	['cab_z', 'g'],
	['strain_1', 'ue'],
	['spare', 'g']
];

/** One column's record: two decaying bursts and a slow sway, at rest at both ends. */
function column(k: number, n: number, durS: number, scale: number): Float64Array {
	const y = new Float64Array(n);
	for (let i = 0; i < n; i++) {
		const t = (i / (n - 1)) * durS;
		const w = Math.sin((Math.PI * t) / durS) ** 2;
		const a = Math.exp(-(((t - durS * (0.3 + 0.05 * k)) / (durS * 0.06)) ** 2)) * Math.sin(2 * Math.PI * (18 + 3 * k) * t);
		const b = 0.6 * Math.exp(-(((t - durS * 0.68) / (durS * 0.09)) ** 2)) * Math.sin(2 * Math.PI * (41 - 2 * k) * t + k);
		const c = 0.25 * Math.sin(2 * Math.PI * (2.2 + 0.3 * k) * t);
		y[i] = scale * w * (a + b + c);
	}
	return y;
}

// ---------------------------------------------------------------------------------------------
// The run

interface Run {
	id: string;
	config: MimoTwrConfig;
	derived: MimoTwrDerived;
	set: MimoTwrReferenceFacts;
	law: MimoTwrLawEntry;
	state: MimoTwrRunState;
	phase: MimoTwrPhase;
	source: DataSource;
	station: StationRef;
	structure: string | null;
	controls: string[];
	monitors: string[];
	limits: string[];
	drives: string[];
	/** Each control's gate in force, percent. */
	gates: Map<string, number>;
	/** Controls judged against their reachable reference. */
	reachableOnly: Set<string>;
	levels: number[];
	rung: number | null;
	atRung: number;
	/** The rung passed and the run is on the repeats. */
	repeating: boolean;
	repeatsDone: number;
	ofRepeats: number | null;
	rows: MimoTwrPlayRow[];
	identification: MimoTwrIdentificationFacts | null;
	prediction: MimoTwrPrediction | null;
	t: number;
	phaseT: number;
	/** What plays when the pause ends: a correction, the passed drive again, or nothing (manual waits). */
	next: MimoTwrPlayKind | 'correction' | null;
	stopAfterPlay: boolean;
	alarm: boolean;
	end: MimoTwrEnd | null;
	timer: ReturnType<typeof setInterval> | null;
	record: RunRecordRef | null;
	lawMisses: number;
	/** The unseen drive's hold in force, as the service shows it. */
	unseenHold: MimoTwrUnseenHold | null;
}

export function createMimoTwrMock(host: MimoTwrMockHost): MimoTwrMock {
	let run: Run | null = null;
	/** Who sent the last stop, as the session names them. */
	let stopBy = 'a sender the run was not told of';
	let runCount = 0;
	let log: LogEntry[] = [];
	let lastKey = '';
	const sets = new Map<string, MimoTwrReferenceFacts>();
	const imported: MimoTwrLawEntry[] = [];
	const subs = new Map<MockConnection, { rate: number; plots: MimoTwrSubscribePlot[] }>();
	let liveTimer: ReturnType<typeof setInterval> | null = null;
	const isLive = () => run !== null && LIVE.includes(run.state);
	const laws = () => [...BUILTINS, ...imported];

	function addLog(kind: LogKind, text: string) {
		const e: LogEntry = { seq: log.length, at_unix: Date.now() / 1000, kind, text };
		log.push(e);
		if (run) host.broadcast('mimo_twr.log', { run_id: run.id, entries: [e] });
	}

	function playsOf(r: Run) {
		return {
			done: r.rows.length,
			at_rung: r.atRung,
			of_rung: r.config.ladder.max_plays_per_rung,
			repeats: r.repeatsDone,
			of_repeats: r.ofRepeats
		};
	}

	function stateOf(r: Run | null): MimoTwrState {
		if (!r) {
			// As the service sends it: every member, empty, and no station until a run is configured.
			return {
				run_id: null, state: 'unconfigured', phase: 'idle', title: '', source: null, station: null, structure: null, grid: null, clock: 'unknown',
				shape: null, controls: 0, drives: 0, limits: 0, monitors: 0, mode: 'auto', levels_db: [], level_db: null, rung: null,
				plays: { done: 0, at_rung: 0, of_rung: 0, repeats: 0, of_repeats: null }, progress: null, t_s: null, alarm: false,
				identification: null, prediction: null, segmenting: null, last_play: null, law: null, misses: 0, record: null, end: null,
				unseen_hold: null
			};
		}
		const started = r.state !== 'configured';
		return {
			run_id: r.id,
			state: r.state,
			phase: r.phase,
			title: r.config.title,
			source: r.source,
			station: r.station,
			structure: r.structure,
			grid: { ...r.derived.grid, actual: started },
			clock: started ? 'shared' : 'unknown',
			shape: shapeOf(r.controls.length, r.drives.length),
			controls: r.controls.length,
			drives: r.drives.length,
			limits: r.limits.length,
			monitors: r.monitors.length,
			mode: r.config.ladder.mode,
			levels_db: r.levels,
			...offLists(r.config.ladder),
			level_db: r.rung === null ? null : r.levels[r.rung],
			rung: r.rung,
			plays: playsOf(r),
			progress: null,
			t_s: round(r.t, 2),
			alarm: r.alarm,
			identification: r.identification,
			prediction: r.prediction,
			segmenting: r.derived.segmenting,
			last_play: r.rows.at(-1) ?? null,
			law: { id: r.law.id, name: r.law.name, version: r.law.version, sha256: r.law.sha256, params: { ...r.config.law.params } },
			misses: r.lawMisses,
			record: r.record ? { ...r.record } : null,
			end: r.end,
			unseen_hold: r.unseenHold
		};
	}

	function stateChanged(force = false) {
		const s = stateOf(run);
		const key = JSON.stringify({ ...s, t_s: null });
		if (!force && key === lastKey) return;
		lastKey = key;
		host.broadcast('mimo_twr.state', s as unknown as Record<string, unknown>);
	}

	function liveOf(r: Run) {
		const playing = r.phase === 'iterating' || r.phase === 'playing';
		const frames = r.derived.grid.record_len;
		return {
			run_id: r.id,
			source: r.source,
			state: r.state,
			phase: r.phase,
			mode: r.config.ladder.mode,
			t_s: round(r.t, 2),
			level_db: r.rung === null ? null : r.levels[r.rung],
			rung: r.rung,
			plays: playsOf(r),
			play: playing ? { index: r.rows.length, kind: r.phase === 'playing' ? 'repeat' : 'play', frames_done: Math.min(frames, Math.round((r.phaseT / PLAY_S) * frames)), frames } : null,
			last: r.rows.at(-1)?.verdict ?? null,
			views: playing ? r.controls.map((ch) => scopeView(r, ch)) : []
		};
	}

	/** Claim the run's folder at arm, or refuse the arm as the service does when it cannot be written. */
	function claimRecord(r: Run) {
		if (r.record) return;
		const folder = host.recordFolder?.(r.id) ?? `~/Hertzforge_Data/${r.id}`;
		if (host.record === 'unwritable') {
			const reason = 'Permission denied';
			refuse('refused', 'record_unwritable', `The run's record could not be written, so the run did not arm: ${folder} (${reason}). Choose a data folder that can be written.`, { path: folder, reason });
		}
		const streams = r.config.record?.streams === false ? 'off' : 'on';
		r.record = { folder, streams, problem: null };
		if (streams === 'off') addLog('record', "the run's streams are not recorded: switched off in the setup");
	}

	// ---- checking a configuration ---------------------------------------------------------------

	/** The law's refusal of the setup, or null: its shapes, its record cap, a record it cannot take in segments. */
	function lawProblem(law: MimoTwrLawEntry, c: MimoTwrConfig, d: MimoTwrDerived): { reason: string; message: string } | null {
		const nc = c.channels.filter((x) => x.role === 'control').length;
		const nd = c.channels.filter((x) => x.role === 'drive').length;
		const shape = shapeOf(nc, nd);
		const words: Record<MimoShape, string> = { square: 'as many controls as drives', more_controls_than_drives: 'more controls than drives', fewer_controls_than_drives: 'fewer controls than drives' };
		if (!law.shapes.includes(shape)) return { reason: 'law_shape_not_accepted', message: `${law.name} does not accept a setup with ${words[shape]}.` };
		if ((law.max_record_len ?? MAX_FRAMES) < d.grid.record_len) return { reason: 'law_record_too_long', message: `${law.name} takes records of at most ${law.max_record_len} frames; this record is ${d.grid.record_len}.` };
		if (!law.builtin && d.segmenting && law.segmented === false) return { reason: 'law_segmenting_not_accepted', message: `This record is called in ${d.segmenting.count} segments, and ${law.name} does not accept a segmented record.` };
		return null;
	}

	function check(c: MimoTwrConfig): { errors: MimoTwrReportItem[]; warnings: MimoTwrReportItem[]; derived: MimoTwrDerived | null; views: View[] } {
		const errors: MimoTwrReportItem[] = [];
		const warnings: MimoTwrReportItem[] = [];
		const item = (reason: string, message: string, field: string): MimoTwrReportItem => ({ reason, message, field }) as MimoTwrReportItem;
		const rows = host.rows();
		const chans = Array.isArray(c.channels) ? c.channels : [];
		const of = (role: string) => chans.filter((x) => x.role === role);
		const nc = of('control').length;
		const nd = of('drive').length;
		const nl = of('limit').length;
		if (nc < 1 || nc > 24) errors.push(item('bad_params', 'From 1 to 24 controls.', 'config.channels'));
		if (nd < 1 || nd > 12) errors.push(item('bad_params', 'From 1 to 12 drives.', 'config.channels'));
		if (nl > 8) errors.push(item('bad_params', 'At most 8 limit channels.', 'config.channels'));
		const ids = chans.map((x) => x.channel);
		if (new Set(ids).size !== ids.length) errors.push(item('bad_params', 'A channel is named twice.', 'config.channels'));
		chans.forEach((x, i) => {
			const r = rows.find((row) => String(row.index) === x.channel && row.enabled);
			const fits = !!r && (x.role === 'drive' ? r.role === 'drive' : r.role === 'control' || r.role === 'monitor');
			if (!fits) errors.push(item('bad_params', `Channel ${x.channel} is not an enabled ${x.role === 'drive' ? 'drive' : 'input'} row of the table.`, `config.channels[${i}].channel`));
			if (x.role === 'drive' && (x.ceiling_vpk ?? null) !== null && !(typeof x.ceiling_vpk === 'number' && x.ceiling_vpk > 0 && x.ceiling_vpk <= 10)) errors.push(item('bad_params', 'The ceiling is above 0 and at most 10 V pk.', `config.channels[${i}].ceiling_vpk`));
			if (x.role === 'control' && x.weight !== undefined && x.weight !== null && !(x.weight >= 0)) errors.push(item('bad_params', 'A weight is 0 or more.', `config.channels[${i}].weight`));
			if (x.role === 'control' && x.gate_pct !== undefined && x.gate_pct !== null && !(x.gate_pct > 0 && x.gate_pct <= 100)) errors.push(item('bad_params', 'A gate is above 0 and at most 100 percent.', `config.channels[${i}].gate_pct`));
			if (x.role === 'limit') {
				const b = x.limit;
				if (!b || (b.peak === null && b.running_rms === null)) errors.push(item('bad_params', 'Give a limit channel a peak or a running rms bound.', `config.channels[${i}].limit`));
				else if (!(b.rms_window_s > 0)) errors.push(item('bad_params', 'The rms window is above 0 s.', `config.channels[${i}].limit.rms_window_s`));
			}
		});
		if (nc && of('control').every((x) => x.weight === 0)) errors.push(item('bad_params', 'At least one control has a weight above 0.', 'config.channels'));
		const set = sets.get(c.reference?.sha256 ?? '');
		if (!/^[0-9a-f]{64}$/.test(c.reference?.sha256 ?? '')) errors.push(item('sha256_invalid', 'Import a reference set.', 'config.reference.sha256'));
		else if (!set) errors.push(item('bad_params', 'The service holds no reference set with this SHA-256: import it again.', 'config.reference.sha256'));
		if (set) {
			if (c.fs_hz !== set.rate_hz) errors.push(item('rate_invalid', `The reference set is at ${set.rate_hz} Hz; the run's rate must equal it.`, 'config.fs_hz'));
			const cols = c.reference.columns ?? [];
			cols.forEach((a, i) => {
				if (!set.columns.some((x) => x.name === a.column)) errors.push(item('columns_invalid', `The set has no column "${a.column}".`, `config.reference.columns[${i}].column`));
				if (a.channel !== null && !of('control').concat(of('monitor')).some((x) => x.channel === a.channel)) errors.push(item('bad_params', `Channel ${a.channel} is not a control or a monitor of the run.`, `config.reference.columns[${i}].channel`));
			});
			for (const x of of('control')) if (!cols.some((a) => a.channel === x.channel)) errors.push(item('bad_params', `Control ${x.channel} has no reference column.`, 'config.reference.columns'));
		}
		const t = c.tolerances;
		if (!(t.gate_pct > 0 && t.gate_pct <= 100)) errors.push(item('bad_params', 'The gate is above 0 and at most 100 percent.', 'config.tolerances.gate_pct'));
		const abortOk = t.envelope_abort_frac > 0 && t.envelope_abort_frac <= 1;
		if (!abortOk) errors.push(item('out_of_range', 'The abort band is above 0 and at most 1 of the reference\'s peak.', 'config.tolerances.envelope_abort_frac'));
		if (!(t.envelope_alarm_frac > 0)) errors.push(item('out_of_range', 'The alarm band is above 0.', 'config.tolerances.envelope_alarm_frac'));
		else if (abortOk && t.envelope_alarm_frac > t.envelope_abort_frac) errors.push(item('alarm_wider_than_abort', 'The alarm band is wider than the abort band; the alarm comes first.', 'config.tolerances.envelope_alarm_frac'));
		if (!(Number.isInteger(t.envelope_points_out) && t.envelope_points_out >= 1 && t.envelope_points_out <= 64)) errors.push(item('out_of_range', 'Samples out in a row run from 1 to 64.', 'config.tolerances.envelope_points_out'));
		const lim = { ...MIMO_TWR_DEFAULT_LIMITS, ...c.limits };
		for (const [k, most] of [['max_peak_rise_db', 120], ['max_line_rise_db', 120], ['first_drive_ratio', 10]] as const) {
			const v = lim[k];
			if (!(Number.isFinite(v) && v > 0 && v <= most)) errors.push(item('config_invalid', `Drive limit ${k} is ${v}, not a finite value above 0 and at most ${most}.`, 'config'));
		}
		const l = c.ladder;
		if (!l.rungs_db.length) errors.push(item('bad_params', 'Give at least one rung.', 'config.ladder.rungs_db'));
		else if (l.rungs_db.some((v, i) => i > 0 && v <= l.rungs_db[i - 1]) || l.rungs_db[l.rungs_db.length - 1] !== 0) errors.push(item('bad_params', 'The rungs rise to 0 dB.', 'config.ladder.rungs_db'));
		if (!(l.max_plays_per_rung >= 1 && l.max_plays_per_rung <= 8)) errors.push(item('bad_params', 'From 1 to 8 plays a rung.', 'config.ladder.max_plays_per_rung'));
		const id = c.identification;
		if (id.grid_points !== null && !(Number.isInteger(Math.log2(id.grid_points)) && id.grid_points <= 16384)) errors.push(item('bad_params', 'The grid is a power of two up to 16384 points.', 'config.identification.grid_points'));
		if (!(id.coherence_floor > 0 && id.coherence_floor < 1)) errors.push(item('bad_params', 'The coherence floor is above 0 and under 1.', 'config.identification.coherence_floor'));
		const law = laws().find((x) => x.id === c.law?.id);
		if (!law) errors.push(item('bad_params', `No control law "${c.law?.id ?? ''}" in the catalog.`, 'config.law.id'));
		else
			for (const [k, v] of Object.entries(c.law?.params ?? {})) {
				const decl = law.params.find((x) => x.key === k);
				if (!decl) errors.push(item('bad_params', `The law declares no parameter "${k}".`, `config.law.params.${k}`));
				else if ((decl.kind === 'number' || decl.kind === 'integer') && (typeof v !== 'number' || v < decl.min || v > decl.max)) errors.push(item('bad_params', `${decl.label} is from ${decl.min} to ${decl.max}.`, `config.law.params.${k}`));
			}
		if (errors.length || !set || !law) return { errors, warnings, derived: null, views: [] };
		const fs = c.fs_hz;
		const lead = Math.round((c.conditioning.lead_in_s + c.conditioning.lead_out_s) * fs);
		const section = set.frames;
		const len = pow2(section + lead);
		if (len > MAX_FRAMES) return { errors: [item('length_invalid', `With its quiet lead-in and lead-out the record is ${section + lead} frames; at most ${MAX_FRAMES}.`, 'config.conditioning.lead_in_s')], warnings, derived: null, views: [] };
		const gridPoints = id.grid_points ?? pow2(fs);
		const perFrame = 2 * nc + nl + 2 * nd;
		let segmenting: MimoTwrDerived['segmenting'] = null;
		if (perFrame * len > CALL_CAP) {
			const seg = 2 ** Math.floor(Math.log2(CALL_CAP / perFrame));
			segmenting = { segment_len: seg, overlap: seg / 2, count: Math.ceil((len - seg) / (seg / 2)) + 1 };
		}
		const derived: MimoTwrDerived = {
			grid: { fs_hz: fs, record_len: len, df_hz: fs / len, record_s: len / fs, section_start: Math.round(c.conditioning.lead_in_s * fs), section_len: section, actual: false },
			grid_points: gridPoints,
			grid_df_hz: fs / gridPoints,
			segmenting,
			identification_s: round((gridPoints / fs) * (40 + 10 * nd), 1)
		};
		const monitorsWithRef = of('monitor').filter((m) => c.reference.columns.some((a) => a.channel === m.channel)).length;
		if (law.builtin && (nc + monitorsWithRef + nl + nd) * len > BUILTIN_CAP) return { errors: [item('law_record_too_long', `${law.name} takes the whole record within ${BUILTIN_CAP} samples; this setup needs ${(nc + monitorsWithRef + nl + nd) * len}.`, 'config.law.id')], warnings, derived: null, views: [] };
		const p = lawProblem(law, c, derived);
		if (p) return { errors: [item(p.reason, p.message, 'config.law.id')], warnings, derived: null, views: [] };
		if (segmenting && !law.builtin) warnings.push(item('law_segmented', `A law file takes this record in ${segmenting.count} segments of ${segmenting.segment_len} frames.`, 'config.law.id'));
		return { errors, warnings, derived, views: [] };
	}

	// ---- the story ------------------------------------------------------------------------------

	const gateOf = (r: Run, ch: string) => r.gates.get(ch) ?? r.config.tolerances.gate_pct;
	// What no drive can reach is the structure's and the set's: it is over the control's gate as
	// configured, and a gate widened at the hold does not move it.
	const configuredGate = (r: Run, ch: string) => r.config.channels.find((x) => x.channel === ch)?.gate_pct ?? r.config.tolerances.gate_pct;
	const unreachableOf = (r: Run, i: number) => (r.controls.length > r.drives.length && i % 2 === 1 ? round(configuredGate(r, r.controls[i]) + 4 + 1.5 * i, 1) : round(1.2 + 0.3 * i, 1));

	function identify(r: Run) {
		const nc = r.controls.length;
		const nd = r.drives.length;
		r.identification = {
			grid_points: r.derived.grid_points,
			grid_df_hz: r.derived.grid_df_hz,
			level_db: round(r.config.identification.level_db - 0.4, 1),
			level_rule: 'under_reference',
			passed: true,
			coherence_mean: r.controls.map((_, i) => round(0.98 - 0.004 * i, 3)),
			trusted_frac: r.controls.map((_, i) => round(0.99 - 0.003 * i, 3)),
			condition_max: nc > nd ? 38.5 : 12.5,
			lag_frames: 0
		};
		r.phase = 'predicting';
		r.phaseT = 0;
		addLog('state', 'Identification done; predicting what the drives can reach.');
		sendData();
		stateChanged(true);
	}

	function predict(r: Run) {
		const peakV = r.config.prediction.peak_velocity;
		const dispV = r.config.prediction.displacement_pkpk;
		const controls = r.controls.map((ch, i): MimoTwrControlPrediction => {
			const unreachable = unreachableOf(r, i);
			const gate = gateOf(r, ch);
			// As the engine: the share on untrusted lines, and the two together (their squares add).
			const untrusted = round(4.4 + 0.3 * i, 1);
			return { channel: ch, unreachable_pct: unreachable, untrusted_pct: untrusted, unreachable_total_pct: round(Math.hypot(unreachable, untrusted), 2), gate_pct: gate, held: Math.hypot(unreachable, untrusted) > gate, peak_velocity: peakV === null ? null : round(peakV * (0.4 + 0.05 * i), 3), displacement_pkpk: dispV === null ? null : round(dispV * (0.35 + 0.05 * i), 3), note: null };
		});
		const drives = r.config.channels
			.filter((x) => x.role === 'drive')
			.map((x, k) => {
				const ceiling = x.ceiling_vpk ?? 5;
				return { channel: x.channel, peak_v: round(ceiling * (0.48 + 0.04 * k), 2), rms_v: round(ceiling * (0.12 + 0.01 * k), 2), ceiling_v: ceiling, over_ceiling: false };
			});
		// The setup's own choice, on any shape as the engine takes it: every control is judged against
		// what it can reach, and each it would have held says so, said on the record.
		if (r.config.prediction.judge_reachable)
			for (const c of controls) {
				c.choice = 'judge_reachable';
				if (c.held) {
					c.held = false;
					r.reachableOnly.add(c.channel);
					const out = round(Math.hypot(c.unreachable_pct, c.untrusted_pct), 1);
					c.note = `${out} % of its reference is out of reach, over its ${c.gate_pct} % gate: judged against its reachable reference by the setup (prediction.judge_reachable), with no hold`;
				}
			}
		const held = controls.some((c) => c.held);
		const condition = r.identification?.condition_max ?? 10;
		r.prediction = { held, grid_df_hz: r.derived.grid_df_hz, trusted_pct: 99, condition_max: condition, controls: controls.sort((a, b) => Number(b.held) - Number(a.held)), drives };
		if (held) {
			r.state = 'held';
			r.phase = 'prediction_hold';
			const names = controls.filter((c) => c.held).map((c) => c.channel);
			addLog('state', `Holding: ${names.length === 1 ? `control ${names[0]} has` : `controls ${names.join(', ')} have`} a part no drive can reach, over the gate.`);
		} else {
			r.state = 'review';
			r.phase = 'awaiting_review';
			addLog('state', 'The prediction is ready; nothing plays until you proceed.');
		}
		sendData();
		stateChanged(true);
	}

	function beginPlay(r: Run, kind: 'correction' | MimoTwrPlayKind) {
		r.phase = kind === 'repeat' ? 'playing' : 'iterating';
		r.phaseT = 0;
		r.next = kind;
		stateChanged();
	}

	/** Each control's rms error on the next play: falling play by play at a rung, a little up at a new rung. */
	function errorOf(r: Run, i: number, ch: string, k: number, rung: number): number {
		const floor = r.reachableOnly.has(ch) ? 0.8 : r.controls.length > r.drives.length && i % 2 === 1 ? unreachableOf(r, i) - 0.5 : 0.8;
		const start = (24 + 5 * i) * 1.18 ** rung * (rung > 0 ? 0.35 : 1);
		return round(Math.max(floor, start * 0.42 ** k + floor * 0.2), 2);
	}

	function verdictOf(r: Run, ch: string, err: number, judged: boolean): MimoTwrChannelVerdict {
		return { channel: ch, passed: judged ? err <= gateOf(r, ch) : err <= r.config.tolerances.gate_pct, rms_error_pct: err, peak_error_pct: round(err * 1.45, 2), spectral_error_db: round(err / 14, 2), short_time_rms_db: round(err / 10, 2), correlation: round(1 - (err / 100) ** 2 * 0.6, 4) };
	}

	function finishPlay(r: Run) {
		const kind: MimoTwrPlayKind = r.next === 'repeat' ? 'repeat' : 'play';
		const rung = r.rung ?? 0;
		const k = kind === 'repeat' ? r.config.ladder.max_plays_per_rung : r.atRung;
		const levelDb = r.levels[rung];
		const scale = 10 ** (levelDb / 20);
		const controls = r.controls.map((ch, i) => verdictOf(r, ch, kind === 'repeat' ? round(errorOf(r, i, ch, 8, rung) * (1 + 0.04 * (r.repeatsDone % 3)), 2) : errorOf(r, i, ch, k, rung), true));
		const monitors = r.monitors.filter((m) => r.config.reference.columns.some((a) => a.channel === m)).map((m, j) => verdictOf(r, m, round(controls[0]?.rms_error_pct * 1.6 + 2 + j, 2), false));
		const passed = controls.every((c) => c.passed);
		const energy = controls.reduce((s, c) => s + c.rms_error_pct ** 2, 0);
		const predicted = r.prediction?.drives ?? [];
		const limitBounds = r.config.channels.filter((x) => x.role === 'limit').map((x) => x.limit?.peak ?? x.limit?.running_rms ?? 1);
		let trip: MimoTwrTrip | null = null;
		const frames = r.derived.grid.record_len;
		if (host.trip && rung === 1 && kind === 'play' && r.atRung === 0) {
			if (host.trip === 'envelope') {
				const bound = round((r.config.tolerances.envelope_abort_frac ?? 0.5) * 2.4 * scale, 3);
				// The sample that tripped, and the play's worst excursion later in the same block.
				trip = { kind: 'envelope', channel: r.controls[0], value: round(bound * 1.12, 3), bound, at_frame: Math.round(frames * 0.41), worst: { channel: r.controls[r.controls.length - 1], value: round(bound * 1.37, 3), bound, at_frame: Math.round(frames * 0.41) + 24 } };
			} else if (r.limits.length) {
				const bound = limitBounds[0];
				trip = { kind: 'limit_peak', channel: r.limits[0], value: round(bound * 1.08, 3), bound, at_frame: Math.round(frames * 0.57) };
			}
		}
		const values = { corrected_lines: Math.round(frames / 4 - 40 * k), clamped_lines: Math.max(0, 30 - 12 * k), peak_scale: k === 0 ? 0.82 : 1, dropped_lines: 0 };
		const row: MimoTwrPlayRow = {
			index: r.rows.length,
			kind,
			seed: r.rows.length === 0,
			rung_db: levelDb,
			rung,
			plays_at_rung: kind === 'repeat' ? r.repeatsDone + 1 : r.atRung + 1,
			verdict: { passed: trip ? false : passed, global_rms_error_pct: round(Math.sqrt(energy / Math.max(1, controls.length)), 2), controls },
			monitors,
			readings: { opposition_ratio: round(0.04 + 0.01 * rung + (r.controls.length > r.drives.length ? 0.06 : 0), 3), max_drive_share_pct: round(52 + 3 * rung + (r.drives.length > 2 ? -8 : 6), 1), condition_max: r.identification?.condition_max ?? 10 },
			limited: k === 0 && rung === 0,
			drive_vpk: predicted.map((d) => round(d.peak_v * scale * (1 + 0.03 * (k % 2)), 3)),
			limit_peak: limitBounds.map((b, j) => round(b * (0.38 + 0.04 * j) * scale, 3)),
			full_level_drive_rms: predicted.length ? round(Math.sqrt(predicted.reduce((a, d) => a + d.rms_v ** 2, 0) / predicted.length) * (1 + 0.03 * (k % 2)), 4) : null,
			unseen_drive: { share_pct: r.drives.length > r.controls.length ? round(0.6 + 0.1 * rung, 2) : 0, peak_v: predicted.map((d) => (r.drives.length > r.controls.length ? round(d.peak_v * scale * 0.02, 4) : 0)), peak_pct: predicted.map((d) => (r.drives.length > r.controls.length ? round((100 * d.peak_v * scale * 0.02) / d.ceiling_v, 2) : 0)) },
			law_misses: 0,
			law_fault: null,
			law: r.rows.length === 0 ? null : { used: true, miss: null, miss_segment: null, call: 'iterate', segments: r.derived.segmenting?.count ?? 1, call_ms: round(38 + 4 * r.controls.length, 1), values, model_changed_lines: r.law.changes_model ? 120 - 30 * k : null, law_flagged: false },
			trip,
			alarms: [],
			lag_frames: 0,
			start_frame: Math.round(r.t * r.config.fs_hz),
			frames,
			at_s: round(r.t, 2)
		};
		if (trip) {
			row.drive_vpk = row.drive_vpk.map((v) => round(v * 0.5, 3));
		}
		r.rows.push(row);
		host.broadcast('mimo_twr.state', stateOf(r) as unknown as Record<string, unknown>);
		if (trip) {
			const words = trip.kind === 'envelope' ? `control ${trip.channel} left its envelope's abort band` : `limit channel ${trip.channel} went over its peak bound`;
			end(r, 'aborted', trip, `Aborted: ${words}.`);
			return;
		}
		r.alarm = !passed && kind === 'repeat';
		if (kind === 'repeat') {
			r.repeatsDone += 1;
			addLog('level', `Repeat ${r.repeatsDone} at full level: ${passed ? 'passed' : 'missed'}.`);
			if (!passed && r.config.ladder.end_on_repeat_miss) return end(r, 'safe_stop', null, 'Stopped: a repeat at full level missed its gate.');
			if (r.stopAfterPlay) return end(r, 'operator_stop', null, `Stopped by ${stopBy}.`);
			if (r.ofRepeats !== null && r.repeatsDone >= r.ofRepeats) return end(r, 'completed', null, 'Completed: full level passed and every repeat played.');
			return pause(r, 'repeat');
		}
		r.atRung += 1;
		addLog('level', `Play ${row.index + 1} at ${levelDb} dB: ${passed ? 'passed' : `worst error ${Math.max(...controls.map((c) => c.rms_error_pct))} %`}.`);
		if (r.stopAfterPlay) return end(r, 'operator_stop', null, `Stopped by ${stopBy}.`);
		if (r.config.ladder.mode === 'manual') {
			r.state = 'running';
			r.phase = 'waiting';
			r.next = null;
			if (passed && rung === r.levels.length - 1) r.repeating = true;
			stateChanged(true);
			sendData();
			return;
		}
		if (passed) {
			if (rung === r.levels.length - 1) {
				r.repeating = true;
				addLog('level', 'Full level passed; the repeats play the passed drive.');
				return pause(r, 'repeat');
			}
			r.rung = rung + 1;
			r.atRung = 0;
			addLog('level', `Rung ${rung + 1} passed; up to ${r.levels[r.rung]} dB.`);
			return pause(r, 'correction');
		}
		if (r.atRung >= r.config.ladder.max_plays_per_rung) return end(r, 'not_converged', { kind: 'not_converged', channel: null, value: Math.max(...controls.map((c) => c.rms_error_pct)), bound: r.config.tolerances.gate_pct, at_frame: null }, `Stopped: rung ${rung + 1} did not pass in ${r.atRung} plays.`);
		pause(r, 'correction');
	}

	function pause(r: Run, next: 'correction' | 'repeat') {
		r.state = 'running';
		r.phase = 'waiting';
		r.phaseT = 0;
		r.next = next;
		stateChanged(true);
		sendData();
	}

	function end(r: Run, outcome: MimoTwrOutcome, trip: MimoTwrTrip | null, message: string) {
		r.state = 'finished';
		r.phase = outcome === 'operator_abort' || outcome === 'aborted' ? 'aborted' : 'stopped';
		r.end = { outcome, reason: trip ? trip.kind : outcome, message, trip, at_s: round(r.t, 2) };
		r.next = null;
		if (r.timer) clearInterval(r.timer);
		r.timer = null;
		addLog(trip ? 'trip' : 'state', `The run ended: ${message}`);
		stateChanged(true);
		host.broadcast('mimo_twr.live', liveOf(r) as unknown as Record<string, unknown>);
		sendData();
		stopLive();
	}

	function tick(r: Run) {
		const dt = (TICK_MS / 1000) * host.speed;
		r.t += dt;
		r.phaseT += dt;
		if (r.state === 'running' && r.phase === 'sysid' && r.phaseT >= SYSID_S) identify(r);
		else if (r.state === 'running' && r.phase === 'predicting' && r.phaseT >= PREDICT_S) predict(r);
		else if ((r.phase === 'iterating' || r.phase === 'playing') && r.phaseT >= PLAY_S) finishPlay(r);
		else if (r.state === 'running' && r.phase === 'waiting' && r.next !== null && r.phaseT >= GAP_S) beginPlay(r, r.next);
	}

	function startLive() {
		if (liveTimer) return;
		liveTimer = setInterval(() => {
			if (run && isLive()) host.broadcast('mimo_twr.live', liveOf(run) as unknown as Record<string, unknown>);
		}, LIVE_MS);
	}

	function stopLive() {
		if (liveTimer) clearInterval(liveTimer);
		liveTimer = null;
	}

	// ---- the display ----------------------------------------------------------------------------

	const timeAxis = { label: 'Time', unit: 's', scale: 'linear' as const };
	const freqAxis = { label: 'Frequency', unit: 'Hz', scale: 'log' as const };

	function columnOf(r: Run, ch: string): { k: number; unit: string; scale: number } | null {
		const a = r.config.reference.columns.find((x) => x.channel === ch);
		if (!a) return null;
		const k = r.set.columns.findIndex((x) => x.name === a.column);
		const col = r.set.columns[k];
		return col ? { k, unit: col.unit, scale: col.peak } : null;
	}

	function timeSeries(r: Run, ch: string, points: number, err: number | null): { t: Float64Array; ref: Float64Array; meas: Float64Array | null; unit: string; peak: number } | null {
		const c = columnOf(r, ch);
		if (!c) return null;
		const level = r.rung === null ? 1 : 10 ** (r.levels[r.rung] / 20);
		const dur = r.derived.grid.record_s;
		const ref = column(c.k, points, dur, c.scale * level);
		const t = new Float64Array(points);
		for (let i = 0; i < points; i++) t[i] = (i / (points - 1)) * dur;
		let meas: Float64Array | null = null;
		if (err !== null) {
			meas = new Float64Array(points);
			const e = err / 100;
			for (let i = 0; i < points; i++) meas[i] = ref[i] * (1 + e * Math.sin(i * 0.31)) + e * 0.3 * c.scale * level * Math.sin(i * 1.7);
		}
		return { t, ref, meas, unit: c.unit, peak: c.scale * level };
	}

	function errOf(r: Run, ch: string): number | null {
		const last = r.rows.at(-1);
		if (!last) return null;
		return [...last.verdict.controls, ...last.monitors].find((x) => x.channel === ch)?.rms_error_pct ?? null;
	}

	function channelViews(r: Run, q: MimoTwrQuantity, ch: string, points: number): View[] {
		const spectrum = (title: string, unit: string, series: Series[], x = timeAxis): SpectrumView => ({ view: 'spectrum', title, x, y: { label: unit === 'V' ? 'Drive' : 'Level', unit, scale: 'linear' }, series, link: x === timeAxis ? 'time' : undefined }) as SpectrumView;
		const err = errOf(r, ch);
		switch (q) {
			case 'reference': {
				const s = timeSeries(r, ch, points, null);
				return s ? [spectrum(`Reference ${ch}`, s.unit, [{ name: 'Reference', role: 'reference', x: s.t, y: s.ref }])] : [];
			}
			case 'response':
			case 'envelope':
			case 'error': {
				if (err === null) return [];
				const s = timeSeries(r, ch, points, err);
				if (!s || !s.meas) return [];
				if (q === 'error') {
					const e = new Float64Array(points);
					for (let i = 0; i < points; i++) e[i] = s.meas[i] - s.ref[i];
					return [spectrum(`Error ${ch}`, s.unit, [{ name: 'Error', role: 'measured', x: s.t, y: e }])];
				}
				const series: Series[] = [
					{ name: 'Reference', role: 'reference', x: s.t, y: s.ref },
					{ name: 'Measured', role: 'measured', x: s.t, y: s.meas }
				];
				if (q === 'envelope') {
					const tol = r.config.tolerances;
					const band = (frac: number, sign: number) => s.ref.map((v) => v + sign * frac * s.peak);
					series.push(
						{ name: 'Alarm high', role: 'tolerance', x: s.t, y: band(tol.envelope_alarm_frac, 1) },
						{ name: 'Alarm low', role: 'tolerance', x: s.t, y: band(tol.envelope_alarm_frac, -1) },
						{ name: 'Abort high', role: 'abort', x: s.t, y: band(tol.envelope_abort_frac, 1) },
						{ name: 'Abort low', role: 'abort', x: s.t, y: band(tol.envelope_abort_frac, -1) }
					);
				}
				return [spectrum(`${q === 'envelope' ? 'Envelope' : 'Response'} ${ch}`, s.unit, series)];
			}
			case 'drive': {
				const k = r.drives.indexOf(ch);
				const last = r.rows.at(-1);
				if (k < 0 || !last) return [];
				const vpk = last.drive_vpk[k] ?? 0;
				const y = column(k + 2, points, r.derived.grid.record_s, vpk);
				const t = y.map((_, i) => (i / (points - 1)) * r.derived.grid.record_s);
				return [spectrum(`Drive ${ch}`, 'V', [{ name: 'Drive', role: 'drive', x: t, y }])];
			}
			case 'limit': {
				const k = r.limits.indexOf(ch);
				const last = r.rows.at(-1);
				if (k < 0 || !last) return [];
				const peak = last.limit_peak[k] ?? 0;
				const y = column(k + 4, points, r.derived.grid.record_s, peak);
				const t = y.map((_, i) => (i / (points - 1)) * r.derived.grid.record_s);
				const bound = r.config.channels.find((x) => x.channel === ch)?.limit?.peak ?? null;
				const series: Series[] = [{ name: 'Measured', role: 'measured', x: t, y }];
				if (bound !== null) series.push({ name: 'Peak bound', role: 'limit', x: t, y: t.map(() => bound) }, { name: 'Peak bound low', role: 'limit', x: t, y: t.map(() => -bound) });
				return [spectrum(`Limit ${ch}`, '', series)];
			}
			case 'frf':
			case 'coherence': {
				if (!r.identification) return [];
				const n = 120;
				const f = new Float64Array(n);
				for (let i = 0; i < n; i++) f[i] = 2 * (r.config.fs_hz / 2.56 / 2) ** (i / (n - 1));
				const mode = (fr: number, fn: number, q2: number) => 1 / Math.sqrt((1 - (fr / fn) ** 2) ** 2 + (fr / (fn * q2)) ** 2);
				if (q === 'coherence') {
					const y = f.map((fr) => Math.max(0.3, 0.99 - 0.5 * Math.exp(-(((fr - 140) / 12) ** 2))));
					const floor = f.map(() => r.config.identification.coherence_floor);
					return [{ view: 'spectrum', title: `Coherence ${ch}`, x: freqAxis, y: { label: 'Coherence', unit: '', scale: 'linear' }, series: [{ name: 'Coherence', role: 'measured', x: f, y }, { name: 'Floor', role: 'tolerance', x: f, y: floor }] } as SpectrumView];
				}
				const gain: Series[] = r.drives.map((d, j) => ({ name: `Drive ${d}`, role: 'measured', x: f, y: f.map((fr) => 0.8 * mode(fr, 40 + 25 * j, 8) + 0.2 * mode(fr, 150, 12)) }));
				const phase: Series[] = r.drives.map((d, j) => ({ name: `Drive ${d}`, role: 'measured', x: f, y: f.map((fr) => (-180 / Math.PI) * Math.atan2(fr / ((40 + 25 * j) * 8), 1 - (fr / (40 + 25 * j)) ** 2)) }));
				return [
					{ view: 'spectrum', title: `Identification Gain ${ch}`, x: freqAxis, y: { label: 'Gain', unit: '/V', scale: 'log' }, series: gain } as SpectrumView,
					{ view: 'spectrum', title: `Identification Phase ${ch}`, x: freqAxis, y: { label: 'Phase', unit: 'deg', scale: 'linear' }, series: phase } as SpectrumView
				];
			}
			case 'scope':
				return [scopeView(r, ch)];
		}
		return [];
	}

	function scopeView(r: Run, ch: string): SpectrumView {
		const n = 64;
		const c = columnOf(r, ch);
		const y = column(c?.k ?? 0, n, 1, (c?.scale ?? 1) * (r.rung === null ? 1 : 10 ** (r.levels[r.rung] / 20)));
		const t = y.map((_, i) => r.t + i / n);
		return { view: 'spectrum', title: `Scope ${ch}`, x: timeAxis, y: { label: 'Level', unit: c?.unit ?? '', scale: 'linear' }, series: [{ name: 'Measured', role: 'measured', x: t, y }], link: 'time' } as SpectrumView;
	}

	function tableOf(title: string, columns: string[], rows: string[][]): View {
		return { view: 'table', title, columns, rows } as View;
	}

	function plotViews(q: MimoTwrQuantity, p: MimoTwrSubscribePlot): View[] {
		const r = run;
		if (!r) return [];
		const points = p.points ?? 512;
		const fmt = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? '' : String(round(v, d)));
		const perChannel = (chs: string[]) => (p.channel !== undefined ? [p.channel] : chs).flatMap((ch) => channelViews(r, q, ch, points));
		switch (q) {
			// PROTOCOL gives these one channel and does not say what a plot naming none draws: here the
			// first control, as a record drawn over every other one could not be read.
			case 'reference':
			case 'response':
			case 'error':
			case 'envelope':
				return perChannel(r.controls.slice(0, 1));
			case 'scope':
				return perChannel(r.controls);
			case 'drive':
				return perChannel(r.drives);
			case 'limit':
				return perChannel(r.limits);
			case 'frf':
			case 'coherence':
				return perChannel(r.controls.slice(0, 1));
			case 'condition': {
				if (!r.identification) return [];
				const n = 100;
				const f = new Float64Array(n);
				for (let i = 0; i < n; i++) f[i] = 2 * 800 ** (i / (n - 1));
				return [{ view: 'spectrum', title: 'Conditioning', x: freqAxis, y: { label: 'Condition number', unit: '', scale: 'log' }, series: [{ name: 'Condition number', role: 'measured', x: f, y: f.map((fr) => 2 + (r.identification!.condition_max - 2) * Math.exp(-(((fr - 140) / 25) ** 2))) }] } as SpectrumView];
			}
			case 'prediction': {
				const pr = r.prediction;
				if (!pr) return [];
				return [
					tableOf('Prediction', ['Channel', 'Unreachable (%)', 'Gate (%)', 'Held', 'Peak velocity', 'Displacement pk-pk', 'Peak (V)', 'Rms (V)', 'Ceiling (V)'], [
						...pr.controls.map((c) => [c.channel, fmt(c.unreachable_pct, 1), fmt(c.gate_pct, 1), c.held ? 'held' : '', fmt(c.peak_velocity), fmt(c.displacement_pkpk), '', '', '']),
						...pr.drives.map((d) => [d.channel, '', '', '', '', '', fmt(d.peak_v), fmt(d.rms_v), fmt(d.ceiling_v)])
					])
				];
			}
			case 'control_error': {
				const last = r.rows.at(-1);
				if (!last) return [];
				// a third-octave band each, the row's own spectral error the largest of them
				const points: number[] = [];
				const [lo, hi] = r.config.band_hz ?? [10, 2000];
				for (let f = lo * 2 ** (1 / 6); f < hi; f *= 2 ** (1 / 3)) points.push(f);
				const judged = last.verdict.controls.filter((c) => p.channel === undefined || c.channel === p.channel);
				const furthest = [...judged].sort((a, b) => Math.abs(b.spectral_error_db) - Math.abs(a.spectral_error_db)).slice(0, 4);
				const controls = judged.filter((c) => furthest.includes(c)).map((c) => ({ name: `Control ${c.channel}`, db: points.map((_, i) => c.spectral_error_db * Math.cos(i * (0.6 + 0.1 * Number(c.channel)))) }));
				return [controlErrorView({ x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, points, controls })];
			}
			case 'error_by_play': {
				if (!r.rows.length) return [];
				const x = r.rows.map((row) => row.index + 1);
				const series: Series[] = r.controls.map((ch) => ({ name: `Control ${ch}`, role: 'measured', x: new Float64Array(x), y: new Float64Array(r.rows.map((row) => row.verdict.controls.find((c) => c.channel === ch)?.rms_error_pct ?? NaN)) }));
				series.push({ name: 'Gate', role: 'tolerance', x: new Float64Array(x), y: new Float64Array(x.map(() => r.config.tolerances.gate_pct)) });
				return [{ view: 'spectrum', title: 'Convergence', x: { label: 'Play', unit: '', scale: 'linear' }, y: { label: 'Rms error', unit: '%', scale: 'linear' }, series } as SpectrumView];
			}
			case 'law': {
				const last = r.rows.at(-1);
				if (!last?.law) return [];
				return [{ view: 'reading', title: 'Law Values', rows: Object.entries(last.law.values).map(([k, v]) => ({ label: VALUES.find((d) => d.key === k)?.label ?? k, value: v, unit: null, status: 'info' })) } as View];
			}
			case 'readings': {
				const last = r.rows.at(-1);
				return [{ view: 'reading', title: 'Run', rows: [
					{ label: 'Level', value: r.rung === null ? 0 : r.levels[r.rung], unit: 'dB', status: 'info' },
					{ label: 'Plays', value: r.rows.length, unit: null, status: 'info' },
					{ label: 'Global rms error', value: last?.verdict.global_rms_error_pct ?? 0, unit: '%', status: last && !last.verdict.passed ? 'warn' : 'info' },
					{ label: 'Opposition ratio', value: last?.readings.opposition_ratio ?? 0, unit: null, status: 'info' },
					{ label: 'Largest drive share', value: last?.readings.max_drive_share_pct ?? 0, unit: '%', status: 'info' }
				] } as View];
			}
			case 'plays':
				return [tableOf('Plays', ['Play', 'Kind', 'Rung (dB)', 'Passed', 'Global error (%)'], r.rows.map((x) => [String(x.index + 1), x.kind, String(x.rung_db), x.verdict.passed ? 'pass' : 'fail', fmt(x.verdict.global_rms_error_pct)]))];
		}
		return [];
	}

	function dataFor(conn: MockConnection) {
		const sub = subs.get(conn);
		if (!sub || !run) return;
		const { views: _views, ...live } = liveOf(run);
		void _views;
		conn.emit('mimo_twr.data', { ...live, plots: sub.plots.map((p) => ({ id: p.id, quantity: p.quantity, ...(p.channel !== undefined ? { channel: p.channel } : {}), views: plotViews(p.quantity, p) })) });
	}

	function sendData() {
		for (const c of subs.keys()) dataFor(c);
	}

	const DEFAULT_PLOTS: MimoTwrSubscribePlot[] = [
		{ id: 'envelope', quantity: 'envelope', points: 1024 },
		{ id: 'error_by_play', quantity: 'error_by_play' },
		{ id: 'drive', quantity: 'drive', points: 1024 },
		{ id: 'readings', quantity: 'readings' }
	];
	const QUANTITIES: MimoTwrQuantity[] = ['reference', 'response', 'control_error', 'error', 'envelope', 'drive', 'limit', 'frf', 'coherence', 'condition', 'prediction', 'error_by_play', 'law', 'scope', 'readings', 'plays'];

	// ---- methods --------------------------------------------------------------------------------

	const needRun = (): Run => run ?? refuse('refused', 'wrong_state', 'No MIMO TWR run is configured.');
	const wrong = (r: Run, verb: string): never => refuse('refused', 'wrong_state', `${verb} does not apply while the run is ${r.state}.`, { state: r.state, phase: r.phase });

	function newRun(config: MimoTwrConfig, derived: MimoTwrDerived): Run {
		runCount += 1;
		const st = host.station();
		const law = laws().find((l) => l.id === config.law.id) ?? BUILTINS[0];
		const of = (role: string) => config.channels.filter((x) => x.role === role).map((x) => x.channel);
		const gates = new Map<string, number>();
		for (const x of config.channels) if (x.role === 'control' && typeof x.gate_pct === 'number') gates.set(x.channel, x.gate_pct);
		const rp = config.ladder.repeats;
		const recordS = derived.grid.record_s;
		return {
			id: `mimo-twr-${String(runCount).padStart(4, '0')}`,
			config,
			derived,
			set: sets.get(config.reference.sha256) as MimoTwrReferenceFacts,
			law,
			state: 'configured',
			phase: 'idle',
			source: st.source,
			station: st.ref,
			structure: st.ref.kind === 'sim' ? (host.structure?.() ?? null) : null,
			controls: of('control'),
			monitors: of('monitor'),
			limits: of('limit'),
			drives: of('drive'),
			gates,
			reachableOnly: new Set(),
			levels: [...config.ladder.rungs_db],
			rung: null,
			atRung: 0,
			repeating: false,
			repeatsDone: 0,
			ofRepeats: rp.kind === 'once' ? 1 : rp.kind === 'count' ? rp.count : Math.max(1, Math.ceil(rp.duration_s / recordS)),
			rows: [],
			identification: null,
			prediction: null,
			t: 0,
			phaseT: 0,
			next: null,
			stopAfterPlay: false,
			alarm: false,
			end: null,
			timer: null,
			record: null,
			lawMisses: 0,
			unseenHold: null
		};
	}

	/** The arm's refusals the service makes whatever the configure said: the station's, the law's. */
	function armGate(r: Run) {
		const other = host.otherRun();
		if (other) refuse('refused', 'run_active', `Run ${other} holds the station.`, { run_id: other });
		const st = host.station();
		if (st.source === 'HARDWARE' && r.law.builtin && SIMULATOR_ONLY_WHY[r.law.id])
			refuse('refused', 'law_simulator_only', `The control law "${r.law.id}" runs on the simulator only: ${SIMULATOR_ONLY_WHY[r.law.id]}`, { law: r.law.id });
		if (st.source === 'HARDWARE' && !r.law.check.hardware)
			refuse('refused', 'law_not_checked', `${r.law.name} ${r.law.version} has not passed the law check (${MIMO_TWR_CHECK_VERSION})${r.law.builtin ? '' : ' for this exact file'}, so it may not drive hardware. Check it, or run it on the simulator. A passed check covers the file at its default parameters, as the check runs it; the values a setup gives are not checked.`, { law: r.law.id, check_version: MIMO_TWR_CHECK_VERSION });
		const p = lawProblem(r.law, r.config, r.derived);
		if (p) refuse('refused', p.reason, p.message, { law: r.law.id });
		if (st.ref.kind !== 'sim') {
			const missing = r.config.channels.map((x, i) => ({ x, i })).filter(({ x }) => x.role === 'drive' && (x.ceiling_vpk ?? null) === null);
			if (missing.length) {
				const names = missing.map(({ x }) => x.channel);
				refuse('refused', 'ceiling_missing', `A run on a hardware station needs a ceiling on every drive; ${names.length === 1 ? 'drive' : 'drives'} ${names.join(', ')} ${names.length === 1 ? 'has' : 'have'} none.`, {
					channels: names,
					errors: missing.map(({ x, i }) => ({ reason: 'ceiling_missing', field: `config.channels[${i}].ceiling_vpk`, message: `Drive ${x.channel} has no ceiling; a hardware station needs one.` }))
				});
			}
			// As the service: every setup on hardware states both of the unseen drive's stops as
			// numbers under 100 %; a stop at 100 % or more is off in effect.
			const lim = { ...MIMO_TWR_DEFAULT_LIMITS, ...r.config.limits };
			const off = (['unseen_share_stop_pct', 'unseen_peak_stop_pct'] as const).filter((k) => {
				const v = lim[k];
				return v === null || !(v < 100);
			});
			if (off.length) {
				const judged =
					r.drives.length > r.controls.length
						? `with more drives (${r.drives.length}) than controls (${r.controls.length}) the guard judges the drive the controls do not see and the drive outside the band`
						: `with ${r.drives.length} drives and ${r.controls.length} controls the guard judges the drive outside the band`;
				refuse('refused', 'unseen_guard_off', `A run on a hardware station needs both of the unseen drive's stops as numbers under 100 % (${judged}); ${off.join(' and ')} ${off.length === 1 ? 'is' : 'are'} off, or at 100 % or more, which is off in effect.`, {
					fields: off,
					errors: off.map((k) => ({ reason: 'unseen_guard_off', field: `config.limits.${k}`, message: 'The stop is off, or at 100 % or more, which never stops a play; a hardware station needs a number under 100.' }))
				});
			}
		}
		r.source = st.source;
		r.station = st.ref;
	}

	const methods: Record<string, MockMethod> = {
		'mimo_twr.reference.import': (params, conn) => {
			host.own(conn);
			const path = typeof params.path === 'string' ? params.path.trim() : '';
			if (!path || !/^([/~]|[A-Za-z]:[\\/])/.test(path)) refuse('bad_request', 'bad_params', 'Give the reference set\'s folder as an absolute path on the computer that runs the test.', { param: 'path' });
			const name = path.split(/[\\/]/).filter(Boolean).pop() ?? '';
			if (/nonfinite/i.test(name)) refuse('refused', 'non_finite', 'Column rear_z holds a value that is not a finite number at frame 1204.', { column: 'rear_z' });
			if (/notatrest/i.test(name)) refuse('refused', 'ends_not_at_rest', 'Column front_z does not start and end at rest: fix its ends on the analysis side.', { column: 'front_z' });
			const rate = Number(/(\d+)hz/i.exec(name)?.[1] ?? 8192);
			const count = Math.min(SET_COLUMNS.length, Math.max(1, Number(/(\d+)col/i.exec(name)?.[1] ?? 6)));
			const frames = rate * 8;
			const sha256 = hashOf(path);
			const facts: MimoTwrReferenceFacts = {
				sha256,
				rate_hz: rate,
				frames,
				path,
				columns: SET_COLUMNS.slice(0, count).map(([n, unit], k) => ({ name: n, unit, peak: round(2.4 - 0.25 * k, 3), rms: round(0.42 - 0.04 * k, 3) }))
			};
			sets.set(sha256, facts);
			return { reference: facts };
		},
		'mimo_twr.configure': (params, conn) => {
			if (!isObject(params.config)) refuse('bad_request', 'bad_params', 'Give the configuration.', { param: 'config' });
			// As the service: the tolerances and the guards left out take the protocol's defaults.
			const given = params.config as unknown as MimoTwrConfig;
			const config: MimoTwrConfig = { ...given, tolerances: { ...MIMO_TWR_DEFAULT_TOLERANCES, ...given.tolerances }, limits: { ...MIMO_TWR_DEFAULT_LIMITS, ...given.limits } };
			const dry = params.dry_run === true;
			if (!dry) host.own(conn);
			if (!dry && isLive()) wrong(run as Run, 'Configure');
			const res = check(config);
			if (dry) return res;
			if (res.errors.length) refuse('bad_request', 'config_invalid', `The configuration has ${res.errors.length} ${res.errors.length === 1 ? 'error' : 'errors'}.`, { errors: res.errors, warnings: res.warnings });
			if (run?.timer) clearInterval(run.timer);
			run = newRun(config, res.derived as MimoTwrDerived);
			log = [];
			addLog('state', 'Configured.');
			stateChanged(true);
			return { state: stateOf(run), derived: res.derived, warnings: res.warnings };
		},
		'mimo_twr.config': () => ({ run_id: run?.id ?? null, config: run?.config ?? null, derived: run?.derived ?? null, views: [] }),
		'mimo_twr.state': () => stateOf(run),
		'mimo_twr.arm': (_p, conn) => {
			host.own(conn);
			const r = needRun();
			if (r.state !== 'configured' && r.state !== 'blocked') wrong(r, 'Arm');
			armGate(r);
			claimRecord(r);
			r.state = 'armed';
			r.phase = 'armed';
			addLog('station', 'Armed: the station is open; nothing is driven.');
			startLive();
			stateChanged(true);
			return stateOf(r);
		},
		'mimo_twr.start': (_p, conn) => {
			host.own(conn);
			const r = needRun();
			if (r.state !== 'configured' && r.state !== 'armed') wrong(r, 'Start');
			if (r.state === 'configured') armGate(r);
			claimRecord(r);
			r.state = 'running';
			r.phase = 'sysid';
			r.phaseT = 0;
			r.timer = setInterval(() => tick(r), TICK_MS);
			startLive();
			addLog('state', 'Identification: independent random on every drive.');
			stateChanged(true);
			return stateOf(r);
		},
		'mimo_twr.resolve_hold': (params, conn) => {
			host.own(conn);
			const r = needRun();
			if (params.choice !== undefined) {
				// The unseen drive's hold: one choice of those it offers; a choice not offered changes nothing.
				if (r.state !== 'held' || r.phase !== 'unseen_drive_hold' || !r.unseenHold) return wrong(r, 'Answering the hold');
				const h = r.unseenHold;
				const choice = params.choice as MimoTwrUnseenHoldChoice;
				if (!h.choices.includes(choice)) refuse('refused', 'choice_not_offered', `${String(params.choice)} is not offered; the hold offers ${h.choices.join(', ')}.`, { choice: params.choice });
				r.unseenHold = null;
				addLog('override', `The unseen drive hold answered: ${choice.replace('_', ' ')}.`);
				if (choice === 'end') {
					end(r, 'safe_stop', h.trip, h.message);
					return stateOf(r);
				}
				r.state = 'running';
				if (choice === 'rung_down') {
					r.rung = Math.max(0, (r.rung ?? 0) - 1);
					r.atRung = 0;
					r.phase = 'waiting';
				} else beginPlay(r, 'correction');
				stateChanged(true);
				return stateOf(r);
			}
			if (r.state !== 'held' || r.phase !== 'prediction_hold' || !r.prediction) return wrong(r, 'Resolve the hold');
			const answers = Array.isArray(params.answers) ? (params.answers as { channel?: unknown; choice?: unknown; gate_pct?: unknown }[]) : null;
			if (!answers) refuse('bad_request', 'bad_params', 'Give an answer for every held control.', { param: 'answers' });
			const held = r.prediction.controls.filter((c) => c.held);
			for (const a of answers) {
				const c = held.find((x) => x.channel === a.channel);
				if (!c) refuse('bad_request', 'bad_params', `Control ${String(a.channel)} is not held.`, { param: 'answers', channel: a.channel });
				// As the engine: a widened gate is over the unreachable part and the untrusted share together.
				const out = Math.hypot(c.unreachable_pct, c.untrusted_pct);
				if (a.choice === 'widen_tolerance' && !(typeof a.gate_pct === 'number' && a.gate_pct > out && a.gate_pct <= 100))
					refuse('bad_request', 'bad_params', `A gate of ${String(a.gate_pct)} % is not over ${c.channel}'s ${out.toFixed(1)} % out of reach (${c.unreachable_pct.toFixed(1)} % unreachable on the trusted lines, ${c.untrusted_pct.toFixed(1)} % the identification cannot see).`, { param: 'answers', channel: c.channel });
				if (a.choice !== 'widen_tolerance' && a.choice !== 'judge_reachable') refuse('bad_request', 'bad_params', `Control ${c.channel}: choose judge_reachable or widen_tolerance.`, { param: 'answers', channel: c.channel });
			}
			const missing = held.find((c) => !answers.some((a) => a.channel === c.channel));
			if (missing) refuse('bad_request', 'bad_params', `Control ${missing.channel} has no answer.`, { param: 'answers', channel: missing.channel });
			for (const a of answers) {
				const c = held.find((x) => x.channel === a.channel)!;
				if (a.choice === 'widen_tolerance') {
					r.gates.set(c.channel, a.gate_pct as number);
					c.gate_pct = a.gate_pct as number;
					addLog('override', `Control ${c.channel}: the gate widened to ${String(a.gate_pct)} %.`);
				} else {
					r.reachableOnly.add(c.channel);
					addLog('override', `Control ${c.channel}: judged against the reachable reference, said on the record.`);
				}
				c.held = false;
				c.choice = a.choice === 'widen_tolerance' ? 'widen_tolerance' : 'judge_reachable';
			}
			r.prediction = { ...r.prediction, held: false };
			r.state = 'review';
			r.phase = 'awaiting_review';
			stateChanged(true);
			return stateOf(r);
		},
		'mimo_twr.proceed': (_p, conn) => {
			host.own(conn);
			const r = needRun();
			if (r.state !== 'review') wrong(r, 'Proceed');
			const over = r.prediction?.drives.find((d) => d.peak_v > d.ceiling_v);
			if (over) refuse('refused', 'drive_vpk', `Drive ${over.channel} is predicted at ${over.peak_v} V pk, over its ceiling of ${over.ceiling_v} V.`, { channel: over.channel });
			r.rung = 0;
			r.atRung = 0;
			addLog('level', `Proceeding: the first play at ${r.levels[0]} dB.`);
			r.state = 'running';
			beginPlay(r, 'correction');
			stateChanged(true);
			return stateOf(r);
		},
		'mimo_twr.iterate': (_p, conn) => {
			host.own(conn);
			const r = needRun();
			if (r.state !== 'running') wrong(r, 'Iterate');
			if (r.config.ladder.mode !== 'manual') refuse('refused', 'wrong_mode', 'The ladder plays itself in auto.');
			if (r.phase !== 'waiting') refuse('refused', 'not_yet', 'A play is in flight.');
			beginPlay(r, 'correction');
			return stateOf(r);
		},
		'mimo_twr.play': (_p, conn) => {
			host.own(conn);
			const r = needRun();
			if (r.state !== 'running') wrong(r, 'Play');
			if (r.config.ladder.mode !== 'manual') refuse('refused', 'wrong_mode', 'The ladder plays itself in auto.');
			if (r.phase !== 'waiting') refuse('refused', 'not_yet', 'A play is in flight.');
			if (!r.rows.at(-1)?.verdict.passed) refuse('refused', 'wrong_state', 'The rung has not passed: iterate first.');
			beginPlay(r, r.repeating ? 'repeat' : 'play');
			return stateOf(r);
		},
		'mimo_twr.level': (params, conn) => {
			// As the service: manual only, between plays; down to any lower rung, up one rung after a pass.
			host.own(conn);
			const r = needRun();
			const at = r.rung ?? 0;
			const top = r.levels.length - 1;
			const notARung = (message: string) => refuse('bad_request', 'not_a_rung', message, { levels_db: [...r.levels] });
			let to: number;
			if (typeof params.rung === 'number') {
				if (!Number.isInteger(params.rung) || params.rung < 0) refuse('bad_request', 'bad_params', '"rung" is a rung\'s place on the ladder, from 0.', { param: 'rung' });
				if (params.rung > top) notARung(`The ladder has ${r.levels.length} rungs; rung ${params.rung} is not one.`);
				to = params.rung;
			} else if (params.delta_db === 1 || params.delta_db === -1) {
				if (params.delta_db === 1 && at >= top) notARung('The run is at the top rung.');
				if (params.delta_db === -1 && at === 0) notARung('The run is at the lowest rung.');
				to = at + params.delta_db;
			} else refuse('bad_request', 'bad_params', '"delta_db" is 1 or -1, a rung up or down.', { param: 'delta_db' });
			if (r.config.ladder.mode !== 'manual') refuse('refused', 'wrong_mode', 'A rung change is not offered in auto.', { mode: 'auto' });
			if (r.state !== 'running' || r.phase === 'iterating' || r.phase === 'playing') wrong(r, 'A rung change');
			const from = r.levels[at];
			const notAvailable = (message: string) => refuse('refused', 'level_not_available', message, { rung: at, asked: to });
			if (to === at) notAvailable(`The run is at ${from} dB.`);
			if (to > at + 1) notAvailable(`A jump up goes one rung at a time, as the automatic step does: the next is ${r.levels[at + 1]} dB.`);
			if (to === at + 1 && !(r.atRung > 0 && r.rows.at(-1)?.verdict.passed)) notAvailable(`The rung at ${from} dB has not passed: the ladder goes up after a pass.`);
			r.rung = to;
			r.atRung = 0;
			r.repeating = false;
			const words = typeof params.rung === 'number' ? 'go to rung' : to < at ? 'rung down' : 'rung up';
			addLog('level', `${words}: from ${from} dB to ${r.levels[to]} dB; the next play is there`);
			stateChanged(true);
			return { level_db: r.levels[to] };
		},
		'mimo_twr.stop': (_p, conn) => {
			const r = needRun();
			if (!isLive()) wrong(r, 'Stop');
			stopBy = host.clientName(conn);
			if (r.phase === 'iterating' || r.phase === 'playing') {
				r.state = 'stopping';
				r.stopAfterPlay = true;
				stateChanged(true);
			} else end(r, 'operator_stop', null, `Stopped by ${stopBy}.`);
			return stateOf(r);
		},
		'mimo_twr.abort': (_p, conn) => {
			const r = needRun();
			if (!isLive()) wrong(r, 'Abort');
			end(r, 'operator_abort', null, `Aborted by ${host.clientName(conn)}.`);
			return stateOf(r);
		},
		'mimo_twr.reset': (_p, conn) => {
			host.own(conn);
			const r = needRun();
			if (isLive() && r.state !== 'held') wrong(r, 'New Run');
			if (r.timer) clearInterval(r.timer);
			run = newRun(r.config, r.derived);
			log = [];
			stateChanged(true);
			return stateOf(run);
		},
		'mimo_twr.clear': (_p, conn) => {
			host.own(conn);
			if (isLive()) wrong(run as Run, 'Clear');
			run = null;
			stateChanged(true);
			return stateOf(run);
		},
		'mimo_twr.log': (params) => {
			const since = typeof params.since === 'number' ? params.since : 0;
			return { entries: log.filter((e) => e.seq >= since), next: log.length };
		},
		'mimo_twr.plays': (params) => {
			const since = typeof params.since === 'number' ? params.since : 0;
			const rows = run?.rows ?? [];
			return { plays: rows.filter((x) => x.index >= since), next: rows.length };
		},
		'mimo_twr.record': (params) => {
			const r = needRun();
			const row = r.rows.find((x) => x.index === params.index);
			if (!row) refuse('not_found', 'play_unknown', `No play ${String(params.index)} in this run.`);
			const points = typeof params.points === 'number' ? params.points : 1024;
			// As the service: the last 8 plays' records are kept; an older play's row comes with no views.
			if (row.index < r.rows.length - 8) return { play: row, views: [] };
			return {
				play: row,
				views: [
					...r.controls.flatMap((ch) => channelViews(r, 'response', ch, points)),
					...r.limits.flatMap((ch) => channelViews(r, 'limit', ch, points)),
					...r.drives.flatMap((ch) => channelViews(r, 'drive', ch, points))
				]
			};
		},
		'mimo_twr.report': () => ({ report: run ? { run_id: run.id, title: run.config.title, plays: run.rows.length, end: run.end } : null }),
		'mimo_twr.subscribe': (params, conn) => {
			let plots: MimoTwrSubscribePlot[];
			let rate = 2;
			if (params.default === true) plots = DEFAULT_PLOTS;
			else {
				if (!Array.isArray(params.plots)) refuse('bad_request', 'bad_params', 'Give the plots, or ask for the default.', { param: 'plots' });
				plots = (params.plots as MimoTwrSubscribePlot[]).map((p) => ({ ...p }));
				for (const p of plots) if (!QUANTITIES.includes(p.quantity)) refuse('bad_request', 'bad_params', `No quantity "${p.quantity}".`, { param: 'plots' });
				rate = typeof params.rate_hz === 'number' ? params.rate_hz : 2;
			}
			subs.set(conn, { rate, plots });
			queueMicrotask(() => dataFor(conn));
			return { default: params.default === true, rate_hz: rate, plots, quantities: QUANTITIES };
		},
		/** A twr-mimo law file: entered as the service will once it runs them, not checked, so the simulator only. */
		'laws.import': (params, conn) => {
			host.own(conn);
			const path = typeof params.path === 'string' ? params.path : '';
			if (!path.startsWith('/') && !/^[A-Za-z]:[\\/]/.test(path)) refuse('bad_request', 'bad_params', 'Give the law file as an absolute path.', { param: 'path' });
			const file = path.split(/[\\/]/).pop() ?? '';
			const sha256 = hashOf(path);
			const have = imported.find((l) => l.id === sha256);
			if (have) return { law: have };
			const unsegmented = /unsegmented/i.test(file);
			const law: MimoTwrLawEntry = {
				id: sha256,
				world: 'twr_mimo',
				builtin: false,
				name: file.replace(/\.(wasm|hfl|zip)$/i, ''),
				version: '0.1.0',
				author: 'Imported',
				summary: 'A law file imported from the data folder.',
				sha256,
				check: { status: 'unchecked', date: null, tool_version: null, cases: [], hardware: false, message: `Not checked: runs on the simulator; a passing check (${MIMO_TWR_CHECK_VERSION}) for this exact file is needed to drive hardware.` },
				params: [GAIN] as MimoTwrLawEntry['params'],
				diagnostics: VALUES,
				shapes: ALL_SHAPES,
				needs: null,
				changes_model: true,
				max_record_len: unsegmented ? 65536 : MAX_FRAMES,
				segmented: !unsegmented,
				limits: null
			};
			imported.push(law);
			return { law };
		}
	};

	return {
		methods,
		isLive,
		liveId: () => (isLive() && run ? run.id : null),
		detach: (conn) => {
			subs.delete(conn);
		},
		seatExpired: () => {
			if (run && isLive()) end(run, 'safe_stop', null, 'Stopped: nobody held control.');
		},
		laws
	};
}
