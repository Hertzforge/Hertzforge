/**
 * The MIMO TWR setup as the operator edits it, and its conversion to and from the protocol's
 * `MimoTwrConfig` (schema/PROTOCOL.md, "MIMO TWR Configuration"). Pure functions only: the
 * service computes every number about the reference set, the grid and the structure, and this
 * module only carries the operator's choices.
 *
 * Numbers are held as numbers; a field that holds no number is NaN, which `localErrors` names
 * before anything is sent. A choice the wire leaves to the service (the identification grid, a
 * control's own gate, a limit's bound) is null.
 *
 * The channels are the channel table's: every enabled control row is a control unless it is taken
 * out of the controls; every enabled drive row is a drive, in the table's order, with its own
 * ceiling; every enabled monitor row, and a control row taken out, is a monitor, a limit channel
 * or not used. On the wire a channel is named by its channel table id, the row's index as text.
 * Each control has its reference column and a monitor may; the columns are offered to the
 * channels by name, never by their place in the set.
 */

import { startRate } from '../stationNow.svelte';
import { sameRate, shownNumber } from '../shownNumber';
import type { ChannelRow, LadderMode, ReportItem } from '$lib/protocol/types';
import type { LawEntry, MimoShape } from '$lib/protocol/mimo';
import type { MimoTwrChannel, MimoTwrConfig, MimoTwrConditioning, MimoTwrLawEntry, MimoTwrLimits, MimoTwrPredictionSettings, MimoTwrReferenceFacts, MimoTwrTolerances } from '$lib/protocol/mimoTwr';
import { MIMO_TWR_DEFAULT_LIMITS, MIMO_TWR_DEFAULT_TOLERANCES } from '$lib/protocol/mimoTwr';
import { lawWireParams, type LawDraft } from '../law/lawForm';
import type { Brought } from '../setupFiles/brought';
import { defaultRecord, type FieldErrors, type RecordDraft } from '../setup';
import { defaultLevels, STANDARD_LEVELS } from '../defaultLevels.svelte';
import { fitOff, offFromWire, offToWire } from '../levelsOff';
import type { LevelOff } from '../levelsOff';

// ---------------------------------------------------------------------------------------------
// The draft

export interface MtwrControlDraft {
	channel: number;
	/** 0 or more; at least one control above 0. */
	weight: number;
	/** The control's own gate, percent; null: the setup's gate. */
	gate_pct: number | null;
}

export interface MtwrDriveDraft {
	channel: number;
	/** At full level, V pk; there is no default: it is the amplifier input. */
	ceiling_vpk: number;
}

export type MtwrInputRole = 'monitor' | 'limit' | 'none';

export interface MtwrInputDraft {
	channel: number;
	role: MtwrInputRole;
	/** A limit channel's bounds about the mean, in its units; null for none. */
	peak: number | null;
	running_rms: number | null;
	rms_window_s: number;
}

export interface MtwrColumnDraft {
	column: string;
	/** The control or monitor it is the reference of, by table index; null for nothing. */
	channel: number | null;
}

export type MtwrRepeatKind = 'once' | 'count' | 'duration';

export interface MtwrDraft {
	title: string;
	/** The run's rate, Hz: the reference set's. */
	fs_hz: number;
	/** The controls, in the table's order. */
	controls: MtwrControlDraft[];
	/** Enabled control rows the operator took out of the controls, by table index. */
	notControls: number[];
	drives: MtwrDriveDraft[];
	/** Every enabled monitor row and every control row taken out, in the table's order. */
	inputs: MtwrInputDraft[];
	reference: { sha256: string; columns: MtwrColumnDraft[]; /** What the setup opened or the seed taken said of the reference it brought. */ brought?: Brought & { sha256: string } };
	conditioning: MimoTwrConditioning;
	identification: { grid_points: number | null; coherence_floor: number; level_db: number; max_drive_vrms: number };
	prediction: MimoTwrPredictionSettings;
	ladder: {
		rungs_db: number[];
		/** One for each level: whether its alarms or aborts are switched off. */
		off: LevelOff[];
		mode: LadderMode;
		max_plays_per_rung: number;
		repeats: { kind: MtwrRepeatKind; count: number; duration_s: number };
		correct_between_repeats: boolean;
		end_on_repeat_miss: boolean;
	};
	/** The law and its parameters; the id empty until the catalog has named its first law. */
	law: LawDraft;
	tolerances: MimoTwrTolerances;
	limits: MimoTwrLimits;
	/** The band the errors and the identification are judged over, Hz; null for the reference's band. */
	band_hz: [number, number] | null;
	/** The run's record: the operator's words and whether the folder keeps the time histories. */
	record: RecordDraft;
	metadata: { key: string; label: string; value: string }[];
}

