/**
 * Seeds: an analysis object in the open project fills part of a test's draft (`project.seeds`,
 * `project.seed`). The analysis service converts the object and answers the part it fills as
 * `sets`, each a dotted member of the configure request and the value put there whole; this module
 * puts them into a copy of the draft's configuration exactly as the analysis side's `seeds.apply`
 * does, and names every member the draft would change before it takes them.
 *
 * A protective number the object gave (an abort band, a ceiling) is never among the `sets`: it
 * comes under `protective`, and is put in only once the operator has typed it. A module whose seed
 * needs a file stored on the control service first (a TWR reference) names the request under
 * `imports`; it is sent only when the operator takes the seed, and the control service checks it as
 * it checks a file the operator picks. An import whose `service` is `analysis` is sent there: it
 * writes a file on this computer (Playback's drive), and only then. Nothing here applies, arms or starts anything: the draft then
 * goes through the same configure call and checks as one typed in.
 */

import { counted } from '$lib/viz/format';
import { newestIssued } from '$lib/project/issued';
import type { ChannelRow } from '$lib/protocol/types';
import { shownNumber } from '../shownNumber';
import { valueWords, wordsOf } from './settingWords';
import { withoutLimits } from '../table';
import { applyRows } from '../tableHome';
import { canonical, marked, type SeedStanding, type SetupModule, type SetupOrigin } from './setupFile';

/** The modules a project object can seed, in the order a person meets them. */
export const SEED_MODULES: readonly SetupModule[] = ['random', 'sine', 'srs', 'classical_shock', 'twr', 'mixed', 'mimo_random', 'mimo_sine', 'mimo_shock', 'mimo_mixed', 'mimo_twr', 'playback'];

/** What an offered object with several curves is read at: a time history's record, a specification's
 *  channel, or nothing where the test takes the whole matrix. */
export function readBy(module: SetupModule): 'record' | 'channel' | null {
	if (module.startsWith('mimo_') || module === 'playback') return null;
	return module === 'classical_shock' || module === 'twr' ? 'record' : 'channel';
}

/** One object `project.seeds` offers. */
export interface SeedOffer {
	name: string;
	kind: string;
	fills: string;
	holds: string;
	/** The channels (or records) it could be read at. */
	channels: string[];
	/** Mixed Mode: the tones beside the floor. */
	tones?: string;
	/** Why it cannot fill the setup, in words, where it cannot. */
	refused?: string;
	/** The revision of an issued specification it is, by the name given at issue; the object may be called something else. */
	issued?: { specification: string; revision: string; at: string; superseded_by: string | null; label: string };
	/** The run that brought it, by its id: it is that run's own copy of what it ran to. */
	of_run?: string;
}

export interface SeedSet {
	path: string;
	value: unknown;
}

export interface ProtectiveNumber extends SeedSet {
	/** What the number is, in words. */
	words: string;
}

export interface SeedImport {
	/** The service asked; the control service when it is not named. */
	service?: 'control' | 'analysis';
	method: string;
	params: Record<string, unknown>;
	/** Where the stored reference is put. */
	set: string;
}

/** The station's channel table with a control row for each control the specification names. */
export interface SeedTable {
	/** The whole table, for `channels.set`. */
	rows: ChannelRow[];
	controls: { control: string; channel: number | null; matched: 'dof' | 'name' | null }[];
	unmatched: { control: string; channel: number | null; why: string; how: string }[];
	/** Inputs that were controls and the specification does not name. */
	turned_monitor: number[];
	/** Whether the station's table was there to match the controls to. */
	compared?: boolean;
	summary: string;
}

/** Where one control of the specification goes, and what is put there. */
export interface SeedMapping {
	/** The control's place in the specification, from 1. */
	number: number;
	/** Its DOF, as the specification names it. */
	control: string;
	/** The station's channel; null where no one row was matched. */
	channel: number | null;
	name: string;
	matched: 'dof' | 'name' | null;
	puts: string[];
}

/** Every member of the module's setup, by what a seed does with it (`*` for a list's item). */
export interface SeedFields {
	/** A seed may set it. */
	filled: string[];
	/** None does; the draft keeps its own. */
	left: string[];
	/** None may: it protects the article, the shaker or the person's judgement. */
	never: string[];
}

/** One thing of running the test a seed leaves as the draft has it. */
export interface NotFilled {
	label: string;
	/** What the specification says of it. */
	lines: string[];
	why: string;
}

export const notFilledWords = (each: NotFilled): string => [each.lines.join('; '), each.why].filter(Boolean).map((said) => (/[.?!]$/.test(said) ? said : `${said}.`)).join(' ');

/** What `project.seed` answers. */
export interface SeedAnswer {
	/** A test with several controls: the channel table the seed goes into. */
	channel_table?: SeedTable;
	/** Whether the module runs the specification on its own lines, and the lines it offers where it does not. */
	lines?: { as_specified: boolean; offer: ({ fs_hz: number; n_pts: number; words: string } & Record<string, unknown>) | null; why?: string };
	module: SetupModule;
	sets: SeedSet[];
	protective: ProtectiveNumber[];
	imports: SeedImport[];
	notes: string[];
	/** What the specification says of running the test that the draft keeps its own of, and why. An older service gives none. */
	not_filled?: NotFilled[];
	/** The channels a seed for several controls fills, in the order of the draft's controls. */
	controls?: string[];
	/** Where each control goes, in the specification's order. */
	mapping?: SeedMapping[];
	/** Each control no one row of the table could be matched to; nothing is filled while there is one. */
	stopped?: { control: string; why: string; how: string }[];
	fields?: SeedFields;
	/** What the specification already did to a waveform, each as "high-pass filtered at 5 Hz"; a record as measured has none. */
	prepared?: string[];
	/** What the specification leaves open and the seed wrote in its place; each is among the notes too. */
	findings?: Record<string, unknown>[];
	origin: Extract<SetupOrigin, { kind: 'seed' }>;
	/** What it fills, for a person to read: each member's path, what it is called and its value a line at a time. An older service gives none. */
	shown?: { path: string; label: string; lines: string[] }[];
}

