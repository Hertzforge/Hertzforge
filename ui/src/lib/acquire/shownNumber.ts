/**
 * How a setup's numbers are written in its boxes and beside them. A number a person typed is
 * written whole. One with more digits than anybody types came from arithmetic (a rate read from a
 * time column, a band edge converted between units): it is written to the digits it supports, so
 * that 52.199999999999946 reads 52.2. The number held is never changed by how it is written.
 */

/** The digits kept of a number that arithmetic left long. */
const KEPT = 6;
/** Digits a person types: a number with no more of them is written whole. */
const TYPED = 8;

const digitsOf = (text: string) => text.replace(/e.*$/i, '').replace(/^-?0*\.?0*/, '').replace(/[^0-9]/g, '').length;

const KEY = 'hertzforge.acquire.typedNumbers.v1';
/** The long numbers kept as typed; the oldest go first. */
const MOST = 200;

function storage(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

/** The numbers a person typed with more digits than `TYPED`, by the number held, as they are written. */
const typed = new Map<string, string>(kept());

function kept(): [string, string][] {
	try {
		const saved: unknown = JSON.parse(storage()?.getItem(KEY) ?? '[]');
		return Array.isArray(saved) ? saved.filter((e): e is [string, string] => Array.isArray(e) && e.length === 2 && e.every((x) => typeof x === 'string')) : [];
	} catch {
		return [];
	}
}

/** A person typed `as`, which is held as `v`: it is written whole from here on, a reload included. */
export function noteTyped(v: number, as: number = v): void {
	if (!Number.isFinite(v) || !Number.isFinite(as) || (digitsOf(String(v)) <= TYPED && v === as)) return;
	typed.delete(String(v));
	typed.set(String(v), String(as));
	while (typed.size > MOST) typed.delete(typed.keys().next().value!);
	try {
		storage()?.setItem(KEY, JSON.stringify([...typed]));
	} catch {
		/* storage refused; it is written whole until the page is left */
	}
}

/** `v` as its box shows it, one that arithmetic left long to `kept` digits: a level is read to 4, a frequency or a rate to more. */
export function shownNumber(v: number, kept = KEPT): string {
	if (!Number.isFinite(v)) return '';
	const whole = String(v);
	const own = typed.get(whole);
	if (own !== undefined) return own;
	if (digitsOf(whole) <= TYPED || Number.isInteger(v)) return whole;
	// the noise alone taken off, where that leaves a number a person would have typed
	const near = String(Number(v.toPrecision(10)));
	if (digitsOf(near) <= TYPED) return near;
	const before = Math.max(0, Math.floor(Math.log10(Math.abs(v))) + 1);
	return String(Number(v.toPrecision(Math.max(kept, before))));
}

/** Whether two rates or frequencies are the same: to a part in a million, closer than any clock holds one. */
export function sameRate(a: number, b: number): boolean {
	return Math.abs(a - b) <= 1e-6 * Math.max(Math.abs(a), Math.abs(b));
}
