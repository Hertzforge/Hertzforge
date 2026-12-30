import type { View } from '$lib/protocol/types';

/** The views that fill whatever height they are given; a table or a reading takes its rows. */
const FILLS = new Set<View['view']>(['spectrum', 'waterfall', 'matrix', 'shape3d', 'scatter']);

/** A reading of one plot, which fills its frame instead of keeping a plot's height in a column. */
export function lonePlot(views: View[]): boolean {
	return views.length === 1 && FILLS.has(views[0].view);
}

/**
 * Whether a reading draws one set of values two ways, as a surface (`waterfall`) and flat (`matrix`),
 * as a wavelet's scalogram is: the frame's 3D/2D toggle then shows one of them.
 */
export function twoForms(views: View[]): boolean {
	return views.some((v) => v.view === 'waterfall') && views.some((v) => v.view === 'matrix');
}

/** The views a reading shows: of a surface drawn two ways, the flat one in 2D and the surface in 3D. */
export function shownForms(views: View[], flat: boolean): View[] {
	if (!twoForms(views)) return views;
	const hidden = flat ? 'waterfall' : 'matrix';
	return views.filter((v) => v.view !== hidden);
}

/**
 * The views drawn with a 3-D view across their top (`place: 'top'`), by their places in `views`:
 * the 3-D view and the plots down the main column, the tables and readings in the column beside
 * them. Null when no 3-D view is placed so.
 */
export function topColumns(views: View[]): { main: number[]; side: number[] } | null {
	if (!views.some((v) => v.view === 'shape3d' && v.place === 'top')) return null;
	const main: number[] = [];
	const side: number[] = [];
	views.forEach((v, i) => (v.view === 'table' || v.view === 'reading' ? side : main).push(i));
	return { main, side };
}

/**
 * Whether a click in a 3-D view the selection shows runs its `pick`: only when a table beside it
 * picks its rows with the same operation, so the click draws as picking a row does (a station on
 * a time comparison's geometry). A view of a geometry's part carries the click that adds an
 * entity, which what the selection shows never runs.
 */
export function clickDraws(view: View, views: View[]): boolean {
	if (view.view !== 'shape3d' || !view.pick) return false;
	const op = view.pick.op;
	return views.some((v) => v.view === 'table' && v.select?.op === op);
}

/** The least height, in pixels, a pane keeps when the divider beside it is dragged. */
export const PANE_MIN = 120;

/**
 * The flex weights of a column's panes after the divider under pane `i` moves `dy` pixels: the
 * pane above and the one below trade height, neither going under `min`, and the others keep
 * theirs. The weights keep the sum of `grows`, the weights the panes had, so a pane with no weight
 * of its own (one folded while the others were sized) opens again at its default share.
 */
export function dragDivider(heights: number[], grows: number[], i: number, dy: number, min = PANE_MIN): number[] {
	const pair = heights[i] + heights[i + 1];
	const above = Math.min(Math.max(heights[i] + dy, Math.min(min, pair / 2)), pair - Math.min(min, pair / 2));
	const sized = heights.map((h, k) => (k === i ? above : k === i + 1 ? pair - above : h));
	const total = sized.reduce((s, h) => s + h, 0);
	const sum = grows.reduce((s, g) => s + g, 0);
	return sized.map((h) => (h * sum) / total);
}

/** The main column's share of the width when the divider between the columns is dragged to `x`. */
export function columnShare(x: number, left: number, width: number): number {
	return Math.min(0.8, Math.max(0.2, (x - left) / width));
}

/** The screen width, px, under which a page read across has the tree and the action table folded: beside both it would keep less than half the screen. */
export const FOLD_BELOW = 1300;

/** Whether the project tree and the action table start folded beside what is shown. */
export const foldsBeside = (screenWidth: number, readAcross: boolean): boolean => readAcross && screenWidth < FOLD_BELOW;
