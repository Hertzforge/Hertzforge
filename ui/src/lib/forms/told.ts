/** What a param says of itself beyond its type: a table's columns, a level of its own, what each choice rests on. */
import { objectKinds, type ParamValue, type ParamValues } from './params';
import type { ParamDescriptor } from '$lib/protocol/types';

/** One value of a line of a text of several lines. */
export interface Column {
	label: string;
	unit?: string;
	optional?: boolean;
	/** The words a value is one of, picked and not typed. */
	choices?: string[];
}

type Told = ParamDescriptor & { required_when?: string; columns?: Column[]; picks?: string };

/** The fields a refusal names, by the code names in its detail (`param`, or `params` for several), each with the words to stand under it: the sentence at the first, and the rest pointed to it. A field the form does not show is left out. */
export function refusedFields(detail: Record<string, unknown> | undefined, params: ParamDescriptor[], words: string, values: Record<string, unknown> = {}): Record<string, string> {
	const named = [detail?.param, ...(Array.isArray(detail?.params) ? detail.params : [])];
	const shown = params.filter((p) => named.includes(p.name)).sort((a, b) => named.indexOf(a.name) - named.indexOf(b.name));
	const blank = (p: ParamDescriptor) => p.name in values && (values[p.name] === '' || values[p.name] === null || Number.isNaN(values[p.name]));
	return Object.fromEntries(shown.map((p, k) => [p.name, k && blank(p) && blank(shown[0]) ? `This is blank too. The reason it is needed is under ${plainLabel(shown[0])}.` : k ? `This and ${plainLabel(shown[0])} do not go together. The reason is under ${plainLabel(shown[0])}.` : words]));
}

/** A refusal that names no field and says what "was asked for": it is at the field that holds that value, where only one does. */
export function refusedAsked(words: string, params: ParamDescriptor[], values: Record<string, unknown>): Record<string, string> {
	const asked = words.match(/([\d.,]*\d)(?: \S+)? was asked for/)?.[1].replaceAll(',', '');
	const holds = asked ? params.filter((p) => (p.type === 'number' || p.type === 'integer') && parseFloat(String(values[p.name])) === Number(asked)) : [];
	return holds.length === 1 ? { [holds[0].name]: words } : {};
}

/** A field's label without the aside in brackets at its end. */
export const plainLabel = (p: ParamDescriptor): string => p.label.replace(/(, a line each)? \(.*\)$/, '');

/** A service's sentence as one stands alone: a capital, and a full stop. One that opens with a name, which its underscore or number tells from a word, keeps the name as it is. */
export const asSentence = (text: string): string => `${/^\p{L}*[\d_]/u.test(text) ? text.charAt(0) : text.charAt(0).toUpperCase()}${text.slice(1)}${/[.!?]$/.test(text) ? '' : '.'}`;

/** When a field that may be left blank is needed all the same, in the service's words; '' for one that says nothing. */
export const neededWhen = (p: ParamDescriptor): string => (p as Told).required_when ?? '';

/** The columns of a text whose every line is a row of values; none for any other. */
export const columnsOf = (p: ParamDescriptor): Column[] => (p as Told).columns ?? [];

/** The rows of such a text, each as long as the columns. */
export const readRows = (text: string, width: number): string[][] =>
	text.split('\n').filter((line) => line.trim()).map((line) => {
		const cells = line.split(';').map((cell) => cell.trim());
		return Array.from({ length: Math.max(width, cells.length) }, (_, k) => cells[k] ?? '');
	});

/** Rows as the text the service reads: a row with nothing in it is left out, and so are the blanks a row ends in. */
export const writeRows = (rows: string[][]): string =>
	rows.filter((row) => row.some((cell) => cell.trim())).map((row) => row.map((cell) => cell.trim()).join('; ').replace(/(; )+$/, '')).join('\n');

/** The first thing missing from the rows, in words; null where every row has what it needs. */
export function missingIn(columns: Column[], text: string): string | null {
	for (const [k, row] of readRows(text, columns.length).entries()) {
		const at = columns.findIndex((column, c) => !column.optional && !row[c]);
		if (at >= 0) return `Row ${k + 1} has no ${columns[at].label.replace(/, ".*$/, '')}: fill it in.`;
	}
	return null;
}

/** The summary entry and its list that a text is picked from: `series.tests` is `tests` of the object the field `series` names. */
export function picksFrom(p: ParamDescriptor): [param: string, key: string] | null {
	const [param, key] = ((p as Told).picks ?? '').split('.');
	return param && key ? [param, key] : null;
}

const MOTION_LEVEL = /^level_(r?[xyz])$/;

/** The motion a field gives the level of, as `rx`; null for any other field. */
export const motionOf = (p: ParamDescriptor): string | null => (p.type === 'string' ? (MOTION_LEVEL.exec(p.name)?.[1] ?? null) : null);

/** Whether a level is asked of a motion: only one that is specified takes one, by its own state or by the choice for all of them. */
export function levelAsked(motion: string, values: ParamValues): boolean {
	const own = values[`state_${motion}`];
	return own ? own === 'specified' : values.states === '6dof' || !motion.startsWith('r');
}

/** A level said to be typed and not typed yet: what the form refuses, and not the blank that means "from the data". */
export const NO_LEVEL = ' ';

/** How the level of a motion is given. */
export function levelHow(value: ParamValue | undefined): 'data' | 'zero' | 'level' {
	const said = String(value ?? '');
	if (said === NO_LEVEL) return 'level';
	const plain = said.trim().toLowerCase();
	return plain === 'zero' ? 'zero' : ['', 'data', 'from the data'].includes(plain) ? 'data' : 'level';
}

