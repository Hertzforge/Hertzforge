/** What a form of the Specify workspace asks and says before it is run, as pure functions. */
import { holdsNothing, objectKinds, optionsFor, shownNow, type ParamValue, type ParamValues } from '$lib/forms/params';
import { columnsOf, levelAsked, missingIn, motionOf, neededWhen, NO_LEVEL, picksFrom } from '$lib/forms/told';
import type { ParamDescriptor, ProjectChildren, ProjectObject, ReadingRow, View } from '$lib/protocol/types';
import { formatNumber } from '$lib/viz/format';

/** The limits that take a coverage and a confidence of a person's own: any other states its own, or has none. */
const OWN_COVERAGE = new Set(['tolerance', 'distribution_free']);

/** Whether a field stands for something with what is picked: a coverage beside "P99/90" is that choice's own. */
export function belongs(p: ParamDescriptor, values: ParamValues, params: ParamDescriptor[] = []): boolean {
	if (!shownNow(p, values, params)) return false;
	if (p.shown_when_given && !String(values[p.shown_when_given] ?? '').trim()) return false;
	const motion = motionOf(p);
	if (motion && `state_${motion}` in values) return levelAsked(motion, values);
	if (typeof values.statistic !== 'string') return true;
	if (p.name === 'coverage' || p.name === 'confidence') return OWN_COVERAGE.has(values.statistic);
	return p.name !== 'k' || values.statistic === 'mean_k';
}

/** Whether a field is of the kind of event it is asked for: a shock's own fields are of no other, unless the form itself says to read it as one. */
export function ofKind(p: ParamDescriptor, kind: string | undefined, values: ParamValues): boolean {
	if (!p.event_kinds || !kind) return true;
	const as = String(values.spectrum || values.signal || '');
	const read = !as ? kind : /shock/.test(as) ? 'shock' : kind === 'shock' ? 'random' : kind;
	return p.event_kinds.includes(read);
}

/** Numbers as a person lists them, "1-4, 6". */
export function numbersSaid(numbers: number[]): string {
	const runs: [number, number][] = [];
	for (const n of numbers.toSorted((a, b) => a - b)) {
		if (runs.length && runs.at(-1)![1] === n - 1) runs.at(-1)![1] = n;
		else runs.push([n, n]);
	}
	return runs.map(([from, to]) => (from === to ? `${from}` : `${from}-${to}`)).join(', ');
}

/** A duration, the one way it is written: in the largest unit that keeps it short, and in seconds as a table or a form has it, "20 min (1,200 s)". */
export function timeSaid(seconds: number): string {
	if (seconds < 120) return `${Number(seconds.toPrecision(4))} s`;
	const [per, unit] = seconds >= 7200 ? [3600, 'h'] : [60, 'min'];
	return `${Number((seconds / per).toPrecision(4))} ${unit} (${Number(seconds.toPrecision(12)).toLocaleString('en-US')} s)`;
}

/** An empty table in words, by its title: one that is titled by its count is not counted twice. */
export const emptySaid = (title = ''): string => (/^0 /.test(title) ? `No ${title.slice(2)}.` : / 0 steps$/.test(title) ? `${title.replace(/, 0 steps$/, '')}: no steps yet.` : `${title || 'The table'}: none.`);

/** Whether the form cannot run without it: it has no default, and its operation takes no blank. */
export const needed = (p: ParamDescriptor): boolean => p.default === undefined && p.type !== 'boolean' && !p.optional;

/** The numbers that may be left blank, by operation, for a service whose descriptors do not say it (`blank_ok`). */
const BLANK: Record<string, string[]> = { 'project.new_tailoring_policy': ['deepest_db', 'widest_octaves', 'most'], 'project.pretest_exposure': ['b', 'q'] };
/** How many breakpoints a profile may have is a person's to say, having seen what each count costs: no form opens on one. */
const COUNT = 'max_breakpoints';
/** The params, those marked that may be left blank: as their descriptors say, or for a service that says it of none (`said`), the ones above and a number with no default that says when it is needed. */
export function withBlanks(op: string, params: ParamDescriptor[], said = params.some((p) => p.blank_ok)): ParamDescriptor[] {
	const guessed = (p: ParamDescriptor) => !!BLANK[op]?.includes(p.name) || (['number', 'integer'].includes(p.type) && (p.default ?? null) === null && !!neededWhen(p));
	return params.map((p) => (p.name === COUNT || (said ? p.blank_ok : guessed(p)) ? { ...p, default: undefined, optional: true } : p));
}
/** Whether a count left blank stops what is kept, and not a preview, which lists what each count costs. */
export const asksCount = (p: ParamDescriptor): boolean => p.name === COUNT && !!neededWhen(p);
export const COUNT_WORDS = 'Say how many to keep it. Preview with this blank lists what each count costs.';

