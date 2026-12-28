/**
 * Defaults, options and validation for descriptor-built panels. Pure functions, so the form
 * component stays thin and the rules are testable on their own.
 */

import { issuedWords, namedIssued, newestIssued } from '$lib/project/issued';
import { nameSaid } from '$lib/project/runNames';
import type { ActionRow, FieldWords, ParamDescriptor, ParamOption, ProjectObject } from '$lib/protocol/types';

export type ParamValue = number | string | boolean;
export type ParamValues = Record<string, ParamValue>;

/** The options an enum shows: its own list, filled from the project's objects for `options_from`. */
export function optionsFor(p: ParamDescriptor): ParamOption[] {
	return p.type === 'enum' ? (p.options ?? []) : [];
}

/** The kinds an `objects:` param takes, or none for any other param. */
export function objectKinds(p: ParamDescriptor): string[] {
	return p.options_from?.startsWith('objects:') ? p.options_from.slice('objects:'.length).split('|') : [];
}

/** The core verb a `verb:` param's objects take, or '' for any other param. */
export function objectVerb(p: ParamDescriptor): string {
	return p.options_from?.startsWith('verb:') ? p.options_from.slice('verb:'.length) : '';
}

/** What an object param left blank is said to be: what its label says of blank, or none. */
const blankSaid = (label: string): string => {
	const said = / \(blank: (.+)\)$/.exec(label)?.[1];
	return said ? `(${said})` : '(none)';
};

/**
 * The params with each `objects:` param's options filled from the project's objects of its kinds,
 * and each `verb:` param's from the objects its verb applies to, in the project's order, so the
 * form and its checks treat it as any other enum. A refresh of an article model is not offered:
 * the model that was measured is the one to choose, and the service refuses the other.
 */
export function withObjects(params: ParamDescriptor[], objects: ProjectObject[]): ParamDescriptor[] {
	return params.map((p) => {
		const kinds = objectKinds(p);
		const verb = objectVerb(p);
		if (!kinds.length && !verb) return p;
		const fits = objects.filter((o) => (verb ? (o.verbs ?? []).includes(verb) : kinds.includes(o.kind)) && !o.refresh_of);
		// where a revision is asked for, the ones in force come first
		const taken = p.issued ? [...newestIssued(fits.flatMap((o) => (o.issued?.length ? [{ o, issued: newestIssued(o.issued.map((issued) => ({ issued })))[0].issued }] : []))).map(({ o }) => o), ...fits.filter((o) => !o.issued?.length)] : fits;
		const none = p.default === '' ? [{ value: '', label: blankSaid(p.label) }] : [];
		const options = [...none, ...taken.map((o) => ({ value: o.name, label: o.issued?.length ? (o.issued.length > 1 ? `${nameSaid(o.name)}, issued as ${issuedWords(o)}` : namedIssued(nameSaid(o.name), o.issued[0])) : nameSaid(o.name) }))];
		const elsewhere = taken.length ? undefined : p.issued_elsewhere?.find((each) => objects.some((o) => (o.verbs ?? []).includes(each.options_from.replace(/^verb:/, ''))));
		return { ...p, options, ...(elsewhere ? { none_said: elsewhere.says } : {}) };
	});
}

/**
 * Whether a project tool has something to run on: every param filled from the project's objects
 * (after `withObjects`) lists at least one, an optional one (default '') aside. A tool that does
 * not is not shown.
 */
export function hasObjectsFor(params: ParamDescriptor[]): boolean {
	return params.every((p) => !(objectKinds(p).length || objectVerb(p)) || p.default === '' || (p.options ?? []).length > 0);
}

function clamp(v: number, p: ParamDescriptor): number {
	let out = v;
	if (p.min !== undefined && out < p.min) out = p.min;
	if (p.max !== undefined && out > p.max) out = p.max;
	return out;
}

