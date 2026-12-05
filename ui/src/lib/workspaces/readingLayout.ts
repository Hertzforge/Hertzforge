import type { View } from '$lib/protocol/types';

/** The views that fill whatever height they are given; a table or a reading takes its rows. */
const FILLS = new Set<View['view']>(['spectrum', 'waterfall', 'matrix', 'shape3d']);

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