type Config = Record<string, unknown>;

const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);

/** A plain copy, of reactive state too. */
const copy = <T>(v: T): T => (v === undefined ? v : (JSON.parse(JSON.stringify(v)) as T));

/** `config` with each of `sets` put in, in order: the analysis side's `seeds.apply`. */
export function applySets(config: Config, sets: readonly SeedSet[]): Config {
	const out = copy(config);
	for (const s of sets) {
		const keys = s.path.split('.');
		let at: unknown = out;
		for (const key of keys.slice(0, -1)) {
			if (Array.isArray(at)) {
				if (!isObject(at[Number(key)]) && !Array.isArray(at[Number(key)])) at[Number(key)] = {};
				at = at[Number(key)];
				continue;
			}
			const o = at as Record<string, unknown>;
			if (!isObject(o[key]) && !Array.isArray(o[key])) o[key] = {};
			at = o[key];
		}
		const last = keys[keys.length - 1];
		const value = copy(s.value);
		if (Array.isArray(at)) at[Number(last)] = value;
		else (at as Record<string, unknown>)[last] = value;
	}
	return out;
}

/** The member of `config` at a dotted path. */
const at = (config: unknown, path: string): unknown => path.split('.').reduce((from: unknown, key) => (from as Config | null | undefined)?.[key], config);

/** The numbers of a protective value, in order. */
export function numbersOf(v: unknown): number[] | null {
	if (typeof v === 'number') return [v];
	if (Array.isArray(v) && v.every((x) => typeof x === 'number')) return v as number[];
	// a pair for each control, one after the other
	if (Array.isArray(v) && v.length && v.every((x) => Array.isArray(x) && x.every((y) => typeof y === 'number'))) return (v as number[][]).flat();
	return null;
}

/** A protective value as the operator types it: its numbers, separated by commas. */
export function typedForm(v: unknown): string {
	const n = numbersOf(v);
	return n ? n.map(shownNumber).join(', ') : JSON.stringify(v);
}

/** How the numbers of a protective value are typed, for one of several: which control each is of is the order they are given in. */
export function typedHelp(v: unknown): string | null {
	const n = numbersOf(v);
	return n && n.length > 1 ? `Type the ${n.length} numbers in this order with commas between, as in ${typedForm(v)}` : null;
}

/** What is still to type, with the numbers counted as the boxes ask for them: a band is two. */
export function typeFirst(protective: readonly { path: string; value: unknown }[], untyped: readonly string[]): string {
	const left = protective.filter((p) => untyped.includes(p.path));
	const n = left.reduce((sum, p) => sum + (numbersOf(p.value)?.length ?? 1), 0);
	return `Type the ${left.length < protective.length ? 'other ' : ''}${n === 1 ? 'protective number' : counted(n, 'protective number')} above first`;
}

/** Whether `text` is the protective value `v`, typed as it is shown: the same numbers, in order. */
export function typedMatches(text: string, v: unknown): boolean {
	const want = numbersOf(v);
	if (!want) return text.trim() === JSON.stringify(v);
	const got = text
		.split(/[\s,;]+/)
		.filter((t) => t !== '')
		.map(Number);
	return got.length === want.length && got.every((x, i) => Number.isFinite(x) && (Math.abs(x - want[i]) <= 1e-9 * Math.max(1, Math.abs(want[i])) || x === Number(shownNumber(want[i]))));
}

/** What a seed would change, waiting for the operator. */
export interface SeedVetting {
	refused: string | null;
	/** Every member the draft would change, in words, the protective numbers among them. */
	changes: string[];
	/** Those the service puts in words of its own, in those words. */
	said: { label: string; lines: string[] }[];
	/** The changes those leave out. */
	unsaid: string[];
	/** What the seed sets that this screen's draft cannot hold exactly. */
	lost: string[];
	/** What the screen states for itself where the seed says nothing: a default, not a loss. */
	added: string[];
	/** What the draft holds now for each protective number, by its path, as it would be typed. */
	now: Record<string, string>;
	/** The members the draft keeps its own of, each with its value. */
	left: string[];
	/** Those no seed may set, each with the draft's value. */
	never: string[];
	/** The members the draft does not state, so the control service's own value stands. */
	unstated: { left: string[]; never: string[] };
	/** What the operator has to do after taking it before the test can run, or should know first. */
	heed: string[];
	/** How long the test lasts. */
	time: string[];
	/** The configuration with the sets and the protective numbers in, before the imports. */
	merged: Config | null;
}