/** The starting value for one parameter: its valid default, else the first sensible value. */
export function defaultFor(p: ParamDescriptor): ParamValue {
	const d = p.default;
	switch (p.type) {
		case 'number': {
			if (typeof d === 'number' && Number.isFinite(d)) return clamp(d, p);
			if (p.optional) return NaN;
			return clamp(p.min ?? 0, p);
		}
		case 'integer': {
			if (typeof d === 'number' && Number.isInteger(d)) return clamp(d, p);
			if (p.optional) return NaN;
			return Math.round(clamp(p.min ?? 0, p));
		}
		case 'boolean':
			return typeof d === 'boolean' ? d : false;
		case 'string':
			return typeof d === 'string' ? d : '';
		case 'enum': {
			const opts = optionsFor(p);
			if (opts.some((o) => o.value === d)) return d as string | number;
			// what has no default is a person's to choose: only a list of the project's objects opens on one
			if (d === undefined && !p.options_from) return '';
			return opts[0]?.value ?? '';
		}
	}
}

/**
 * Every param's starting value. A project-object param filled from the same objects as an earlier
 * one starts on an object the earlier ones have not taken, when there is one: two shape sets to
 * match or compare start as two sets, not one set twice. An optional param that starts on (none)
 * takes no object: a second optional one starts on (none) too, not on the first object.
 */
export function defaultValues(params: ParamDescriptor[]): ParamValues {
	const taken = new Map<string, Set<ParamValue>>();
	return Object.fromEntries(
		params.map((p) => {
			let value = defaultFor(p);
			const source = objectKinds(p).length || objectVerb(p) ? p.options_from : undefined;
			if (source && value !== '') {
				const used = taken.get(source) ?? new Set();
				if (used.has(value)) value = optionsFor(p).find((o) => !used.has(o.value))?.value ?? value;
				used.add(value);
				taken.set(source, used);
			}
			return [p.name, value];
		})
	);
}

/** A share of one with no unit of its own: a coverage, a coherence, a confidence. */
export const isShare = (p: ParamDescriptor): boolean => p.type === 'number' && !p.unit && !p.quantity && p.min !== undefined && p.min >= 0 && p.max !== undefined && p.max <= 1 && p.max >= 0.9;

/** The share a text says: "95 %" is 0.95, and so is a bare 95, which is past any share; null for a text read as it stands. */
export function shareOf(p: ParamDescriptor, text: string | undefined): number | null {
	if (!isShare(p) || text === undefined) return null;
	const typed = withUnit(text);
	const percent = typed ? (/^(%|percent|per cent)$/i.test(typed.unit) ? typed.number : null) : parseNumber(text) > 1 ? parseNumber(text) : null;
	return percent === null || percent > 100 ? null : Number((percent / 100).toPrecision(12));
}

/** What each unit measures: enough to say at once that one does not belong. A unit not here is the service's to judge. */
const MEASURES: Record<string, string> = Object.fromEntries(
	Object.entries({
		frequency: 'Hz kHz mHz MHz rpm cpm rad/s',
		time: 's sec ms us µs min h hr hour hours day days minutes seconds',
		length: 'm mm cm um µm km in ft inch inches mil mils',
		mass: 'kg mg lb lbm slug slinch tonne grams',
		force: 'N kN lbf mN',
		pressure: 'Pa kPa MPa psi bar',
		level: 'dB',
		angle: 'deg rad degrees °',
		temperature: '°C °F degC degF K',
		acceleration: 'g gn G m/s^2 m/s2 m/s² mm/s^2 mm/s² in/s^2 in/s2 in/s² ft/s^2 ft/s² mg_n',
		velocity: 'm/s mm/s cm/s in/s ft/s ips',
		voltage: 'V mV µV uV kV Vrms Vpk volt volts',
		density: 'g^2/Hz g²/Hz g2/Hz (m/s^2)^2/Hz (m/s²)²/Hz m^2/s^4/Hz',
		share: '% percent'
	}).flatMap(([measure, units]) => units.split(' ').map((unit) => [unit, measure]))
);