/** The letters of this machine's zone at a time, 'MST'; '' where it is known by its number alone. */
function zoneName(time: Date): string {
	for (const locale of ['en-US', 'en-GB', 'en-AU']) {
		const name = new Intl.DateTimeFormat(locale, { timeZoneName: 'short' }).formatToParts(time).find((part) => part.type === 'timeZoneName')?.value ?? '';
		if (/^[A-Za-z]{1,5}$/.test(name)) return name;
	}
	return '';
}
/** A recorded time as the report prints it: to the minute, on the clock of this machine and with its zone, '2026-12-24 03:24 MST (UTC-7)'. */
export function momentSaid(at: string): string {
	const time = new Date(at);
	if (Number.isNaN(time.getTime())) return at;
	const two = (n: number) => String(n).padStart(2, '0');
	const minutes = -time.getTimezoneOffset();
	const [hours, rest] = [Math.floor(Math.abs(minutes) / 60), Math.abs(minutes) % 60];
	const offset = minutes ? `UTC${minutes < 0 ? '-' : '+'}${hours}${rest ? `:${two(rest)}` : ''}` : 'UTC';
	const name = minutes ? zoneName(time) : '';
	return `${time.getFullYear()}-${two(time.getMonth() + 1)}-${two(time.getDate())} ${two(time.getHours())}:${two(time.getMinutes())} ${name ? `${name} (${offset})` : offset}`;
}

/** The label of an issued revision ("Ascent, revision B, 2026-12-26, in force"), its day said as the moment on the clock on the wall. */
export const localLabel = (issued: { at: string; label: string }): string => (issued.at ? issued.label.replace(/, \d{4}-\d\d-\d\d(?=, (?:in force|superseded by [^,]+)$)/, () => `, ${momentSaid(issued.at)}`) : issued.label);

/** A text with each moment in it, which a service writes in UTC, as the clock on the wall said it. */
export const clockSaid = (text: string): string =>
	typeof text !== 'string' ? text : text.replace(/\b\d{4}-\d\d-\d\d(?:T\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)| \d\d:\d\d(?::\d\d)? UTC)/g, (at) => {
		const time = new Date(at.replace(/^(\S+) (\S+) UTC$/, '$1T$2Z'));
		return Number.isNaN(time.getTime()) ? at : momentSaid(time.toISOString());
	});
/** A table or a reading with each moment in it so. */
export function timesSaid(view: View): View {
	if (view.view === 'reading') return { ...view, rows: view.rows.map((row) => (typeof row?.value === 'string' ? { ...row, value: clockSaid(row.value) } : row)) };
	if (view.view !== 'table') return view;
	return view.rows.some((row) => row.some((cell) => clockSaid(cell) !== cell)) ? { ...view, rows: view.rows.map((row) => row.map(clockSaid)) } : view;
}
/** The revisions a service life has issued, the last one first: it is the one in force. */
export function newestFirst(view: View): View {
	if (view.view !== 'table') return view;
	const at = view.columns.indexOf('At');
	return at < 0 || !view.columns.includes('Revision') ? view : { ...view, rows: view.rows.toSorted((a, b) => Date.parse(b[at]) - Date.parse(a[at]) || 0) };
}

/** A row of one channel's value: "Knee, 101Z+", or with more after it, "Kurtosis, 101Z+, 3 for Gaussian". */
const OF_CHANNEL = /^(.+?), (\d+R?[XYZ][+-])(, .+)?$/;

/** The rows a person reads: what was judged first, and one row for each kind of value with every channel's in it. */
function together(rows: readonly ReadingRow[]): ReadingRow[] {
	const kinds = new Map<string, { channel: string; row: ReadingRow }[]>();
	const kindOf = (row: ReadingRow): [string, string, string] | null => {
		const found = row.label.match(OF_CHANNEL);
		if (!found) return null;
		const label = `${found[1]}${found[3] ?? ''}`;
		return [JSON.stringify([label, row.status, row.unit ?? null]), label, found[2]];
	};
	for (const row of rows) {
		const kind = kindOf(row);
		if (kind) kinds.set(kind[0], [...(kinds.get(kind[0]) ?? []), { channel: kind[2], row }]);
	}
	const said = (value: ReadingRow['value']) => (value === null ? '-' : typeof value === 'number' ? formatNumber(value) : value);
	const out = rows.flatMap((row): ReadingRow[] => {
		const kind = kindOf(row);
		const all = kind ? kinds.get(kind[0])! : [];
		if (!kind || all.length < 2) return [row];
		if (all[0].row !== row) return [];
		const values = new Set(all.map((each) => said(each.row.value)));
		return [{ ...row, label: kind[1], value: values.size === 1 ? `${[...values][0]}, at each of ${all.map((each) => each.channel).join(', ')}` : all.map((each) => `${each.channel} ${said(each.row.value)}`).join('; ') }];
	});
	return [...out.filter((row) => row.status !== 'info'), ...out.filter((row) => row.status === 'info')];
}