export const MAX_CONTROLS = 24;
export const MAX_DRIVES = 12;
export const MAX_LIMITS = 8;
export const GRID_POINTS = [1024, 2048, 4096, 8192, 16384];
export const RATES = [1024, 2048, 2560, 4096, 5120, 8192, 10240, 12800, 16384, 20480, 25600, 32768, 51200];

/** The protocol's defaults (PROTOCOL.md, "MIMO TWR Configuration"); the rate is the set's once one is imported. */
export function defaultMtwrSetup(): MtwrDraft {
	return {
		title: 'MIMO TWR',
		fs_hz: startRate(8192),
		controls: [],
		notControls: [],
		drives: [],
		inputs: [],
		reference: { sha256: '', columns: [] },
		conditioning: { remove_mean: true, highpass_hz: null, fix_ends: true, lead_in_s: 0.5, lead_out_s: 0.5 },
		identification: { grid_points: null, coherence_floor: 0.8, level_db: -20, max_drive_vrms: 1 },
		prediction: { judge_reachable: false, peak_velocity: null, displacement_pkpk: null },
		ladder: { rungs_db: defaultLevels(), off: fitOff(null, defaultLevels().length), mode: 'auto', max_plays_per_rung: 8, repeats: { kind: 'once', count: 2, duration_s: 60 }, correct_between_repeats: false, end_on_repeat_miss: false },
		law: { id: '', params: {} },
		tolerances: { ...MIMO_TWR_DEFAULT_TOLERANCES },
		limits: { ...MIMO_TWR_DEFAULT_LIMITS },
		band_hz: null,
		record: defaultRecord(),
		metadata: [{ key: 'run_number', label: 'Run Number', value: '' }]
	};
}

const arr = <T>(v: unknown, fallback: T[]): T[] => (Array.isArray(v) ? (v as T[]) : fallback);

/** A draft read back from storage, every section filled from the defaults where it is missing. */
export function mergeMtwrSetup(saved: Partial<MtwrDraft> | null): MtwrDraft {
	const base = defaultMtwrSetup();
	if (!saved || typeof saved !== 'object') return base;
	const out = { ...base, ...saved } as MtwrDraft;
	out.controls = arr(saved.controls, []);
	out.notControls = arr(saved.notControls, []);
	out.drives = arr(saved.drives, []);
	out.inputs = arr(saved.inputs, []);
	out.reference = { ...base.reference, ...(saved.reference ?? {}) };
	out.reference.columns = arr(out.reference.columns, []);
	out.conditioning = { ...base.conditioning, ...(saved.conditioning ?? {}) };
	out.identification = { ...base.identification, ...(saved.identification ?? {}) };
	out.prediction = { ...base.prediction, ...(saved.prediction ?? {}) };
	out.ladder = { ...base.ladder, ...(saved.ladder ?? {}) };
	out.ladder.rungs_db = arr(out.ladder.rungs_db, base.ladder.rungs_db);
	out.ladder.off = fitOff(out.ladder.off, out.ladder.rungs_db.length);
	out.ladder.repeats = { ...base.ladder.repeats, ...(saved.ladder?.repeats ?? {}) };
	out.law = { ...base.law, ...(saved.law ?? {}) };
	out.tolerances = { ...base.tolerances, ...(saved.tolerances ?? {}) };
	out.limits = { ...base.limits, ...(saved.limits ?? {}) };
	out.band_hz = Array.isArray(saved.band_hz) && saved.band_hz.length === 2 ? [saved.band_hz[0], saved.band_hz[1]] : null;
	out.record = { ...base.record, ...(saved.record ?? {}) };
	out.metadata = arr(saved.metadata, base.metadata);
	return out;
}

// ---------------------------------------------------------------------------------------------
// The channels

/** A channel's wire id: its channel table index, as text. */
export const wireId = (index: number) => String(index);

/**
 * The draft's channels fitted to the table: every enabled control row a control (unless taken
 * out), its weight and gate kept; every enabled drive row a drive in the table's order, its ceiling
 * kept (a new one to be given); every enabled monitor row and every control row taken out an input,
 * its role and bounds kept (a new one a monitor). A column assigned to a channel that is no longer
 * a control or a monitor goes back to nothing. Returns whether anything changed.
 */