/** What a comma typed between the digits of a number is told: it parts thousands in half the world and decimals in the other half, so neither is guessed. Null for any other text. */
export function commaSaid(p: ParamDescriptor, value: unknown): string | null {
	if ((p.type !== 'number' && p.type !== 'integer') || typeof value !== 'string') return null;
	const found = /^([-+]?\d+)((?:,\d+)+)(\.\d*)?\s*([^\d,]*)$/.exec(value.trim());
	if (!found) return null;
	const [, first, rest, decimals = '', typed] = found;
	const unit = typed ? ` ${typed}` : '';
	const whole = `${first}${rest.replaceAll(',', '')}${decimals}${unit}`;
	const groups = rest.split(',').length - 1;
	if (groups > 1) return `Commas stand between the digits: write ${whole} without separators.`;
	const decimal = decimals || p.type === 'integer' && !/^,\d{3}$/.test(rest) ? '' : `, or ${Number(`${first}.${rest.slice(1)}`)}${unit} if a decimal comma was meant`;
	return `A comma stands between the digits: write ${whole} without a separator${decimal}.`;
}

/** Why the text typed in a field cannot be read as its quantity, said while it is typed; null where nothing is known to be wrong. */
export function notItsUnit(p: ParamDescriptor, value: unknown): string | null {
	if (p.type !== 'number' || typeof value !== 'string') return null;
	const comma = commaSaid(p, value);
	if (comma) return comma;
	const typed = withUnit(value);
	const own = p.unit ? MEASURES[p.unit] : undefined;
	const measures = typed && MEASURES[typed.unit];
	if (!typed || !own || !measures || measures === own) return null;
	return `${typed.unit} is a unit of ${measures}. Enter this in ${p.unit}, or in another unit of ${own}.`;
}

/** Words a user can act on, or null when the value is valid. `units`: the form takes a unit after the number of a physical quantity, whose range the service then checks. */
/** Whether a field holds nothing: a number not typed yet, or cleared. */
export const holdsNothing = (value: unknown): boolean => value === undefined || value === null || Number.isNaN(value);

export function validate(p: ParamDescriptor, value: unknown, units = false): string | null {
	if (p.optional && holdsNothing(value)) return null;
	const unit = p.unit ? ` ${p.unit}` : '';
	switch (p.type) {
		case 'number':
		case 'integer': {
			const typed = units && p.type === 'number' && !!p.reads;
			if (typed && notItsUnit(p, value)) return notItsUnit(p, value);
			if (typed && withUnit(value)) return null;
			if (typeof value !== 'number' || !Number.isFinite(value)) return typed ? 'Enter a number, with its unit or without.' : 'Enter a number.';
			if (p.type === 'integer' && !Number.isInteger(value)) return 'Enter a whole number.';
			if (p.min !== undefined && p.max !== undefined && (value < p.min || value > p.max)) {
				return `Between ${p.min} and ${p.max}${unit}.`;
			}
			if (p.min !== undefined && value < p.min) return `At least ${p.min}${unit}.`;
			if (p.max !== undefined && value > p.max) return `At most ${p.max}${unit}.`;
			return null;
		}
		case 'boolean':
			return typeof value === 'boolean' ? null : 'Choose on or off.';
		case 'string':
			return typeof value === 'string' ? null : 'Enter text.';
		case 'enum': {
			const opts = optionsFor(p);
			if (opts.length === 0) {
				const kinds = objectKinds(p);
				if (kinds.length) return `The project has no ${kinds.map((k) => k.replace(/_/g, ' ')).join(' or ')}.`;
				return objectVerb(p) ? 'Nothing in the project takes this.' : 'No options.';
			}
			return opts.some((o) => o.value === value) ? null : 'Choose one of the options.';
		}
	}
}

/** Whether the choice made in the form leaves a field in it: one no choice governs, or one the choice made is listed with. With the form's `params`, a choice that is itself left out leaves out what waits on it. */
export function shownNow(p: ParamDescriptor, values: ParamValues, params: ParamDescriptor[] = []): boolean {
	if (!p.shown_with) return true;
	const by = params.find((each) => each.name === p.shown_with![0]);
	return p.shown_with.slice(1).includes(values[p.shown_with[0]]) && (!by || shownNow(by, values, params));
}

