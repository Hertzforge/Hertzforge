/**
 * The form of Add Step, which records work done outside the workspace. The service takes the
 * step's values, and who chose each, as JSON (`structured` in their descriptors); the form asks for
 * them a row each, holds them as lines, `name: value`, and sends them as the service takes them.
 */
import { parseNumber, type ParamValues } from '$lib/forms/params';
import type { ParamDescriptor } from '$lib/protocol/types';
import type { FieldNotes } from './specify.svelte';

export const ADD_STEP = 'project.add_derivation_step';

/** Said over the form: what this kind of step cannot do. */
export const BY_HAND = 'This records work done outside this screen. Nothing is run, so a step recorded this way cannot be done again from the record. Where the operation is listed at its stage, run it there: it records itself.';
/** The same where the form can run the operation it names. */
export const BY_HAND_OR_RUN = 'This records work done outside this screen. Nothing is run unless Run it now is ticked: then the operation named is run with the values given, and Objects made is left blank. Where the operation is listed at its stage, run it there: it records itself.';

const LABELS: Record<string, string> = {
	operation: 'What was done',
	params: 'Values used',
	chosen: 'Who chose them',
	reads: 'Objects read, one a line',
	produced: 'Objects made, one a line'
};

export const HAND_NOTES: FieldNotes = {
	operation: { text: 'In a few words, such as: Octave bands in Analysis.' },
	params: { text: 'Such as Bands per octave, 6. A default is a value nobody looked at.' },
	reads: { text: 'The name of each as the project lists it.' },
	produced: { text: 'The name of each as the project lists it.' }
};

/** Who chose each value stands in its row (`choosers` of the form). */
export const HAND_CHOOSERS = { params: 'chosen' };

/** The params under labels that say what to type. */
export function handParams(params: ParamDescriptor[]): ParamDescriptor[] {
	return params.map((p) => (LABELS[p.name] ? { ...p, label: LABELS[p.name] } : p));
}

const isObject = (text: string): boolean => text.trim().startsWith('{');

/** The lines of a field as names and values; a line with no colon has no name. */
function pairs(value: unknown): { name: string; value: string; line: string }[] {
	return String(value ?? '')
		.split('\n')
		.map((line) => line.trim())
		.filter(Boolean)
		.map((line) => {
			const at = line.indexOf(':');
			return { line, name: at < 0 ? '' : line.slice(0, at).trim(), value: line.slice(at + 1).trim() };
		});
}

function wrong(value: unknown): string | null {
	const met = new Set<string>();
	for (const each of pairs(value)) {
		if (each.line.startsWith(':')) return `The value ${each.value} has no name.`;
		if (!each.name) return `"${each.line}" has no colon. Write each as name: value.`;
		if (met.has(each.name)) return `${each.name} is given twice.`;
		met.add(each.name);
	}
	return null;
}

/** What is wrong with the lines typed, by field. */
export function handProblems(values: ParamValues): Record<string, string> {
	const out: Record<string, string> = {};
	const [used, chosen] = [String(values.params ?? ''), String(values.chosen ?? '')];
	const bad = isObject(used) ? null : wrong(used);
	if (bad) out.params = bad;
	if (isObject(chosen)) return out;
	const said = wrong(chosen);
	const names = isObject(used) ? null : pairs(used).map((each) => each.name);
	const unknown = pairs(chosen).find((each) => names && !names.includes(each.name));
	const other = pairs(chosen).find((each) => !['person', 'default'].includes(each.value.toLowerCase()));
	if (said) out.chosen = said;
	else if (unknown) out.chosen = `${unknown.name} is not among the values used.`;
	else if (other) out.chosen = `Write person or default for ${other.name}.`;
	return out;
}

/** The values as the service takes them, each param of `structured: 'json_object'` as the object. */
export function handSent(values: ParamValues, params: ParamDescriptor[]): ParamValues {
	const out = { ...values };
	const put = (name: string, read: (text: string) => string | number) => {
		const text = String(values[name] ?? '');
		if (text.trim() && !isObject(text)) out[name] = JSON.stringify(Object.fromEntries(pairs(text).map((each) => [each.name, read(each.value)])));
	};
	for (const p of params.filter((each) => each.structured === 'json_object')) {
		put(p.name, (text) => (p.name === HAND_CHOOSERS.params ? text.toLowerCase() : Number.isFinite(parseNumber(text)) ? parseNumber(text) : text));
	}
	return out;
}