/** How many controls a setup for several shakers has; null where it does not list them. */
function controlCount(config: Config): number | null {
	if (Array.isArray(config.controls)) return config.controls.length;
	const c = config.channels;
	if (Array.isArray(c)) return c.filter((x) => isObject(x) && x.role === 'control').length;
	return isObject(c) && Array.isArray(c.controls) ? c.controls.length : null;
}

/** The channel table a seed needs applied before it can fill the draft, or null where the station's already is it. */
export function tableToSet(answer: SeedAnswer, rows: readonly ChannelRow[] | null): SeedTable | null {
	const t = answer.channel_table;
	if (!t || !rows) return null;
	return canonical(t.rows) === canonical(rows) ? null : t;
}

/** What applying a seed's channel table changes, a line for each channel: every value that differs, old against new. */
export function tableChanges(next: readonly ChannelRow[], now: readonly ChannelRow[]): string[] {
	const said = (r: ChannelRow): Record<string, string> => {
		const [a] = applyRows([r]);
		return { name: a.description || 'none', role: a.role, 'on or off': a.enabled ? 'on' : 'off', input: r.physical ? `${r.physical.device}/${r.physical.channel}` : 'none', sensitivity: a.sensitivity, unit: a.unit, range: a.range, polarity: a.polarity, 'measured-level abort': a.abort };
	};
	const was = new Map(now.map((r) => [r.index, r]));
	const kept = new Set(next.map((r) => r.index));
	const named = (r: ChannelRow) => `Channel ${r.index}${r.description ? ` (${r.description})` : ''}`;
	const lines = next.flatMap((r) => {
		const before = was.get(r.index);
		const to = said(r);
		if (!before) return [`${named(r)}: a new row. Role ${to.role}, ${to['on or off']}, ${to.input === 'none' ? 'no input' : `input ${to.input}`}, sensitivity ${to.sensitivity}, unit ${to.unit}, range ${to.range}, polarity ${to.polarity}, ${to['measured-level abort'] === 'none' ? 'no measured-level abort' : `measured-level abort ${to['measured-level abort']}`}`];
		const from = said(before);
		const parts = Object.keys(to).filter((k) => from[k] !== to[k]).map((k) => k === 'on or off' ? `${from[k]} now, will be ${to[k]}` : `${k} ${from[k]} now, becomes ${to[k]}`);
		const shown = ['index', 'enabled', 'description', 'role', 'physical', 'units', 'sensitivity_mv_per_eu', 'range_max', 'polarity', 'abort'];
		const more = [...new Set([...Object.keys(before), ...Object.keys(r)])].filter((k) => !shown.includes(k) && canonical(before[k as keyof ChannelRow]) !== canonical(r[k as keyof ChannelRow]));
		parts.push(...more.map((k) => `${wordsOf(k)} ${valueWords(before[k as keyof ChannelRow], k)} now, becomes ${valueWords(r[k as keyof ChannelRow], k)}`));
		return parts.length ? [`${named(r)}: ${parts.join('; ')}`] : [];
	});
	return [...lines, ...now.filter((r) => !kept.has(r.index)).map((r) => `${named(r)}: taken out of the table`)];
}

/** The controls a seed's table adds, or turns to a control, that have no abort limits. */
export function controlsWithoutLimits(next: readonly ChannelRow[], now: readonly ChannelRow[]): ChannelRow[] {
	const were = new Set(now.filter((r) => r.enabled && r.role === 'control').map((r) => r.index));
	return next.filter((r) => !were.has(r.index) && withoutLimits(r));
}

/** The channels of a draft's controls, in its order; null where it does not list them. */
export function controlChannels(config: Config): number[] | null {
	if (Array.isArray(config.controls)) return config.controls.every((c) => typeof c === 'number') ? (config.controls as number[]) : null;
	const c = config.channels;
	const list = Array.isArray(c) ? c.filter((x) => isObject(x) && x.role === 'control') : isObject(c) && Array.isArray(c.controls) ? c.controls : null;
	return list ? list.map((x) => Number((x as Config).channel)) : null;
}

/** Why a seed with a control no one input could be matched to fills nothing. */
/** Why no input was matched, a line for each control, and what to do: said once where it is the same for all but the control's name and channel. */
export function stoppedParts(answer: SeedAnswer): { lead: string; each: string[]; how: string[] } {
	const all = answer.stopped ?? [];
	const same = new Set(all.map((s) => s.how.replaceAll(s.control, 'it').replace(/\d+/g, 'n'))).size < 2;
	return {
		lead: `No one input could be matched to ${counted(all.length, 'control')}, so nothing is filled.`,
		each: all.map((s) => `${s.control}: ${s.why}.`),
		how: same && all.length ? [`${all.length > 1 ? `For ${all[0].control}, and the same way for the others: ` : ''}${all.length > 1 ? all[0].how.charAt(0).toLowerCase() + all[0].how.slice(1) : all[0].how}.`] : all.map((s) => `${s.control}: ${s.how}.`)
	};
}

export const stoppedWords = (answer: SeedAnswer): string => `No one input could be matched to ${counted(answer.stopped!.length, 'control')}, so nothing is filled. ${answer.stopped!.map((s) => `${s.control}: ${s.why}. ${s.how}.`).join(' ')}`;