/** The values as they are sent: a field out of sight that holds nothing usable goes as its default, since no one can see it to mend it. */
export function sendable(params: ParamDescriptor[], values: ParamValues, units = false): ParamValues {
	const mended = params.filter((p) => p.name in values && !shownNow(p, values, params) && validate(p, values[p.name], units));
	return mended.length ? { ...values, ...Object.fromEntries(mended.map((p) => [p.name, defaultValues([p])[p.name]])) } : values;
}

export function validateAll(params: ParamDescriptor[], values: ParamValues, units = false): Record<string, string> {
	const errors: Record<string, string> = {};
	for (const p of params) {
		if (!shownNow(p, values, params)) continue;
		const e = validate(p, values[p.name], units);
		if (e) errors[p.name] = e;
	}
	return errors;
}

/** Parse what was typed into a number field. Empty or junk gives NaN, which fails validation. */
export function parseNumber(text: string): number {
	const t = text.trim().replace(/−/g, '-');
	if (t === '' || !/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(t)) return NaN;
	return Number(t);
}

const WRITTEN = /^([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)\s*([^\d\s.].*)$/i;

/** A number and the unit written after it, as the service splits them; null for anything else. */
export function withUnit(value: unknown): { number: number; unit: string } | null {
	if (typeof value !== 'string' || Number.isFinite(parseNumber(value))) return null;
	const found = WRITTEN.exec(value.trim().replace(/^−/, '-'));
	return found && { number: Number(found[1]), unit: found[2] };
}

/** What was typed into a field that takes a unit: a bare number as a number, one with its unit as the text to send, else NaN. */
export function parseQuantity(text: string): number | string {
	return withUnit(text) ? text.trim().replace(/^−/, '-') : parseNumber(text);
}

/**
 * What was typed into a number field that takes no other unit than its own: the number, whether that
 * unit was typed after it or not; NaN for another unit, or for no number.
 */
export function readNumber(p: ParamDescriptor, text: string): number {
	const share = shareOf(p, text);
	if (share !== null) return share;
	const typed = withUnit(text);
	if (!typed) return parseNumber(text);
	// the case of a letter tells a prefix from another (mHz, MHz), but there is one decibel
	const same = typed.unit === p.unit || (p.unit === 'dB' && typed.unit.toLowerCase() === 'db');
	return same ? typed.number : NaN;
}

/** What is wrong with a number typed with a unit its field does not take, naming the one it does; null where that is not what is wrong. */
export function otherUnit(p: ParamDescriptor, text: string | undefined): string | null {
	const comma = commaSaid(p, text);
	if (comma) return comma;
	const typed = withUnit(text);
	if (!typed || !Number.isNaN(readNumber(p, text!))) return null;
	return p.unit ? `Enter a number in ${p.unit}, not in ${typed.unit}.` : `Enter a number with no unit, not in ${typed.unit}.`;
}

/** The words of `readIn` under a field, for what it holds: a unit typed is named in their place. */
export function readNote(p: ParamDescriptor, said: string, value: unknown): string {
	const typed = p.type === 'number' ? withUnit(value) : null;
	// what is wrong with the unit is said as the error
	if (notItsUnit(p, value)) return '';
	// a unit not known here is the service's to judge, so it is not said to be read
	if (typed) return MEASURES[typed.unit] ? `Read in ${typed.unit}, as typed.` : `Whether ${typed.unit} fits here is checked when this is run.`;
	return typeof value === 'string' && UNIT_AFTER.test(value) && said.startsWith('No unit typed') ? '' : said;
}

/** Whether a text is given a line at a time, as its label says, or holds lines already. */
export function takesLines(p: ParamDescriptor, value: unknown): boolean {
	return p.type === 'string' && (!!p.multiline || /\b(?:per|a) line\b/i.test(p.label) || String(value ?? '').includes('\n'));
}

/**
 * The unit a bare number is read in, in words, for each param that is a physical quantity (`reads`),
 * by its name. `length` is the display unit of a length, for a text of lengths, which names none.
 */
export function readIn(params: ParamDescriptor[], length: string | undefined): Record<string, string> {
	const words = (p: ParamDescriptor): string => {
		if (p.type === 'number' && p.unit) return `No unit typed: read as ${p.unit}.`;
		if (p.length && p.type === 'number') return 'Read in the numbers of the geometry, whose units are not defined. Type no unit.';
		if (p.length && length) return `No unit typed: read as ${length}, or as the geometry's own numbers where its units are not defined.`;
		// a text of amounts: the unit on show, and how else one is typed
		if (p.quantity && p.unit) return `A bare number is read as ${p.unit}${p.reads!.includes('; ') ? p.reads!.slice(p.reads!.indexOf('; ')) : ''}.`;
		return `${p.reads!.charAt(0).toUpperCase()}${p.reads!.slice(1)}.`;
	};
	return Object.fromEntries(params.filter((p) => p.reads).map((p) => [p.name, words(p)]));
}

/** A short "0.5 to 6 dB" hint for a numeric field, or null. */
export function rangeHint(p: ParamDescriptor): string | null {
	if (p.type !== 'number' && p.type !== 'integer') return null;
	const unit = p.unit ? ` ${p.unit}` : '';
	if (p.min !== undefined && p.max !== undefined) return `${p.min} to ${p.max}${unit}`;
	if (p.min !== undefined) return `${p.min}${unit} or more`;
	if (p.max !== undefined) return `up to ${p.max}${unit}`;
	return null;
}

/**
 * The values with each `setting` param taken from the source object's settings, where the object
 * has that setting and it is a valid value; every other value is left as it was.
 */
export function withSettings(params: ParamDescriptor[], values: ParamValues, source: ProjectObject | undefined): ParamValues {
	const out = { ...values };
	for (const p of params) {
		if (!p.setting) continue;
		const [group, field] = p.setting.split('.');
		const held = source?.settings?.[group]?.[field];
		if (held !== undefined && validate(p, held) === null) out[p.name] = held;
	}
	return out;
}

/**
 * The params as the display system shows them: a `length` param in `unit`, for its unit and for
 * the one in brackets in its label; with none, an undefined geometry's numbers, no unit at all.
 */
export function withDisplayLengths(params: ParamDescriptor[], unit: string | null): ParamDescriptor[] {
	return params.map((p) =>
		p.length ? { ...p, unit: p.unit && unit ? unit : undefined, label: p.label.replace(/ \[[^\]]+\]/, unit ? ` [${unit}]` : '') } : p
	);
}

