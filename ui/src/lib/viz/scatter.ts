/**
 * Where a scatter's points go, apart from the canvas: the one range both axes take, the points a
 * log axis has a place for, and which point is under the pointer. The values are the service's;
 * nothing here changes one.
 */
import type { ScatterView } from '$lib/protocol/types';
import { snappedRange } from './axes';

/** Whether a point can be drawn: both its values finite, and above zero on a log axis. */
export function drawable(x: number, y: number, log: boolean): boolean {
	return Number.isFinite(x) && Number.isFinite(y) && (!log || (x > 0 && y > 0));
}

/** The share of the points' own span left clear at each end of a log axis. */
const CLEAR = 0.05;

/**
 * A log range about data from `low` to `high`, a little clear of it at each end. It is not snapped
 * outward to decades as a spectrum's is: both axes take it, so a decade added at each end left the
 * points a ninth of the square. One value takes a factor of two each side.
 */
function clearLog(low: number, high: number): [number, number] {
	const factor = low === high ? 2 : (high / low) ** CLEAR;
	return [low / factor, high * factor];
}

/** The points drawn, by index, and the range both axes take, which holds every one; null when there is none. */
export function laidOut(view: ScatterView, log: boolean): { points: number[]; lo: number; hi: number } | null {
	const points: number[] = [];
	let low = Infinity;
	let high = -Infinity;
	for (let i = 0; i < view.x_values.length; i++) {
		const x = view.x_values[i];
		const y = view.y_values[i];
		if (!drawable(x, y, log)) continue;
		points.push(i);
		low = Math.min(low, x, y);
		high = Math.max(high, x, y);
	}
	if (!points.length) return null;
	const [lo, hi] = log ? clearLog(low, high) : snappedRange(low, high);
	return { points, lo, hi };
}

/** What the points left out are told as, or null when every one is drawn. */
export function leftOut(view: ScatterView, drawn: number): string | null {
	const count = view.x_values.length - drawn;
	if (!count) return null;
	const one = count === 1;
	return `${count.toLocaleString('en-US')} ${view.point.toLowerCase()}${one ? '' : 's'} at zero on either axis ${one ? 'has' : 'have'} no place on a log axis and ${one ? 'is' : 'are'} not drawn.`;
}

/**
 * The part of the line y = factor x inside the square [lo, hi] on both axes, by its two ends;
 * null when it passes outside.
 */
export function lineWithin(factor: number, lo: number, hi: number): { x0: number; y0: number; x1: number; y1: number } | null {
	const x0 = Math.max(lo, lo / factor);
	const x1 = Math.min(hi, hi / factor);
	return x1 > x0 ? { x0, y0: factor * x0, x1, y1: factor * x1 } : null;
}

/** The index in `points` of the one nearest the pointer, within `reach` pixels; null when none is. */
export function nearest(px: ArrayLike<number>, py: ArrayLike<number>, x: number, y: number, reach: number): number | null {
	let best: number | null = null;
	let least = reach * reach;
	for (let k = 0; k < px.length; k++) {
		const d = (px[k] - x) ** 2 + (py[k] - y) ** 2;
		if (d <= least) {
			least = d;
			best = k;
		}
	}
	return best;
}
