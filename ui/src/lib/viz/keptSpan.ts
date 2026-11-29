/**
 * A span that is what is kept of a record (a truncation), while it is dragged on a plot: where the
 * plot holds it, the ends it would cut, and what it says. The edges are the pointer's; on release
 * the service takes each to its sample.
 */

import type { Region } from '$lib/protocol/types';
import { formatNumber, withUnit } from './format';
import type { DragPart } from './frames';

type Within = NonNullable<Region['within']>;

/**
 * The span a drag would leave, kept on the record: the middle dragged keeps its length and stops at
 * either end of the record, and an edge dragged stops at the record's end and at the other edge.
 */
export function heldWithin(within: Within, part: DragPart, was: { x0: number; x1: number }, x0: number, x1: number): { x0: number; x1: number } {
	if (part === 'move') {
		const length = was.x1 - was.x0;
		const start = Math.max(within.low, Math.min(x0, within.high - length));
		return { x0: start, x1: start + length };
	}
	if (part === 'low') return { x0: Math.max(within.low, Math.min(x0, was.x1)), x1: was.x1 };
	return { x0: was.x0, x1: Math.min(within.high, Math.max(x1, was.x0)) };
}

/**
 * The regions to draw while the kept span is dragged, in place of the ones drawn before it: the
 * cut ends from the record's ends to the span's edges as they stand, and every other region as it
 * was.
 */
export function previewCuts(regions: Region[], within: Within, span: { x0: number; x1: number }): Region[] {
	const cuts: Region[] = [];
	if (span.x0 > within.low) cuts.push({ x0: within.low, x1: span.x0, kind: 'cut' });
	if (span.x1 < within.high) cuts.push({ x0: span.x1, x1: within.high, kind: 'cut' });
	return [...cuts, ...regions.filter((r) => r.kind !== 'cut')];
}

/** The span's edges in words, said on the plot while it is dragged. */
export function spanText(span: { x0: number; x1: number }, unit: string | null | undefined): string {
	return `${formatNumber(span.x0)} to ${withUnit(formatNumber(span.x1), unit)}`;
}