/** Whether a seed may fill this screen's draft, and what the operator must see first. */
export function vetSeed(
	answer: SeedAnswer,
	ctx: { module: SetupModule; protocol: string | null; config: Config | null; /** The draft fitted to the station's table, which the seed goes into, where that is not the draft as it stands. */ base?: Config | null; roundTrip: (c: Config) => Config | null; canImport: boolean; suit?: (c: Config) => Config; needs?: (c: Config) => string[] }
): SeedVetting {
	const refuse = (refused: string): SeedVetting => ({ refused, changes: [], said: [], unsaid: [], lost: [], added: [], left: [], never: [], unstated: { left: [], never: [] }, now: {}, heed: [], time: [], merged: null });
	if (answer.module !== ctx.module) return refuse(`This seed is for ${answer.module}, not this screen.`);
	if (ctx.protocol === null) return refuse('Connect to the control service first: a seeded setup is checked by it before it can be applied.');
	if (answer.stopped?.length) return refuse(stoppedWords(answer));
	if (!ctx.config) return refuse('The draft makes no setup yet, so there is nothing to seed into.');
	if (answer.imports.length && !ctx.canImport) return refuse('This screen cannot store what the seed needs on the control service.');
	const has = controlCount(ctx.base ?? ctx.config);
	if (answer.controls && has !== null && has !== answer.controls.length)
		return refuse(`The specification is for ${counted(answer.controls.length, 'control')} (${answer.controls.join(', ')}), and the draft has ${has}. Set the channel table's controls first.`);
	const base = ctx.base ?? ctx.config;
	const draft = controlChannels(base);
	if (answer.channel_table && draft) {
		if (!answer.channel_table.compared) return refuse('The specification\'s controls were not matched to the station\'s channel table, so nothing says which channel each value is for. Connect to the control service and take the seed again.');
		// the values go in the order `controls` names; the table lists its match in the specification's
		const at = new Map(answer.channel_table.controls.map((c) => [c.control, c.channel]));
		const matched = (answer.controls ?? []).map((c) => at.get(c) ?? null);
		if (JSON.stringify(matched) !== JSON.stringify(draft)) return refuse(`The draft's controls are channels ${draft.join(', ')} in that order, and the seed's are channels ${matched.join(', ')}. Nothing is filled by its place: set the draft's controls to the channel table's and take the seed again.`);
	}
	// a member set whole sets what is under it
	const barred = [...answer.sets, ...answer.protective].flatMap((s) => leaves(s.path, s.value)).concat(answer.imports.map((i) => i.set)).filter((path) => answer.fields?.never.includes(starred(path)));
	if (barred.length) return refuse(`The seed would set what no seed may set: ${barred.map((path) => pathWords(path)).join('; ')}.`);
	const filled = applySets(base, [...answer.sets, ...answer.protective, ...markOf(answer, base)]);
	const merged = ctx.suit?.(filled) ?? filled;
	let ours: Config | null;
	try {
		ours = ctx.roundTrip(merged);
	} catch (err) {
		return refuse(`This screen cannot hold the seed: ${err instanceof Error ? err.message : String(err)}.`);
	}
	if (!ours) return refuse('This screen cannot make a setup from the seed.');
	const differs = differing(ctx.config, ours);
	const imported = answer.imports.map((imp) => ({
		path: imp.set,
		line: `${pathWords(imp.set, ours!)}: ${imp.service === 'analysis' ? `the drive file of "${answer.origin.object}", written on this computer when the seed is taken` : `the record "${String(imp.params.name ?? answer.origin.object)}", stored on the control service when the seed is taken`}`
	}));
	// a change is of a member, of a part of it, or of the whole it is part of where the draft had none
	const of = (path: string) => (changed: { path: string }) => changed.path === path || changed.path.startsWith(`${path}.`) || path.startsWith(`${changed.path}.`);
	const all = [...differs.map((d) => ({ path: d.path, line: changeWords(d, ours!) })), ...imported];
	const said = (answer.shown ?? []).filter((each) => all.some(of(each.path)));
	const assumed = phaseAssumed(answer) === 'all';
	const unsaid = all.filter((each) => ![...said, ...answer.protective].some((s) => of(s.path)(each)));
	const put = [...answer.sets, ...answer.protective].flatMap((s) => leaves(s.path, s.value));
	const held = differing(merged, ours);
	// what the seed's own sentence says of the reference is not said again
	const marks = (answer.origin.marks ?? []).filter((mark) => !answer.origin.reference_from?.includes(mark));
	return {
		refused: null,
		changes: all.map((each) => each.line),
		// how long the test lasts stands above the list (`time`) and is not said in it again
		said: said.filter((each) => !TIME.test(each.path)).map(({ label, lines, path }) => ({ label, lines: assumed && path.endsWith('.phase') ? lines.map((line) => `${line}, assumed`) : lines })),
		unsaid: unsaid.map((each) => each.line),
		// what the draft had and the seed's own kind of test has no use for is among the changes, taken out
		lost: held.filter((d) => d.from !== undefined && put.some((p) => of(p)(d))).map((d) => lostWords(d, merged)),
		added: held.filter((d) => d.from === undefined).map((d) => `${pathWords(d.path, merged)}: ${valueWords(d.to, lastOf(d.path))}`),
		heed: [...(ctx.needs?.(ours) ?? []), ...alarmWords(ours, [...answer.sets, ...answer.protective].flatMap((s) => stated(s.path, s.value)), ctx.module), ...preparedWords(ours, answer.prepared ?? []), ...notHeld(answer), ...(marks.length ? [`It rests on ${marks.join(' and ')}, not on measurements alone.`] : [])],
		time: timeOf(answer, ctx.config),
		...keptOf(answer, ours, markOf(answer, base)),
		now: Object.fromEntries(answer.protective.map((p) => [p.path, typedForm(at(ctx.config, p.path) ?? null)])),
		merged
	};
}