/**
 * The params as a row's `fields` name them for the values the form holds: a field under another
 * label, and with a unit of its own a number in that unit, which is not a length.
 */
export function withFieldWords(params: ParamDescriptor[], fields: ActionRow['fields'], values: ParamValues): ParamDescriptor[] {
	const words: Record<string, FieldWords> = {};
	for (const [param, byValue] of Object.entries(fields ?? {})) Object.assign(words, byValue[String(values[param])]);
	return params.map((p) => {
		const said = words[p.name];
		if (!said) return p;
		return said.unit === undefined ? { ...p, label: said.label } : { ...p, label: said.label, unit: said.unit, step: said.step, length: undefined };
	});
}

/** A unit system's unit for a quantity, and what takes it to SI. */
export interface DisplayUnit {
	unit: string;
	to_si: number;
}

/**
 * The params as the display system shows them: a `quantity` param in the system's unit for it,
 * its default the same amount in that unit.
 */
export function withDisplayQuantities(params: ParamDescriptor[], units: Record<string, DisplayUnit>): ParamDescriptor[] {
	return params.map((p) => {
		const shown = p.quantity ? units[p.quantity] : undefined;
		if (!shown) return p;
		// a default is a round number in its new unit too
		const held = typeof p.default === 'number' ? Number((p.default / shown.to_si).toPrecision(4)) : p.default;
		return { ...p, unit: shown.unit, default: held };
	});
}