/**
 * A result as Specify shows it: a reading by kind, with its measured numbers in four figures; the
 * numbers of a table in one form and its total time in words; and the one record of a stack on flat axes.
 */
export function plainly(view: View): View {
	try {
		return plain(view);
	} catch {
		// one that is not whole is left as it came: its own pane says that it cannot be drawn
		return view;
	}
}

function plain(view: View): View {
	if (view.view === 'reading') return { ...view, rows: together(view.rows.map((row) => (typeof row.value === 'number' && row.unit && !Number.isInteger(row.value) ? { ...row, value: Number(row.value.toPrecision(4)) } : row))) };
	if (view.view === 'waterfall' && view.records.length === 1 && !view.stations && !view.y && !view.zones?.length) {
		const { title, pane, x, z, x_values, z_values, records, regions } = view;
		return { view: 'spectrum', title, ...(pane ? { pane } : {}), x, y: z, series: [{ name: records[0], role: 'measured', x: x_values, y: z_values }], ...(regions ? { regions } : {}) };
	}
	if (view.view !== 'table') return view;
	const total = view.columns.indexOf('Total [s]');
	const cell = (text: string, column: number) => {
		if (text.trim() !== '' && column === total && Number.isFinite(Number(text))) return timeSaid(Number(text));
		const size = Math.abs(Number(text));
		return /^-?\d(\.\d+)?e[+-]\d+$/i.test(text) && size >= 1e-5 && size < 1e7 ? formatNumber(Number(text)) : text;
	};
	return { ...view, columns: view.columns.map((c, i) => (i === total ? 'Total time' : c)), rows: view.rows.map((row) => row.map(cell)) };
}

/** A table of what each count of breakpoints costs that came without the damage it adds: the column says what to state to read it. A damage that came, or that both were stated for, is left as the service says it. */
export function damageAsked(view: View, params: ParamDescriptor[], sent: ParamValues): View {
	if (view.view !== 'table' || !view.columns.some((c) => /^Area added/.test(c)) || !params.some((p) => p.name === 'damage_b')) return view;
	const missing = [['damage_b', 'exponent b'], ['damage_q', 'Q']].filter(([name]) => holdsNothing(sent[name])).map(([, words]) => words);
	const at = view.columns.findIndex((c) => /^Damage added/.test(c));
	if (!missing.length || (at >= 0 && view.rows.some((row) => /\d/.test(row[at] ?? '')))) return view;
	const column = at >= 0 ? at : view.columns.length;
	const put = (cells: string[], words: string) => [...cells.slice(0, column), words, ...cells.slice(column + 1)];
	return { ...view, columns: put(view.columns, `Damage added: state ${missing.join(' and ')}`), rows: view.rows.map((row) => put(row, '–')) };
}

/** What is wrong with a needed text left blank. */
export const blankWords = (p: ParamDescriptor): string => `${p.label.replace(/ \(.*\)$/, '')} is needed: fill it in.`;

/** What is wrong with a value a field holds in parts; null for one that is whole. */
export function partWords(p: ParamDescriptor, value: ParamValue | undefined): string | null {
	if (motionOf(p) && value === NO_LEVEL) return 'Type the level, or choose From the data.';
	return columnsOf(p).length ? missingIn(columnsOf(p), String(value ?? '')) : null;
}

/** Each motion's level right after its state, so that a motion is one place in the form. */
export function motionsTogether(params: ParamDescriptor[]): ParamDescriptor[] {
	const levels = new Map<string, ParamDescriptor>(params.flatMap((p) => { const motion = motionOf(p); return motion ? [[`state_${motion}`, p] as const] : []; }));
	const placed = params.filter((p) => levels.has(p.name)).map((p) => levels.get(p.name));
	return params.filter((p) => !placed.includes(p)).flatMap((p) => [p, ...(levels.has(p.name) ? [levels.get(p.name)!] : [])]);
}