/** A note of a seed as a sentence of its own, a checksum in it apart: it is compared by machine, not read. */
export function noteWords(line: string): { said: string; checksum: string | null } {
	const found = /,? SHA-256 ([0-9a-f]{64})/.exec(line);
	const said = found ? line.replace(found[0], '') : line;
	return { said: said.charAt(0).toUpperCase() + said.slice(1), checksum: found?.[1] ?? null };
}

/** `parts.0.window` as "Blade, window" by the part's own name in `config`, or "Parts 1, window" where it has none. */
/** The member a path ends in, past any place in a list. */
const lastOf = (path: string): string => path.split('.').filter((k) => !/^\d+$/.test(k)).at(-1) ?? '';

export function pathWords(path: string, config?: Config): string {
	const keys = path.split('.');
	const said = keys.reduce((so, key, i) => {
		// a law's settings are the law's, and what a part is made of is the part
		if (key === '*' || key === 'params' || (key === 'body' && so)) return so;
		if (!/^\d+$/.test(key)) return so ? `${so}, ${wordsOf(key)}` : wordsOf(key);
		const name = config && (at(config, keys.slice(0, i + 1).join('.')) as { name?: unknown } | null | undefined)?.name;
		return typeof name === 'string' && name ? name : `${so} ${Number(key) + 1}`;
	}, '');
	return `${said.charAt(0).toUpperCase()}${said.slice(1)}`;
}

/** The paths `value` sets, put at `path`: its own and every one under it. */
const leaves = (path: string, value: unknown): string[] => [path, ...(value && typeof value === 'object' ? Object.entries(value).flatMap(([key, v]) => leaves(`${path}.${key}`, v)) : [])];
/** A path with each place in a list as `*`, as the lists of members name it. */
const starred = (path: string) => path.replace(/(^|\.)\d+(?=\.|$)/g, '$1*');

/** Every member `config` holds, to its end: a list of plain values is one. */
function membersOf(config: unknown, path = ''): [string, unknown][] {
	const under = (key: string) => (path ? `${path}.${key}` : key);
	if (isObject(config) && Object.keys(config).length) return Object.entries(config).flatMap(([key, v]) => membersOf(v, under(key)));
	if (Array.isArray(config) && config.some(isObject)) return config.flatMap((v, i) => membersOf(v, under(String(i))));
	return [[path, config]];
}

/** What a member is: classed itself, or, where it is empty, as all that could be under it. */
function classOf(fields: SeedFields, path: string): keyof SeedFields | null {
	const name = starred(path);
	const kinds = ['filled', 'left', 'never'] as const;
	const own = kinds.find((kind) => fields[kind].includes(name));
	if (own) return own;
	const under = kinds.filter((kind) => fields[kind].some((each) => each.startsWith(`${name}.`)));
	return under.length ? (under.length === 1 ? under[0] : 'left') : null;
}

/** The members of `config` no list names. */
export function unclassed(fields: SeedFields, config: Config): string[] {
	return membersOf(config).filter(([path]) => !classOf(fields, path)).map(([path]) => path);
}

/** What the seed leaves of the setup it makes, and what no seed may set, member by member with its value. */
function keptOf(answer: SeedAnswer, config: Config, mark: SeedSet[]): Pick<SeedVetting, 'left' | 'never' | 'unstated'> {
	const fields = answer.fields ?? { filled: [], left: [], never: [] };
	const put = [...answer.sets, ...answer.protective, ...mark].map((s) => s.path).concat(answer.imports.map((i) => i.set));
	const filled = (path: string) => put.some((p) => path === p || path.startsWith(`${p}.`));
	const out = { left: [] as string[], never: [] as string[] };
	const held = new Set<string>();
	for (const [path, value] of membersOf(config)) {
		held.add(starred(path));
		if (!filled(path)) out[classOf(fields, path) === 'never' ? 'never' : 'left'].push(`${pathWords(path, config)}: ${valueWords(value, lastOf(path))}`);
	}
	// an empty member stands for all that could be under it, and is listed itself
	const absent = (name: string) => ![...held].some((h) => h === name || name.startsWith(`${h}.`)) && !put.some((p) => name === starred(p) || name.startsWith(`${starred(p)}.`));
	return { ...out, unstated: { left: [...fields.filled, ...fields.left].filter(absent).map((path) => pathWords(path)), never: fields.never.filter(absent).map((path) => pathWords(path)) } };
}

/**
 * The answer with the names it writes over any setup left to `markOf`, which knows what the operator
 * typed: the document of a specification not issued, and the title too where no derivation made it.
 */
export function namesLeft(answer: SeedAnswer): SeedAnswer {
	if (answer.origin.issued) return answer;
	const plain = answer.not_filled?.some((n) => n.label === 'How the test is run');
	return { ...answer, sets: answer.sets.filter((s) => s.path !== 'specification.document' && !(plain && s.path === 'title')) };
}