export function fitMtwrChannels(d: MtwrDraft, rows: ChannelRow[]): boolean {
	// A table not read yet holds no rows: the draft keeps what it has.
	if (!rows.length) return false;
	const before = JSON.stringify([d.controls, d.notControls, d.drives, d.inputs, d.reference.columns]);
	const on = rows.filter((r) => r.enabled);
	const controlRows = on.filter((r) => r.role === 'control').map((r) => r.index);
	d.notControls = d.notControls.filter((i) => controlRows.includes(i));
	const keptControls = new Map(d.controls.map((c) => [c.channel, c]));
	d.controls = controlRows.filter((i) => !d.notControls.includes(i)).map((i) => keptControls.get(i) ?? { channel: i, weight: 1, gate_pct: null });
	const keptDrives = new Map(d.drives.map((x) => [x.channel, x]));
	d.drives = on.filter((r) => r.role === 'drive').map((r) => keptDrives.get(r.index) ?? { channel: r.index, ceiling_vpk: NaN });
	const keptInputs = new Map(d.inputs.map((x) => [x.channel, x]));
	d.inputs = on
		.filter((r) => r.role === 'monitor' || (r.role === 'control' && d.notControls.includes(r.index)))
		.map((r) => keptInputs.get(r.index) ?? { channel: r.index, role: 'monitor', peak: null, running_rms: null, rms_window_s: 0.1 });
	const referable = new Set([...d.controls.map((c) => c.channel), ...d.inputs.filter((x) => x.role === 'monitor').map((x) => x.channel)]);
	for (const c of d.reference.columns) if (c.channel !== null && !referable.has(c.channel)) c.channel = null;
	return JSON.stringify([d.controls, d.notControls, d.drives, d.inputs, d.reference.columns]) !== before;
}

/** Make an enabled control row a control again, or take it out of the controls (a monitor, a limit or nothing). */
export function setControl(d: MtwrDraft, rows: ChannelRow[], channel: number, control: boolean) {
	d.notControls = control ? d.notControls.filter((c) => c !== channel) : [...new Set([...d.notControls, channel])];
	if (control) d.inputs = d.inputs.filter((x) => x.channel !== channel);
	fitMtwrChannels(d, rows);
}

/** Give an input its part; a channel that stops being a monitor loses its reference column. */
export function setInputRole(d: MtwrDraft, channel: number, role: MtwrInputRole) {
	const x = d.inputs.find((i) => i.channel === channel);
	if (!x) return;
	x.role = role;
	if (role !== 'monitor') for (const c of d.reference.columns) if (c.channel === channel) c.channel = null;
}

export function shapeOf(controls: number, drives: number): MimoShape {
	return controls === drives ? 'square' : controls > drives ? 'more_controls_than_drives' : 'fewer_controls_than_drives';
}

export const SHAPE_WORDS: Record<MimoShape, string> = {
	square: 'as many controls as drives',
	more_controls_than_drives: 'more controls than drives',
	fewer_controls_than_drives: 'fewer controls than drives'
};

// ---------------------------------------------------------------------------------------------
// The reference set

const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '');

/** A place as it is written, `12X+`, with its sign (`+` where none is written); empty for any other text. */
function placeOf(text: string): string {
	const m = /^(\d+)([A-Z][A-Z]*)([+-]?)$/.exec(text.trim().toUpperCase());
	return m ? `${m[1]}${m[2]}${m[3] || '+'}` : '';
}

/** The node and direction a channel's row states, `12X+`, or empty. */
export const rowPlace = (r: ChannelRow | undefined): string => (r && r.node !== null && r.node !== undefined && r.direction ? placeOf(`${r.node}${r.direction}`) : '');

/**
 * The columns of a set offered to the run's controls and monitors, each by what it is called and
 * never by its place in the set: a column named for a node and direction goes to the one channel
 * there; any other, and one no row states the place of, to the one channel described so or of that
 * number. A column that fits no channel, or more than one, goes to nothing and is given by hand.
 */
export function offerColumns(names: readonly string[], controls: readonly number[], monitors: readonly number[], rows: readonly ChannelRow[]): MtwrColumnDraft[] {
	const out: MtwrColumnDraft[] = names.map((column) => ({ column, channel: null }));
	const row = (i: number) => rows.find((x) => x.index === i);
	for (const c of out) {
		const place = placeOf(c.column);
		const fits = [...controls, ...monitors].filter((i) => {
			const r = row(i);
			const [stated, called] = [rowPlace(r), placeOf(r?.description ?? '')];
			if (place) return stated === place || called === place;
			return norm(c.column) !== '' && (norm(r?.description ?? '') === norm(c.column) || String(i) === c.column.trim());
		});
		// a row called one place that states another is neither
		const clash = fits.some((i) => place && placeOf(row(i)?.description ?? '') && rowPlace(row(i)) && placeOf(row(i)!.description) !== rowPlace(row(i)));
		if (fits.length === 1 && !clash) c.channel = fits[0];
	}
	const held = out.map((c) => c.channel);
	for (const c of out) if (c.channel !== null && held.filter((x) => x === c.channel).length > 1) c.channel = null;
	return out;
}