/** What a choice assumes, needs and is for, where its option says. */
export interface Compared {
	value: ParamValue;
	label: string;
	facts: [head: string, words: string][];
}

/** The choices of a field told apart by what each assumes; none where they do not say. */
export function comparedOf(p: ParamDescriptor): Compared[] {
	return (p.options ?? []).flatMap((o) => {
		const { assumes, needs, use_when } = o as typeof o & { assumes?: string; needs?: string; use_when?: string };
		return assumes ? [{ value: o.value, label: o.label, facts: [['Assumes', assumes], ['Needs', needs ?? ''], ['Use it when', use_when ?? '']] as [string, string][] }] : [];
	});
}

/** Whether every one of a few choices says what it holds and what it costs: they are then read side by side, before one is chosen. */
export const readsApart = (p: ParamDescriptor): boolean => p.type === 'enum' && !p.options_from && (p.options?.length ?? 0) > 1 && p.options!.length <= 3 && p.options!.every((o) => (o.help?.length ?? 0) >= 60);

/** What the kinds of object a field takes are called, where there is none of them. */
const KIND_WORDS: Record<string, string> = {
	psd: 'power spectral density', srs: 'shock response spectrum', frf: 'frequency response function', time_history: 'time history', shape_set: 'set of mode shapes', sine_level: 'sine level', sine_level_set: 'sine levels',
	derivation_record: 'derivation', test_series: 'test series'
};
/** Why a list of objects has nothing in it, and what puts something there. */
export function whyNone(p: ParamDescriptor): string {
	if (p.none_said) return p.none_said;
	if (p.issued) return 'No specification of this kind is issued yet. Issue one at Check and issue; it is then listed here.';
	const kinds = [...new Set(objectKinds(p).map((kind) => KIND_WORDS[kind] ?? kind.replaceAll('_', ' ')))];
	if (!kinds.length) return 'There is nothing to choose from with what the form holds now.';
	const few = kinds.length > 4 ? [...kinds.slice(0, 3), 'the like'] : kinds;
	return `The project has nothing this takes: it takes ${few.length > 1 ? `${few.slice(0, -1).join(', ')} or ${few.at(-1)}` : `a ${few[0]}`}. Import or make one first.`;
}

/** The limits of one shaker as columns: its name, then what it may do, each with its unit. */
export const SHAKER_COLUMNS: Column[] = ['Shaker, as "24X+"', 'Drive, as "50 N"', 'Stroke, as "25 mm"', 'Velocity, as "1.5 m/s"', 'Force, as "500 N"', 'Moving mass, as "20 kg"', 'Table read at, as "101X+"'].map((label, i) => ({ label, optional: i > 0 }));
const SHAKER_WORDS = ['drive', 'stroke', 'velocity', 'force', 'moving mass', 'table'];
/** A line a shaker, "24X+: drive 50 N, stroke 25 mm", as rows; null for a text that is not of that form, which is then edited as text. */
export function readShakers(text: string): string[][] | null {
	const rows: string[][] = [];
	for (const line of text.split('\n').map((each) => each.trim()).filter(Boolean)) {
		const [name, ...rest] = line.split(':');
		if (rest.length !== 1) return null;
		const row = [name.trim(), ...SHAKER_WORDS.map(() => '')];
		for (const part of rest[0].split(',').map((each) => each.trim()).filter(Boolean)) {
			const at = SHAKER_WORDS.findIndex((word) => part.startsWith(`${word} `));
			if (at < 0 || row[at + 1]) return null;
			row[at + 1] = part.slice(SHAKER_WORDS[at].length + 1).trim();
		}
		rows.push(row);
	}
	return rows;
}
export function writeShakers(rows: string[][]): string {
	const clean = (cell: string) => cell.replace(/[,:\n]/g, ' ').trim();
	return rows
		.filter((row) => row.some((cell) => cell.trim()))
		.map(([name, ...cells]) => `${clean(name)}: ${cells.flatMap((cell, i) => (clean(cell) ? [`${SHAKER_WORDS[i]} ${clean(cell)}`] : [])).join(', ')}`)
		.join('\n');
}

/** What stopped a form, by the fields to put right; null for none. */
export const putRight = (fields: ParamDescriptor[]): string | null => (fields.length ? `Nothing was run. Put right first: ${fields.map(plainLabel).join('; ')}.` : null);

/** A long account as its first sentence and the rest, '' where it is short enough to stand whole. */
export function opened(summary = ''): [first: string, more: string] {
	const first = /^.{20,}?\.(?=\s+[A-Z])/.exec(summary)?.[0] ?? '';
	return summary.length < 260 || !first ? [summary, ''] : [first, summary.slice(first.length).trim()];
}

/** The class of each tone as columns: where it is, and what it is said to be. */
export const CLASS_COLUMNS: Column[] = [{ label: 'Frequency', unit: 'Hz' }, { label: 'Class', choices: ['sine', 'narrowband', 'not a tone', 'separate sines', 'undecided'] }];
/** "142.3: sine; 310: narrowband" as rows; null for a text that is not of that form, which is then edited as text. */
export function readClasses(text: string): string[][] | null {
	const rows = text.split(/[;\n]/).filter((each) => each.trim()).map((each) => each.split(':').map((cell) => cell.trim()));
	return rows.every((row) => row.length === 2 && ['', ...CLASS_COLUMNS[1].choices!].includes(row[1])) ? rows : null;
}
export const writeClasses = (rows: string[][]): string =>
	rows.filter((row) => row.some((cell) => cell.trim())).map(([at, word]) => `${at.replace(/[:;\n]/g, ' ').trim()}: ${word}`).join('; ');
