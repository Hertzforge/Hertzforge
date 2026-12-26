/**
 * A text of names and values (`structured` in a param's descriptor) as the rows a form asks for it
 * in. `name_value` is sent as it is written, `Name: value` to a line, the last colon parting the
 * two; `json_object` is written a line each too, the first colon parting them, and made the object
 * the service takes as it is sent.
 */
import type { ParamDescriptor } from '$lib/protocol/types';

export interface Pair {
	name: string;
	value: string;
	/** Who chose the value, where the form asks. */
	by: string;
}

type Structure = NonNullable<ParamDescriptor['structured']>;

const isObject = (text: string): boolean => text.trim().startsWith('{');

/** The rows a text holds. */
export function readPairs(value: unknown, structure: Structure): Omit<Pair, 'by'>[] {
	const text = String(value ?? '');
	if (structure === 'json_object' && isObject(text)) {
		try {
			return Object.entries(JSON.parse(text) as Record<string, unknown>).map(([name, held]) => ({ name, value: typeof held === 'string' ? held : JSON.stringify(held) }));
		} catch {
			return [];
		}
	}
	return text
		.split('\n')
		.map((line) => line.trim())
		.filter(Boolean)
		.map((line) => {
			const at = structure === 'name_value' ? line.lastIndexOf(':') : line.indexOf(':');
			return at < 0 ? { name: line, value: '' } : { name: line.slice(0, at).trim(), value: line.slice(at + 1).trim() };
		});
}

/** The text of rows; an empty one is no value. */
export function writePairs(rows: Omit<Pair, 'by'>[], structure: Structure): string {
	const said = rows.map((r) => ({ name: r.name.trim(), value: r.value.trim() })).filter((r) => r.name || r.value);
	// a line is parted at its first colon, so a name that holds one is written as the object itself
	if (structure === 'json_object' && said.some((r) => r.name.includes(':'))) return JSON.stringify(Object.fromEntries(said.map((r) => [r.name, r.value])));
	return said.map((r) => `${r.name}: ${r.value}`).join('\n');
}