/** A name that is picked from what an object of the form lists (the tests of a series), as a choice of those; as it is where nothing is listed. */
export function pickedFrom(p: ParamDescriptor, values: ParamValues, objects: ProjectObject[]): ParamDescriptor {
	const from = picksFrom(p);
	const held = from && objects.find((o) => o.name === values[from[0]]);
	const names = held ? (held as ProjectObject & Record<string, unknown>)[from[1]] : null;
	if (!Array.isArray(names) || !names.length) return p;
	const blank = p.options?.find((o) => o.value === '') ?? { value: '', label: '(none)' };
	return { ...p, type: 'enum', options_from: undefined, options: [...(p.default === '' ? [blank] : []), ...names.map((name) => ({ value: String(name), label: String(name) }))] };
}

/** The fields a text names that it can leave with nothing, from the list its own label gives. */
export function clearable(p: ParamDescriptor): string[] {
	const listed = p.name === 'clear' ? /\(.*?:\s*(.+)\)$/.exec(p.label)?.[1] : null;
	return listed ? listed.split(', ') : [];
}

/** The records of an object by number, each with the channel it is of; none for an object that lists none. */
export function recordsOf(held: ProjectChildren): { number: number; dof: string; label: string }[] {
	if (held.kind === 'channels') return held.channels.map((each, i) => ({ number: i + 1, dof: each.dof, label: `${i + 1}: ${each.dof}` }));
	if (held.kind !== 'grid') return [];
	return held.rows
		.flatMap((row, r) => (held.cells[r] ?? []).map((index, c) => ({ number: index + 1, dof: row.dof, label: `${index + 1}: ${row.label}${held.columns.length > 1 ? ` and ${held.columns[c]}` : ''}` })))
		.filter((each) => each.number > 0)
		.sort((a, b) => a.number - b.number);
}

/** The heads an object picker is read under, and the objects of each. */
export interface Heads {
	/** What the steps of the derivation on show made, the last first. */
	made: string[];
	/** The sources of the event, what was made of them, and what was issued from it. */
	event: string[];
	/** What a step of any derivation made. */
	elsewhere?: string[];
}

/** The head each object of a picker is under, by its name and in the order they are listed; null where one head would hold them all. */
export function headed(p: ParamDescriptor, heads: Heads): Record<string, string> | null {
	if (p.type !== 'enum' || !objectKinds(p).length) return null;
	const listed = optionsFor(p).map((o) => String(o.value)).filter(Boolean);
	const made = heads.made.filter((name) => listed.includes(name));
	const event = heads.event.filter((name) => listed.includes(name) && !made.includes(name));
	const other = listed.filter((name) => !made.includes(name) && !event.includes(name));
	const under = (names: string[], head: string) => names.map((name): [string, string] => [name, head]);
	const out = Object.fromEntries([...under(made, 'Made in this derivation'), ...under(event, 'Of this event'), ...under(other.filter((name) => !heads.elsewhere?.includes(name)), heads.elsewhere?.length ? 'Brought into the project' : 'Elsewhere in the project'), ...under(other.filter((name) => heads.elsewhere?.includes(name)), 'Made in another derivation')]);
	return new Set(Object.values(out)).size > 1 ? out : null;
}

/** A value as a sentence says it: a choice by its label, a switch as on or off, blank for nothing. */
export function shownValue(p: ParamDescriptor, value: ParamValue | undefined): string {
	if (typeof value === 'boolean') return value ? 'on' : 'off';
	if (value === undefined || value === '' || Number.isNaN(value)) return 'blank';
	if (p.type === 'enum') return optionsFor(p).find((o) => o.value === value)?.label ?? String(value);
	return typeof value === 'number' ? `${Number(value.toPrecision(6))}${p.unit ? ` ${p.unit}` : ''}` : value.replaceAll('\n', ', ');
}

/** Where a node is on the article, as the service answers it: `xyz` and `distance` in meters. */
export interface Place {
	node: string;
	xyz: number[];
	on: string;
	named: string;
	distance: number | null;
}
/** A place in words, in the length unit on display. */
export function placeSaid(place: Place, unit: { unit: string; to_si: number } | null): string {
	const { unit: name, to_si: scale } = unit ?? { unit: 'm', to_si: 1 };
	const length = (meters: number) => String(Number((meters / scale).toPrecision(4)));
	return `Node ${place.node}${place.on ? `, on ${place.on}` : ''}, at ${place.xyz.map(length).join(', ')} ${name}${place.named && place.distance !== null ? `, ${length(place.distance)} ${name} from ${place.named}` : ''}`;
}
