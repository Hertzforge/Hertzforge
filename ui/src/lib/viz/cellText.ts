/**
 * The lists the service's words hold, as JSON or as Python prints them, read into items, so a pane
 * can draw a list as a list. Display only: the text itself is what Copy gives.
 */
import { formatNumber } from './format';

export type CellPart =
	| { kind: 'words'; text: string }
	/** A run of digits and letters with no place to break, such as a SHA-256. */
	| { kind: 'digest'; text: string }
	| { kind: 'list'; items: string[] }
	/** A list of records, a row each and blank where one has no such member. */
	| { kind: 'rows'; columns: string[]; rows: string[][] };

/** The members of a record the shell has words for. */
const COLUMNS: Record<string, string> = { freq_hz: 'Frequency [Hz]', psd_g2_hz: 'Density [g²/Hz]', slope_db_oct: 'Slope [dB/octave]' };
/** Records of more kinds of member than this are listed, not drawn as rows. */
const WIDEST = 6;

const DIGEST = /\b[0-9a-f]{40,}\b/;

function itemText(value: unknown): string {
	if (typeof value === 'number') return formatNumber(value, 4);
	if (typeof value === 'string') return value;
	if (value === null) return 'none';
	if (typeof value === 'boolean') return value ? 'yes' : 'no';
	if (Array.isArray(value)) return value.map(itemText).join(', ');
	return Object.entries(value as object)
		.map(([key, each]) => `${key.replaceAll('_', ' ')} ${itemText(each)}`)
		.join(', ');
}

/** Where the list that opens at `from` closes, brackets inside quotes left out; -1 for none. */
function closing(text: string, from: number): number {
	let depth = 0;
	let quote = '';
	for (let i = from; i < text.length; i++) {
		const c = text[i];
		if (quote) {
			if (c === '\\') i++;
			else if (c === quote) quote = '';
		} else if (c === '"' || c === "'") quote = c;
		else if (c === '[') depth++;
		else if (c === ']' && !--depth) return i;
	}
	return -1;
}

function parsed(text: string): unknown[] | null {
	const python = text.replace(/'([^'"\\]*)'/g, '"$1"').replace(/\bNone\b/g, 'null').replace(/\bTrue\b/g, 'true').replace(/\bFalse\b/g, 'false');
	for (const each of [text, python]) {
		try {
			const value: unknown = JSON.parse(each);
			return Array.isArray(value) ? value : null;
		} catch {
			// the other way of writing it, or no list
		}
	}
	return null;
}

function listPart(items: unknown[]): CellPart {
	const isRecord = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
	const records = items.every(isRecord) ? items : [];
	const keys = [...new Set(records.flatMap((each) => Object.keys(each)))];
	if (keys.length && (keys.length <= WIDEST || records.every((each) => Object.keys(each).length === keys.length))) {
		return { kind: 'rows', columns: keys.map((key) => COLUMNS[key] ?? key.replaceAll('_', ' ')), rows: records.map((each) => keys.map((key) => (key in each ? itemText(each[key]) : ''))) };
	}
	return { kind: 'list', items: items.map(itemText) };
}

/** The words of a cell in the parts they are drawn in. One value in brackets is words: a reference, or a unit. */
export function cellParts(text: string): CellPart[] {
	const out: CellPart[] = [];
	const words = (from: number, to: number) => {
		let rest = text.slice(from, to);
		for (let hit = DIGEST.exec(rest); hit; hit = DIGEST.exec(rest)) {
			if (hit.index) out.push({ kind: 'words', text: rest.slice(0, hit.index) });
			out.push({ kind: 'digest', text: hit[0] });
			rest = rest.slice(hit.index + hit[0].length);
		}
		if (rest) out.push({ kind: 'words', text: rest });
	};
	let done = 0;
	for (let at = text.indexOf('['); at >= 0; at = text.indexOf('[', at + 1)) {
		const end = closing(text, at);
		const items = end < 0 ? null : parsed(text.slice(at, end + 1));
		if (!items || (items.length < 2 && !(items[0] && typeof items[0] === 'object'))) continue;
		words(done, at);
		out.push(listPart(items));
		done = end + 1;
		at = end;
	}
	words(done, text.length);
	return out;
}

/** Where the two lists of a cell that says what something was and is differ, item by item; null for any other cell. */
export function differing(parts: CellPart[]): { of: number; items: [string, string][] } | null {
	const lists = parts.flatMap((part) => (part.kind === 'list' ? [part.items] : []));
	if (lists.length !== 2 || lists[0].length !== lists[1].length) return null;
	const [was, now] = lists;
	return { of: was.length, items: was.flatMap((item, i): [string, string][] => (item === now[i] ? [] : [[item, now[i]]])) };
}