/** The line of a setup's notes the control service reads a waveform's own high-pass from: what TWR's changes is said beside it. */
const HIGH_PASSED = /^The waveform ".*" was high-pass filtered at \S+ Hz by its derivation\.$/;
function highpassed(notes: string, answer: SeedAnswer): string {
	const done = answer.module === 'twr' ? (answer.prepared ?? []).find((each) => each.startsWith('high-pass filtered at ')) : undefined;
	const own = notes.split('\n').filter((line) => !HIGH_PASSED.test(line.trim()));
	if (!done) return own.join('\n');
	return [...own.filter((line, i) => line || i < own.length - 1), `The waveform "${answer.origin.object}" was ${done} by its derivation.`].join('\n');
}

/** What a seed writes of where it came from, in place of an earlier seed's: what the specification is where it is not issued in the notes, and the title and document of the run. */
export function markOf(answer: SeedAnswer, config: Config): SeedSet[] {
	const was = String(config.notes ?? '');
	// that it is as issued is no change to list: it goes into the notes as they are sent (`headed`)
	const { standing } = answer.origin;
	const notes = highpassed(marked(was, standing?.state === 'issued' ? undefined : standing), answer);
	return [...(notes === was ? [] : [{ path: 'notes', value: notes }]), ...titleOf(answer, config), ...documentOf(answer, config)];
}

/** How the name a seed gives a run ends: one so named was written by a seed, and gives way to the next. */
const SEEDED = /, (revision [^\s,]+(, (superseded|changed since))?|not issued)$/;

/** What a run is named by its seed: the specification by the name given at issue and its revision, or the object, said not to be issued. */
function calledBy({ origin: o }: SeedAnswer): string {
	const revision = o.issued?.revision;
	return typeof revision === 'string' ? `${o.issued?.specification ?? o.object}, revision ${revision}` : `${o.object}, not issued`;
}

/** What a title says after that of a specification no longer as issued, as it says of one not issued. */
const STATE_SAID: Partial<Record<SeedStanding['state'], string>> = { superseded: ', superseded', changed: ', changed since' };

/** The title in place of one an earlier seed wrote, where the seed sets none; one the operator typed stands, and one nobody typed follows the target. */
function titleOf(answer: SeedAnswer, config: Config): SeedSet[] {
	const title = `${calledBy(answer)}${STATE_SAID[answer.origin.standing?.state ?? 'issued'] ?? ''}`;
	return typeof config.title !== 'string' || !SEEDED.test(config.title.trim()) || config.title === title || answer.sets.some((s) => s.path === 'title') ? [] : [{ path: 'title', value: title }];
}

/** The document the run is to: the specification by its name and revision, unless the operator named another or the seed does. One not issued is no document, and is named only in place of an earlier seed's. */
function documentOf(answer: SeedAnswer, config: Config): SeedSet[] {
	if (!('specification' in config) || answer.sets.some((s) => s.path.startsWith('specification'))) return [];
	const held = config.specification as { document?: string; clause?: string } | null;
	const named = held?.document?.trim() ?? '';
	// one an earlier seed wrote gives way; a clause is of the document it was typed with
	if (named ? !SEEDED.test(named) : typeof answer.origin.issued?.revision !== 'string') return [];
	const document = calledBy(answer);
	return named === document ? [] : [{ path: 'specification', value: { document, clause: named ? '' : (held?.clause ?? '') } }];
}

/** One member in which two setups differ; `undefined` where one does not state it. */
interface Difference {
	path: string;
	from: unknown;
	to: unknown;
}

/** Where two setups differ, member by member: what `configDifferences` names, as values. */
function differing(from: unknown, to: unknown, path = ''): Difference[] {
	if (canonical(from) === canonical(to)) return [];
	const under = (key: string | number) => (path ? `${path}.${key}` : String(key));
	if (isObject(from) && isObject(to)) return [...new Set([...Object.keys(from), ...Object.keys(to)])].sort().flatMap((k) => (from[k] === undefined || to[k] === undefined ? [{ path: under(k), from: from[k], to: to[k] }] : differing(from[k], to[k], under(k))));
	if (Array.isArray(from) && Array.isArray(to) && from.length === to.length && from.some(isObject)) return from.flatMap((each, i) => differing(each, to[i], under(i)));
	return [{ path, from, to }];
}

/** The members a person writes in their own words: said as they are written. */
const OWN = /(^|\.)(title|name|label|operator|article|document|clause|control_dof|key)$/;

/** A change the seed makes to the draft, in words. */
function changeWords({ path, from, to }: Difference, config: Config): string {
	const label = pathWords(path, config);
	// the sentence itself is at the top of the panel
	if (path === 'notes') return `${label}: where the setup came from is written in them`;
	if (from === undefined || from === null) return `${label}: becomes ${valueWords(to, lastOf(path))}`;
	if (to === undefined || to === null) return `${label}: ${valueWords(from, lastOf(path))} now, taken out`;
	const own = (v: unknown) => (OWN.test(path) && typeof v === 'string' && v ? `"${v}"` : valueWords(v, lastOf(path)));
	const [was, will] = [own(from), own(to)];
	return was === will ? `${label}: ${will}, other than the draft's` : `${label}: ${was} now, becomes ${will}`;
}

/** What the screen keeps of a member the seed sets otherwise, or not at all. */
function lostWords({ path, from, to }: Difference, config: Config): string {
	const label = pathWords(path, config);
	return to === undefined || to === null ? `${label}: ${valueWords(from, lastOf(path))}, which this screen has no place for` : `${label}: ${valueWords(from, lastOf(path))} in the seed, ${valueWords(to, lastOf(path))} on this screen`;
}

