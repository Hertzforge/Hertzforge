/**
 * The pre-run checks as the review hold lists them: warnings first, each in the order the
 * controller gave, and the one line that sums them up.
 */
import type { FeasibilityVerdict, PreRunCheck } from '$lib/protocol/types';

/** A run state's checks, or none while its identification is not done. */
export function checksOf(feasibility: FeasibilityVerdict | null | undefined): PreRunCheck[] {
	return feasibility?.checks ?? [];
}

/** The checks to list: warnings before information, otherwise in the controller's order. */
export function ordered(checks: PreRunCheck[]): PreRunCheck[] {
	return [...checks.filter((c) => c.severity === 'warning'), ...checks.filter((c) => c.severity !== 'warning')];
}

/** The list's heading: how many warnings, or that there are none. */
export function checksHeading(checks: PreRunCheck[]): string {
	const n = checks.filter((c) => c.severity === 'warning').length;
	if (n === 0) return 'Pre-Run Checks: No Warnings';
	return `Pre-Run Checks: ${n} Warning${n === 1 ? '' : 's'}`;
}

/** Longer than this a check is folded after its first sentence: on the Run card it ran past the verb under it. */
const SHORT = 160;

/** A check's sentence to show, and the rest of what it says to fold; a short check, or one sentence, is shown whole. */
export function inShort(message: string): { first: string; rest: string } {
	const end = message.length > SHORT ? message.search(/[.:] (?=[A-Z\d])/) : -1;
	return end < 0 ? { first: message, rest: '' } : { first: message.slice(0, end + 1), rest: message.slice(end + 2) };
}