/** What each control is fed, by name: its channel, what the row calls it and where it is, its column, and whether the two names are of different places. */
export function feeds(d: MtwrDraft, rows: readonly ChannelRow[]): { channel: number; name: string; place: string; column: string | null; differs: boolean }[] {
	return d.controls.map(({ channel }) => {
		const r = rows.find((x) => x.index === channel);
		const column = d.reference.columns.find((c) => c.channel === channel)?.column ?? null;
		const place = rowPlace(r);
		const own = place || placeOf(r?.description ?? '');
		const of = placeOf(column ?? '');
		return { channel, name: r?.description ?? '', place, column, differs: !!own && !!of && own !== of };
	});
}

/** Take an imported set: its rate becomes the run's, and its columns are offered to the channels. */
export function useReference(d: MtwrDraft, set: MimoTwrReferenceFacts, rows: readonly ChannelRow[]) {
	const brought = d.reference.brought;
	d.reference = {
		...(brought ? { brought } : {}),
		sha256: set.sha256,
		columns: offerColumns(
			set.columns.map((c) => c.name),
			d.controls.map((c) => c.channel),
			d.inputs.filter((x) => x.role === 'monitor').map((x) => x.channel),
			rows
		)
	};
	d.fs_hz = set.rate_hz;
}

/** Assign a column to a channel (a control or a monitor) or to nothing; a channel holds one column. */
export function assignColumn(d: MtwrDraft, column: string, channel: number | null) {
	for (const c of d.reference.columns) {
		if (c.column === column) c.channel = channel;
		else if (channel !== null && c.channel === channel) c.channel = null;
	}
}

// ---------------------------------------------------------------------------------------------
// The law

/** Why a law of the catalog cannot run this setup, in plain words, or null when it can. */
export function lawRefusal(law: LawEntry, controls: number, drives: number): string | null {
	const e = law as unknown as MimoTwrLawEntry;
	const shape = shapeOf(controls, drives);
	if (controls > 0 && drives > 0 && e.shapes && !e.shapes.includes(shape)) return `Not for ${SHAPE_WORDS[shape]}: ${law.name} does not accept that shape.`;
	return null;
}

// ---------------------------------------------------------------------------------------------
// To and from the protocol

const num = (v: number | null) => (v === null ? null : v);

/** The configuration the draft describes, every field explicit. Call `localErrors` first. */
export function toMtwrConfig(d: MtwrDraft, law: LawEntry | null): MimoTwrConfig {
	const channels: MimoTwrChannel[] = [
		...d.controls.map((c): MimoTwrChannel => ({ channel: wireId(c.channel), role: 'control', weight: c.weight, gate_pct: num(c.gate_pct) })),
		...d.inputs
			.filter((x) => x.role !== 'none')
			.map((x): MimoTwrChannel => (x.role === 'limit' ? { channel: wireId(x.channel), role: 'limit', limit: { peak: num(x.peak), running_rms: num(x.running_rms), rms_window_s: x.rms_window_s } } : { channel: wireId(x.channel), role: 'monitor' })),
		...d.drives.map((x): MimoTwrChannel => ({ channel: wireId(x.channel), role: 'drive', ceiling_vpk: x.ceiling_vpk }))
	];
	const rp = d.ladder.repeats;
	return {
		title: d.title.trim(),
		fs_hz: d.fs_hz,
		channels,
		reference: { sha256: d.reference.sha256, columns: d.reference.columns.map((c) => ({ column: c.column, channel: c.channel === null ? null : wireId(c.channel) })) },
		conditioning: { ...d.conditioning },
		identification: { ...d.identification },
		prediction: { ...d.prediction },
		ladder: {
			rungs_db: [...d.ladder.rungs_db],
			mode: d.ladder.mode,
			max_plays_per_rung: d.ladder.max_plays_per_rung,
			repeats: rp.kind === 'once' ? { kind: 'once' } : rp.kind === 'count' ? { kind: 'count', count: rp.count } : { kind: 'duration', duration_s: rp.duration_s },
			correct_between_repeats: d.ladder.correct_between_repeats,
			end_on_repeat_miss: d.ladder.end_on_repeat_miss,
			...offToWire(d.ladder.rungs_db, d.ladder.off)
		},
		law: { id: d.law.id, params: lawWireParams(law, d.law.params) },
		tolerances: { ...d.tolerances },
		limits: { ...d.limits },
		operator: d.record.operator.trim(),
		article: d.record.article.trim(),
		notes: d.record.notes.trim(),
		specification: d.record.document.trim() || d.record.clause.trim() ? { document: d.record.document.trim(), clause: d.record.clause.trim() } : null,
		record: { streams: d.record.streams },
		metadata: d.metadata.map((m) => ({ ...m })),
		...(d.band_hz ? { band_hz: [d.band_hz[0], d.band_hz[1]] as [number, number] } : {})
	};
}

