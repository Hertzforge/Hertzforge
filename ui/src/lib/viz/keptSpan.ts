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
 * Along a `log` axis a span slid keeps the ratio of its edges, which is its width on the plot.
 */
export function heldWithin(within: Within, part: DragPart, was: { x0: number; x1: number }, x0: number, x1: number, log = false): { x0: number; x1: number } {
	if (part === 'move' && log && was.x0 > 0) {
		const ratio = was.x1 / was.x0;
		const start = Math.max(within.low, Math.min(x0, within.high / ratio));
		return { x0: start, x1: start * ratio };
	}
	if (part === 'move') {
		const length = was.x1 - was.x0;
		const start = Math.max(within.low, Math.min(x0, within.high - length));
		return { x0: start, x1: start + length };
	}
	if (part === 'low') return { x0: Math.max(within.low, Math.min(x0, was.x1)), x1: was.x1 };
	return { x0: was.x0, x1: Math.min(within.high, Math.max(x1, was.x0)) };
}

/**
 * The ends a dragged span is held between, if it is held: its record's, for a span that is what is
 * kept of one (`within`), or the gap it may be dragged in (`between`).
 */
export function heldIn(region: Pick<Region, 'within' | 'between'>): Within | undefined {
	return region.within ?? region.between;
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

/**
 * A span as it is sent when it is let go: each edge that was dragged rounded to the region's
 * `figures`, when it has them, and the span held inside the ends it is held between (`heldIn`),
 * which rounding may have taken an edge past. An edge that was not dragged is sent as it stood.
 */
export function settled(region: Pick<Region, 'figures' | 'within' | 'between' | 'grid'>, part: DragPart, x0: number, x1: number): { x0: number; x1: number } {
	const round = (x: number) => (region.figures ? Number(x.toPrecision(region.figures)) : x);
	const ends = heldIn(region);
	const inside = (x: number) => (ends ? Math.max(ends.low, Math.min(ends.high, x)) : x);
	const span = { x0: part === 'high' ? x0 : inside(round(x0)), x1: part === 'low' ? x1 : inside(round(x1)) };
	return region.grid ? gridded(region.grid, part, span.x0, span.x1) : span;
}

type Grid = NonNullable<Region['grid']>;

/**
 * The grid point an edge at `x` goes to: the one just below the first line at or above `x`, the
 * lines lying midway between grid points, and never below `origin`. A band reads the lines in
 * [x0, x1), so an edge moved this way reads the lines it read before. The service takes a band's
 * edges the same way (`motion_geometry.line_edges`).
 */
export function onGrid(grid: Grid, x: number): number {
	const k = Math.max(Math.ceil((x - grid.origin) / grid.step - 0.5), 0);
	return grid.origin + k * grid.step;
}

/** A span's dragged edges on the grid, at least one step apart; an edge not dragged stays where it stood. */
export function gridded(grid: Grid, part: DragPart, x0: number, x1: number): { x0: number; x1: number } {
	if (part === 'low') return { x0: Math.min(onGrid(grid, x0), x1 - grid.step), x1 };
	if (part === 'high') return { x0, x1: Math.max(onGrid(grid, x1), x0 + grid.step) };
	const low = onGrid(grid, x0);
	return { x0: low, x1: Math.max(onGrid(grid, x1), low + grid.step) };
}

/**
 * An edge on a grid as the form shows it and sends it: four figures, or more where four would move
 * it a quarter of a step or further, which could take it past a line.
 */
export function gridFigures(grid: Grid, x: number): number {
	for (let figures = 4; figures < 15; figures++) {
		const shown = Number(x.toPrecision(figures));
		if (Math.abs(shown - x) < grid.step / 4) return shown;
	}
	return x;
}

/** What a drag sends of a span's edges: both, or the one edge it drags when it drags `only` one. */
export function draggedEdges(drag: NonNullable<Region['drag']>, x0: number, x1: number): Record<string, number> {
	return { ...(drag.only === 'high' ? {} : { [drag.low]: x0 }), ...(drag.high && drag.only !== 'low' ? { [drag.high]: x1 } : {}) };
}

/** The span's edges in words, said on the plot while it is dragged; of a span with `only` one edge to drag, that edge. */
export function spanText(span: { x0: number; x1: number }, unit: string | null | undefined, only?: 'low' | 'high'): string {
	if (only) return withUnit(formatNumber(only === 'low' ? span.x0 : span.x1), unit);
	return `${formatNumber(span.x0)} to ${withUnit(formatNumber(span.x1), unit)}`;
}

/**
 * The regions drawn once a dragged span is let go, until the answer's regions take their place: the
 * span stands at the edges it was let go at. A zoom or pan in that time places every region from
 * this list, so the span keeps those edges and does not go back to the ones it had before the drag.
 * `at` is where the span is among `drawn`, or -1 when it was drawn apart from them while dragged
 * (a span that previews cuts or frames); it is then added. Returns the list and the span's place in it.
 */
export function letGo(drawn: Region[], at: number, region: Region, span: { x0: number; x1: number }): { regions: Region[]; at: number } {
	const sent = { ...region, x0: span.x0, x1: span.x1 };
	if (at >= 0 && at < drawn.length) return { regions: drawn.map((r, i) => (i === at ? sent : r)), at };
	return { regions: [...drawn, sent], at: drawn.length };
}

/**
 * The region a press on a span takes hold of: the one drawn where it is pressed, `drawn[at]`, which
 * after a drag stands at the edges it was let go at until the answer comes back; else `shown[k]`.
 * A press measured against the edges the plot had before the drag finds neither edge under it, and
 * slides the whole span.
 */
export function pressed(drawn: Region[], at: number, shown: Region[], k: number): Region | undefined {
	return (at >= 0 ? drawn[at] : undefined) ?? shown[k];
}

/**
 * Where a span's edges `a` and `b`, in pixels, are drawn on a plot `width` wide: an edge beyond it is
 * drawn at its side. A press and an edge's drag start there; measured from an edge off the plot, a
 * press at the side finds no edge under it, and a dragged edge does not follow the pointer.
 */
export function drawnEdges(a: number, b: number, width: number): [number, number] {
	const inside = (x: number) => Math.max(0, Math.min(width, x));
	return [inside(a), inside(b)];
}

/**
 * The part of a span a press at `at` takes, in pixels like the edges `a` and `b`: the edge within
 * `reach` of it when the span has two edges to drag, the nearer one first, or else the whole span.
 */
export function pressedPart(at: number, a: number, b: number, two: boolean, reach: number): DragPart {
	if (!two) return 'move';
	const [low, high] = [Math.abs(at - a), Math.abs(at - b)];
	if (Math.min(low, high) > reach) return 'move';
	return low <= high ? 'low' : 'high';
}