/** The values to send: each `quantity` param's number with the unit the form shows it in (`params` as shown), so it is what the person sees. */
export function withUnitsSent(params: ParamDescriptor[], values: ParamValues): ParamValues {
	const out = { ...values };
	for (const p of params) {
		const held = out[p.name];
		if (p.quantity && p.unit && typeof held === 'number' && Number.isFinite(held)) out[p.name] = `${held} ${p.unit}`;
	}
	return out;
}

/** What a form holds after the display system changed: each `quantity` param the same amount in the new unit (`ratios`: old unit in the new). */
export function rescaledQuantities(params: ParamDescriptor[], values: ParamValues, ratios: Record<string, number>): ParamValues {
	const out = { ...values };
	for (const p of params) {
		const ratio = p.quantity ? ratios[p.quantity] : undefined;
		const held = out[p.name];
		if (ratio === undefined) continue;
		if (typeof held === 'number' && Number.isFinite(held)) out[p.name] = roundedLength(held * ratio);
		else if (typeof held === 'string' && p.type === 'string') out[p.name] = rescaledText(held, ratio);
	}
	return out;
}

/**
 * A text of amounts, "1Z+ 100, 2Z+ -1 m/s" or "Drop: 0.2; Taxi: 0.1 g", with each bare number the
 * same amount in the new unit. One with its unit is that amount in any system, and a number in a
 * name is no amount.
 */
function rescaledText(text: string, ratio: number): string {
	const named = text.includes(':');
	const bare = named ? /(:\s*)([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(\s*)$/i : /(^|\s)([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)(\s*)$/i;
	return text
		.split(named ? /([;\n])/ : /([,\n])/)
		.map((piece) => piece.replace(bare, (_found, before: string, number: string, after: string) => `${before}${roundedLength(Number(number) * ratio)}${after}`))
		.join('');
}

/** A unit after a number, which an exponent is not. */
const UNIT_AFTER = /[\d.]\s*(?!e[-+]?\d)[a-zµ]/i;

function roundedLength(value: number): number {
	return Number(value.toPrecision(10));
}

/**
 * What a form holds after the display system changed: each `length` param times `ratio`, the old
 * unit in the new one, so it is the same length; a piece's id before its colon is not a length, and
 * a length typed with its unit is the same in any system.
 */
export function rescaled(params: ParamDescriptor[], values: ParamValues, ratio: number): ParamValues {
	const out = { ...values };
	for (const p of params) {
		if (!p.length) continue;
		const held = out[p.name];
		if (typeof held === 'number' && Number.isFinite(held)) out[p.name] = roundedLength(held * ratio);
		else if (typeof held === 'string' && !UNIT_AFTER.test(held)) {
			out[p.name] = held.replace(/(\d+\s*:)|([-+]?(?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)/gi, (found, piece) => piece ?? String(roundedLength(Number(found) * ratio)));
		}
	}
	return out;
}

/** What a form cannot be sent without and does not hold yet, in words: a choice nobody has made, and a field of `required` left blank; null where there is none. */
export function waitsFor(params: ParamDescriptor[], values: ParamValues, required: string[] = []): string | null {
	const unmade = (p: ParamDescriptor) => (required.includes(p.name) || (p.default === undefined && !p.optional)) && (!p.options_from || optionsFor(p).length > 0) && !optionsFor(p).some((o) => o.value === values[p.name]);
	const blank = (p: ParamDescriptor) => required.includes(p.name) && (holdsNothing(values[p.name]) || String(values[p.name]).trim() === '');
	const open = params.filter((p) => (p.type === 'enum' ? unmade(p) : blank(p)));
	return open.length ? `Still needed: ${open.map((p) => `"${p.label.replace(/ \(.*\)$/, '')}"`).join('; ')}.` : null;
}

/** Keep values that are still valid after the descriptor or the project's objects change; reset the rest. */
export function reconcile(params: ParamDescriptor[], previous: ParamValues | undefined): ParamValues {
	const out = defaultValues(params);
	if (!previous) return out;
	for (const p of params) {
		if (p.name in previous && validate(p, previous[p.name]) === null) out[p.name] = previous[p.name];
	}
	return out;
}