/** The draft for a configuration the service holds; what it leaves out takes the defaults. */
export function fromMtwrConfig(c: MimoTwrConfig): MtwrDraft {
	const base = defaultMtwrSetup();
	const idx = (s: string | null) => (s === null ? null : Number(s));
	const chans = c.channels ?? [];
	const rp = c.ladder?.repeats ?? { kind: 'once' };
	const spec = (c.specification ?? null) as { document?: string; clause?: string } | null;
	return {
		title: c.title ?? '',
		fs_hz: c.fs_hz,
		controls: chans.filter((x) => x.role === 'control').map((x) => ({ channel: Number(x.channel), weight: x.weight ?? 1, gate_pct: x.gate_pct ?? null })),
		notControls: [],
		drives: chans.filter((x) => x.role === 'drive').map((x) => ({ channel: Number(x.channel), ceiling_vpk: x.ceiling_vpk ?? NaN })),
		inputs: chans
			.filter((x) => x.role === 'monitor' || x.role === 'limit')
			.map((x) => ({ channel: Number(x.channel), role: x.role as MtwrInputRole, peak: x.limit?.peak ?? null, running_rms: x.limit?.running_rms ?? null, rms_window_s: x.limit?.rms_window_s ?? 0.1 })),
		reference: { sha256: c.reference?.sha256 ?? '', columns: (c.reference?.columns ?? []).map((a) => ({ column: a.column, channel: idx(a.channel) })) },
		conditioning: { ...base.conditioning, ...(c.conditioning ?? {}) },
		identification: { ...base.identification, ...(c.identification ?? {}) },
		prediction: { ...base.prediction, ...(c.prediction ?? {}) },
		ladder: {
			rungs_db: [...(c.ladder?.rungs_db ?? STANDARD_LEVELS)],
			off: offFromWire(c.ladder?.rungs_db ?? STANDARD_LEVELS, c.ladder),
			mode: c.ladder?.mode ?? base.ladder.mode,
			max_plays_per_rung: c.ladder?.max_plays_per_rung ?? base.ladder.max_plays_per_rung,
			repeats: { kind: rp.kind, count: rp.kind === 'count' ? rp.count : base.ladder.repeats.count, duration_s: rp.kind === 'duration' ? rp.duration_s : base.ladder.repeats.duration_s },
			correct_between_repeats: c.ladder?.correct_between_repeats ?? false,
			end_on_repeat_miss: c.ladder?.end_on_repeat_miss ?? false
		},
		law: { id: c.law?.id ?? '', params: { ...((c.law?.params ?? {}) as LawDraft['params']) } },
		tolerances: { ...base.tolerances, ...(c.tolerances ?? {}) },
		limits: { ...base.limits, ...(c.limits ?? {}) },
		record: {
			operator: c.operator ?? '',
			article: typeof c.article === 'string' ? c.article : '',
			notes: c.notes ?? '',
			document: spec?.document ?? '',
			clause: spec?.clause ?? '',
			streams: c.record?.streams ?? true
		},
		metadata: (c.metadata ?? []).map((m) => ({ ...m })),
		band_hz: c.band_hz ? [c.band_hz[0], c.band_hz[1]] : null
	};
}

// ---------------------------------------------------------------------------------------------
// Where a finding belongs

export type MtwrSection = 'channels' | 'reference' | 'identification' | 'prediction' | 'tolerances' | 'ladder' | 'law' | 'record';

export const MTWR_SECTIONS: { id: MtwrSection; label: string }[] = [
	{ id: 'channels', label: 'Channels' },
	{ id: 'reference', label: 'Reference & Conditioning' },
	{ id: 'identification', label: 'Identification' },
	{ id: 'prediction', label: 'Prediction' },
	{ id: 'ladder', label: 'Schedule' },
	{ id: 'law', label: 'Control' },
	{ id: 'tolerances', label: 'Limits' },
	{ id: 'record', label: 'Run Record' }
];

