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