/** Each part of `config` whose alarm band is as wide as its abort band or wider, with whether the seed gave both. */
export function alarmAtAbort(config: unknown, put: readonly string[], whole: Config = config as Config, path = ''): { part: string; band: string; given: boolean }[] {
	if (Array.isArray(config)) return config.flatMap((v, i) => alarmAtAbort(v, put, whole, path ? `${path}.${i}` : String(i)));
	if (!isObject(config)) return [];
	const [alarm, abort] = [numbersOf(config.alarm_db), numbersOf(config.abort_db)];
	const under = Object.entries(config).flatMap(([k, v]) => alarmAtAbort(v, put, whole, path ? `${path}.${k}` : k));
	if (!alarm || !abort || alarm.length !== abort.length || !alarm.some((x, i) => Math.abs(x) >= Math.abs(abort[i]))) return under;
	const from = (key: string) => put.some((p) => `${path}.${key}`.startsWith(p) || p.startsWith(`${path}.${key}`));
	if (!from('alarm_db') && !from('abort_db')) return under;
	const band = abort.length === 2 ? `${shownNumber(Math.abs(abort[0]))} dB below, ${shownNumber(Math.abs(abort[1]))} dB above` : `${typedForm(abort)} dB`;
	const said = pathWords(path, whole).replace(/, body$/, '');
	return [{ part: said, band, given: from('alarm_db') && from('abort_db') }, ...under];
}

/** The members a seed gives a value to, those of each part in a list one by one: a list of parts with an alarm states no abort. */
const stated = (path: string, value: unknown): string[] => (Array.isArray(value) && value.some(isObject) ? value.flatMap((v, i) => stated(`${path}.${i}`, v)) : isObject(value) ? Object.entries(value).flatMap(([k, v]) => stated(`${path}.${k}`, v)) : [path]);

/** Said once for all the parts it is true of. */
function alarmWords(config: Config, put: readonly string[], module: SetupModule): string[] {
	const found = alarmAtAbort(config, put);
	if (!found.length) return [];
	const parts = [...new Set(found.map((f) => `${f.part} (${f.band})`))];
	const at = parts.length > 4 ? `${parts.slice(0, 3).join('; ')} and ${parts.length - 3} more` : parts.join('; ');
	const why = found.every((f) => f.given) ? 'The specification states one band, and the test needs two.' : "One of the two is the draft's own; the specification does not state it.";
	return [`The alarm band is no narrower than the abort band: ${at}. The run would abort with no alarm before it. ${why} After taking the seed, type a narrower alarm under ${ALARM_AT[module] ?? 'the tolerances'}.`];
}

const andWords = (all: string[]): string => (all.length < 2 ? all.join('') : `${all.slice(0, -1).join(', ')} and ${all.at(-1)}`);

/** What the test itself still does to a waveform its specification prepared, before it is played. */
function preparedWords(config: Config, prepared: readonly string[]): string[] {
	if (!prepared.length) return [];
	const { prep, conditioning, correction } = config as { prep?: { detrend?: string; highpass_hz?: number | null; taper_frac?: number | null }; conditioning?: { remove_mean?: boolean; highpass_hz?: number | null; fix_ends?: boolean }; correction?: { band_hz?: number[] } };
	const highpass = prep?.highpass_hz ?? conditioning?.highpass_hz;
	const again = [
		prep?.detrend === 'mean' || conditioning?.remove_mean ? 'removes the mean' : '',
		prep?.detrend === 'linear' ? 'removes a straight line' : '',
		highpass ? `high-pass filters it at ${shownNumber(highpass)} Hz` : '',
		prep?.taper_frac ? `tapers its ends (${shownNumber(100 * prep.taper_frac)} %)` : '',
		conditioning?.fix_ends ? 'brings its ends to zero' : ''
	].filter(Boolean);
	const done = andWords([...prepared]);
	const band = correction?.band_hz;
	return [
		...(again.length ? [`The waveform will be prepared twice. Its specification left it ${done}, and this test also ${andWords(again)}. Turn off what is not wanted under ${conditioning ? 'Reference & Conditioning' : 'Reference'} after taking the seed.`] : []),
		...(band ? [`${again.length ? '' : `The waveform comes prepared: ${done}. `}The drive is corrected only from ${shownNumber(band[0])} to ${shownNumber(band[1])} Hz, which cannot be turned off: what the waveform holds outside it is not corrected. The band is under Control.`] : [])
	];
}

/** Where each module's alarm band is typed: its setup tab. */
export const ALARM_AT: Partial<Record<SetupModule, string>> = { random: 'Profile', sine: 'Profile', srs: 'Envelope', twr: 'Limits', mixed: 'Tones & Bands', mimo_random: 'Reference', mimo_sine: 'References', mimo_shock: 'Targets', mimo_mixed: 'Parts', mimo_twr: 'Limits' };

/** The members that say how long the test lasts at its level. */
const TIME = /(^|\.)(full_level_s|full_level_duration_s|full_level_pulses|repeats)$|^test\.end$/;