/**
 * The editor's key for a service finding. A field path loses its `config.` head and its brackets;
 * a channel row's finding goes to the draft's row (`channels[3].ceiling_vpk` on the drive of
 * channel 7 is `drives.<i>.ceiling_vpk`), found through the configuration sent; a column's goes to
 * the reference.
 */
export function mtwrItemKey(item: Pick<ReportItem, 'field' | 'channel'> & { reason: string }, sent: MimoTwrConfig | null): string {
	const f = item.field;
	if (!f) return item.channel !== undefined && item.channel !== null ? 'channels' : 'setup';
	const path = f.replace(/^config\./, '').replace(/\[(\d+)\]/g, '.$1');
	if (path.startsWith('station')) return 'channels';
	const m = /^channels\.(\d+)(?:\.(.*))?$/.exec(path);
	if (m && sent) {
		const row = sent.channels[Number(m[1])];
		const rest = m[2] ?? '';
		if (!row) return 'channels';
		if (row.role === 'drive' && rest === 'ceiling_vpk') return `drives.${sentIndex(sent, 'drive', row.channel)}.ceiling_vpk`;
		if (row.role === 'control' && (rest === 'weight' || rest === 'gate_pct')) return `controls.${sentIndex(sent, 'control', row.channel)}.${rest}`;
		// A limit channel's bounds are kept by its table index.
		if (row.role === 'limit' && rest.startsWith('limit')) return `inputs.${row.channel}.${rest.replace(/^limit\.?/, '') || 'peak'}`;
		return 'channels';
	}
	if (path.startsWith('channels')) return 'channels';
	if (path.startsWith('reference')) return path.startsWith('reference.columns') ? 'reference.columns' : 'reference.sha256';
	if (path.startsWith('law')) return path === 'law' ? 'law.id' : path;
	if (path.startsWith('ladder.rungs_db')) return 'ladder.rungs_db';
	if (path.startsWith('ladder.repeats')) return 'ladder.repeats';
	return path;
}

function sentIndex(sent: MimoTwrConfig, role: string, channel: string): number {
	return sent.channels.filter((x) => x.role === role).findIndex((x) => x.channel === channel);
}

export function mtwrByKey(items: { field?: string | null; reason: string; message: string }[], sent: MimoTwrConfig | null): FieldErrors {
	const out: FieldErrors = {};
	for (const it of items) {
		const k = mtwrItemKey(it as Pick<ReportItem, 'field'> & { reason: string }, sent);
		if (!(out[k] ??= []).includes(it.message)) out[k].push(it.message);
	}
	return out;
}

/** The section a key belongs to. */
export function mtwrSectionOf(key: string): MtwrSection {
	if (/^(channels|controls|drives|inputs|station|table)(\.|$)/.test(key)) return 'channels';
	if (/^(title|operator|article|notes|specification|record|metadata)(\.|$)/.test(key)) return 'record';
	if (/^(reference|conditioning|fs_hz)(\.|$)/.test(key)) return 'reference';
	if (/^identification(\.|$)/.test(key)) return 'identification';
	if (/^prediction(\.|$)/.test(key)) return 'prediction';
	if (/^(tolerances|limits)(\.|$)/.test(key)) return 'tolerances';
	if (/^ladder(\.|$)/.test(key)) return 'ladder';
	if (/^law(\.|$)/.test(key)) return 'law';
	return 'channels';
}

// ---------------------------------------------------------------------------------------------
// What the editor can say before anything is sent

const NUMBER = 'Enter a number.';
const WHOLE = 'Enter a whole number.';

function add(map: FieldErrors, key: string, message: string) {
	(map[key] ??= []).push(message);
}

function need(map: FieldErrors, key: string, v: number, whole = false) {
	if (!Number.isFinite(v)) add(map, key, whole ? WHOLE : NUMBER);
	else if (whole && !Number.isInteger(v)) add(map, key, WHOLE);
}

function needOptional(map: FieldErrors, key: string, v: number | null) {
	if (v !== null && !Number.isFinite(v)) add(map, key, NUMBER);
}

/**
 * What the editor can name before the service is asked: fields that hold no number, a title that
 * is empty, too few or too many controls, drives or limit channels, a drive without its ceiling, a
 * limit channel without a bound, no reference set or a control without its column, the run's rate
 * other than the set's, rungs that do not rise to full level, and bands out of order.
 */
export function localErrors(d: MtwrDraft, set: MimoTwrReferenceFacts | null = null): FieldErrors {
	const out: FieldErrors = {};
	if (!d.title.trim()) add(out, 'title', 'Give the test a title.');
	if (!d.controls.length) add(out, 'channels.controls', 'Switch on at least one control row in the channel table.');
	else if (d.controls.length > MAX_CONTROLS) add(out, 'channels.controls', `At most ${MAX_CONTROLS} controls; this table has ${d.controls.length}.`);
	if (!d.drives.length) add(out, 'channels.drives', 'Switch on at least one drive row in the channel table.');
	else if (d.drives.length > MAX_DRIVES) add(out, 'channels.drives', `At most ${MAX_DRIVES} drives; this table has ${d.drives.length}.`);
	const limits = d.inputs.filter((x) => x.role === 'limit');
	if (limits.length > MAX_LIMITS) add(out, 'channels.limits', `At most ${MAX_LIMITS} limit channels; ${limits.length} are set.`);
	d.controls.forEach((c, i) => {
		need(out, `controls.${i}.weight`, c.weight);
		if (Number.isFinite(c.weight) && c.weight < 0) add(out, `controls.${i}.weight`, 'A weight is 0 or more.');
		needOptional(out, `controls.${i}.gate_pct`, c.gate_pct);
		if (c.gate_pct !== null && Number.isFinite(c.gate_pct) && !(c.gate_pct > 0 && c.gate_pct <= 100)) add(out, `controls.${i}.gate_pct`, 'A gate is above 0 and at most 100 %.');
	});
	if (d.controls.length && d.controls.every((c) => c.weight === 0)) add(out, 'channels.controls', 'At least one control has a weight above 0.');
	d.drives.forEach((x, i) => {
		if (!Number.isFinite(x.ceiling_vpk)) add(out, `drives.${i}.ceiling_vpk`, "Give the drive's ceiling in volts peak. There is no default: it is your amplifier input.");
		else if (x.ceiling_vpk <= 0 || x.ceiling_vpk > 10) add(out, `drives.${i}.ceiling_vpk`, 'The ceiling is above 0 and at most 10 V pk.');
	});
	for (const x of limits) {
		needOptional(out, `inputs.${x.channel}.peak`, x.peak);
		needOptional(out, `inputs.${x.channel}.running_rms`, x.running_rms);
		need(out, `inputs.${x.channel}.rms_window_s`, x.rms_window_s);
		if (x.peak === null && x.running_rms === null) add(out, `inputs.${x.channel}.peak`, 'Give a peak bound, a running rms bound, or both.');
		if (x.peak !== null && Number.isFinite(x.peak) && x.peak <= 0) add(out, `inputs.${x.channel}.peak`, 'The peak bound is above 0.');
		if (x.running_rms !== null && Number.isFinite(x.running_rms) && x.running_rms <= 0) add(out, `inputs.${x.channel}.running_rms`, 'The rms bound is above 0.');
	}
	if (!d.reference.sha256) add(out, 'reference.sha256', 'Import the reference set.');
	else {
		const assigned = new Set(d.reference.columns.map((c) => c.channel).filter((c) => c !== null));
		const missing = d.controls.filter((c) => !assigned.has(c.channel)).map((c) => c.channel);
		if (missing.length) add(out, 'reference.columns', `${missing.length === 1 ? `Control ${missing[0]} has` : `Controls ${missing.join(', ')} have`} no reference column: assign one to every control.`);
	}
	need(out, 'fs_hz', d.fs_hz);
	if (set && Number.isFinite(d.fs_hz) && !sameRate(d.fs_hz, set.rate_hz)) add(out, 'fs_hz', `The set is at ${shownNumber(set.rate_hz)} Hz; the run's rate must be the set's.`);
	const c = d.conditioning;
	needOptional(out, 'conditioning.highpass_hz', c.highpass_hz);
	if (c.highpass_hz !== null && Number.isFinite(c.highpass_hz) && c.highpass_hz <= 0) add(out, 'conditioning.highpass_hz', 'The high-pass corner is above 0 Hz.');
	need(out, 'conditioning.lead_in_s', c.lead_in_s);
	need(out, 'conditioning.lead_out_s', c.lead_out_s);
	const id = d.identification;
	need(out, 'identification.coherence_floor', id.coherence_floor);
	if (Number.isFinite(id.coherence_floor) && !(id.coherence_floor > 0 && id.coherence_floor < 1)) add(out, 'identification.coherence_floor', 'The coherence floor is above 0 and under 1.');
	need(out, 'identification.level_db', id.level_db);
	need(out, 'identification.max_drive_vrms', id.max_drive_vrms);
	needOptional(out, 'prediction.peak_velocity', d.prediction.peak_velocity);
	needOptional(out, 'prediction.displacement_pkpk', d.prediction.displacement_pkpk);
	const t = d.tolerances;
	need(out, 'tolerances.gate_pct', t.gate_pct);
	need(out, 'tolerances.envelope_alarm_frac', t.envelope_alarm_frac);
	need(out, 'tolerances.envelope_abort_frac', t.envelope_abort_frac);
	need(out, 'tolerances.envelope_points_out', t.envelope_points_out, true);
	if (Number.isFinite(t.envelope_abort_frac) && !(t.envelope_abort_frac > 0 && t.envelope_abort_frac <= 1)) add(out, 'tolerances.envelope_abort_frac', 'The abort band is above 0 and at most 1 of the reference\'s peak.');
	if (Number.isFinite(t.envelope_alarm_frac) && Number.isFinite(t.envelope_abort_frac) && t.envelope_alarm_frac > t.envelope_abort_frac) add(out, 'tolerances.envelope_alarm_frac', 'The alarm band is at most the abort band.');
	if (Number.isInteger(t.envelope_points_out) && !(t.envelope_points_out >= 1 && t.envelope_points_out <= 64)) add(out, 'tolerances.envelope_points_out', 'Samples out in a row run from 1 to 64.');
	for (const k of ['max_peak_rise_db', 'max_line_rise_db', 'first_drive_ratio'] as const) need(out, `limits.${k}`, d.limits[k]);
	for (const k of ['max_peak_rise_db', 'max_line_rise_db'] as const) if (Number.isFinite(d.limits[k]) && d.limits[k] > 120) add(out, `limits.${k}`, 'A rise a play is at most 120 dB.');
	if (Number.isFinite(d.limits.first_drive_ratio) && d.limits.first_drive_ratio > 10) add(out, 'limits.first_drive_ratio', 'The first drive bound is at most 10 times the reference.');
	for (const k of ['divergence_plays', 'law_misses'] as const) need(out, `limits.${k}`, d.limits[k], true);
	// The unseen drive's limits: off (null), or above 0 and at most 100 percent, an alarm at most its stop.
	for (const [what, ak, sk] of [
		['share', 'unseen_share_alarm_pct', 'unseen_share_stop_pct'],
		['peak', 'unseen_peak_alarm_pct', 'unseen_peak_stop_pct']
	] as const) {
		const [a, s] = [d.limits[ak], d.limits[sk]];
		const ok = (v: number | null) => v === null || (Number.isFinite(v) && v > 0 && v <= 100);
		for (const [k, v] of [[ak, a], [sk, s]] as const) if (!ok(v)) add(out, `limits.${k}`, `The unseen drive's ${what} limit is above 0 and at most 100 %, or off.`);
		if (a !== null && s !== null && ok(a) && ok(s) && a > s) add(out, `limits.${ak}`, `The unseen drive's ${what} alarm is at most its stop.`);
	}
	const l = d.ladder;
	if (!l.rungs_db.length) add(out, 'ladder.rungs_db', 'Give at least one level.');
	else if (l.rungs_db.some((v) => !Number.isFinite(v))) add(out, 'ladder.rungs_db', 'Every level is a number, in dB.');
	else if (l.rungs_db.some((v, i) => i > 0 && v <= l.rungs_db[i - 1])) add(out, 'ladder.rungs_db', 'The levels rise from one to the next.');
	else if (Math.abs(l.rungs_db[l.rungs_db.length - 1]) > 1e-9) add(out, 'ladder.rungs_db', 'The last level is full level, 0 dB.');
	need(out, 'ladder.max_plays_per_rung', l.max_plays_per_rung, true);
	if (Number.isInteger(l.max_plays_per_rung) && (l.max_plays_per_rung < 1 || l.max_plays_per_rung > 8)) add(out, 'ladder.max_plays_per_rung', 'From 1 to 8 plays a level.');
	if (l.repeats.kind === 'count') need(out, 'ladder.repeats', l.repeats.count, true);
	if (l.repeats.kind === 'duration') need(out, 'ladder.repeats', l.repeats.duration_s);
	if (d.record.clause.trim() && !d.record.document.trim()) add(out, 'specification.document', 'Name the document this clause is from.');
	return out;
}

/** "Rungs in dB" as the operator types them: "-12, -9, -6" into numbers (NaN where not one). */
export function parseRungs(text: string): number[] {
	return text
		.split(/[,\s;]+/)
		.filter((x) => x.trim() !== '')
		.map((x) => Number(x));
}