/** How long the test lasts, as the seed gives it: said whether or not the draft holds it already. */
function timeOf(answer: SeedAnswer, was: Config): string[] {
	const shown = (answer.shown ?? []).filter((each) => TIME.test(each.path));
	const said = shown.map((each) => {
		const set = answer.sets.find((s) => s.path === each.path);
		const same = !!set && canonical(at(was, each.path)) === canonical(set.value);
		return `${each.label}: ${each.lines.join('; ')}${same ? ', as the draft has it' : ''}`;
	});
	return said.length ? said : (answer.not_filled ?? []).filter((n) => /time|duration/i.test(n.label)).map((n) => `${n.label}: ${notFilledWords(n)}`);
}

/** The parts whose phase the specification does not state, so the seed's 0 degrees is assumed: `'all'` where the test is one tone. */
function phaseAssumed(answer: SeedAnswer): 'all' | string[] | null {
	const open = (answer.findings ?? []).find((f) => f.kind === 'phase_open');
	if (!open) return null;
	const parts = (open.details as { facts?: { parts?: unknown } } | undefined)?.facts?.parts;
	return Array.isArray(parts) ? parts.map(String) : 'all';
}

/** What is put at one control, a phase nobody stated said to be assumed where it stands. */
export function putsOf(answer: SeedAnswer, m: SeedMapping): string[] {
	const open = phaseAssumed(answer);
	if (!open) return m.puts;
	return m.puts.map((put) => ((open === 'all' ? put.startsWith('phase ') : open.some((name) => put.startsWith(`${name}: `))) && put.endsWith(' degrees') ? `${put}, assumed` : put));
}

/** The findings read before the seed is taken: what the test does not hold, and what it cannot run or control as the specification is. */
const READ_FIRST = ['limit_not_held', 'levels_at_noise', 'shock_record_too_long'];
const readFirst = (answer: SeedAnswer): string[] => (answer.findings ?? []).flatMap((f) => (READ_FIRST.includes(String(f.kind)) && typeof f.effect === 'string' ? [f.effect] : []));
const notHeld = (answer: SeedAnswer): string[] => readFirst(answer).map(sentence);
const sentence = (said: string): string => `${said.charAt(0).toUpperCase()}${said.slice(1)}${/[.?!]$/.test(said) ? '' : '.'}`;

/** The seed's notes, less what the panel already said in its open part. */
export const notesOf = (answer: SeedAnswer): string[] => answer.notes.filter((n) => !readFirst(answer).some((effect) => n.includes(effect.replace(/\.$/, ''))) && !(answer.origin.marks ?? []).some((m) => n.startsWith('it rests on') && n.includes(m)));

/** What the seed does not fill, less what the lines on the time already said. */
export const notFilledOf = (answer: SeedAnswer, time: readonly string[]): NotFilled[] => (answer.not_filled ?? []).filter((n) => !time.includes(`${n.label}: ${notFilledWords(n)}`));

/** An issued specification this screen cannot take: why, and the screens that can. */
export interface NotHere {
	name: string;
	why: string;
	modules: SetupModule[];
}

/** What the project offers a screen, apart: what can be picked, and what cannot with its reason. */
export interface SeedList {
	issued: SeedOffer[];
	others: SeedOffer[];
	not: NotHere[];
}

/**
 * The offers as they are listed: the issued specifications that can be picked, the ones in force first, the other objects
 * that can, and apart from both what cannot, each with why. An issued specification the service
 * does not offer here at all is among the last too, since a person looks for it; `screens` holds
 * the test screens that take each object, by its name, and `labels` what each was issued as.
 */
export function seedList(offers: readonly SeedOffer[], issued: ReadonlySet<string>, screens: ReadonlyMap<string, SetupModule[]>, title: string, labels: ReadonlyMap<string, string> = new Map()): SeedList {
	const usable = offers.filter((o) => !o.refused);
	const named = new Set(offers.map((o) => o.name));
	const isIssued = (o: SeedOffer) => !!o.issued || issued.has(o.name);
	return {
		issued: [...newestIssued(usable.flatMap((o) => (o.issued ? [{ o, issued: o.issued }] : []))).map(({ o }) => o), ...usable.filter((o) => !o.issued && isIssued(o))],
		others: usable.filter((o) => !isIssued(o)),
		not: [
			...offers.filter((o) => o.refused).map((o) => ({ name: o.name, why: offerLine(o).text, modules: screens.get(o.name) ?? [] })),
			...[...issued].filter((name) => !named.has(name)).map((name) => ({ name, why: labels.has(name) ? `Issued: ${labels.get(name)}. Not a specification a ${title} test runs` : `Issued, and not a specification a ${title} test runs`, modules: screens.get(name) ?? [] }))
		]
	};
}

/**
 * What the list says beside an offered object, and whether it can be chosen. Where the project has
 * issued something, each says whether it is that: a profile without its margin reads alike otherwise.
 */
export function offerLine(o: SeedOffer, anyIssued = false): { usable: boolean; text: string } {
	if (o.refused) {
		// the button beside it names the object already
		const again = [`${o.name}: `, `${o.name} is not to be used. `].find((each) => o.refused!.startsWith(each)) ?? '';
		return { usable: false, text: `${o.holds}. Cannot be used: ${o.refused.slice(again.length)}` };
	}
	const text = `${o.holds}; fills ${o.fills}${o.tones ? `, with the tones of "${o.tones}"` : ''}`;
	return { usable: true, text: o.issued ? `${text}. Issued: ${o.issued.label}` : o.of_run ? `${text}. The copy run ${o.of_run} kept of what it ran to` : anyIssued ? `${text}. Not issued` : text };
}
