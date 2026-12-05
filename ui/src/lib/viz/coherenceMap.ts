/**
 * Where a coherence map's cells go, apart from the canvas: each line drawn across its own bin,
 * on a linear or log frequency axis, and which cell is under a point. The values are the
 * service's; nothing here changes one, it only places it.
 */

/**
 * The edges of each line's bin, one more than there are lines: halfway to its neighbors, and as
 * far beyond the first and last lines as the spacing next to them.
 */
export function binEdges(x: ArrayLike<number>): Float64Array {
	const n = x.length;
	const out = new Float64Array(n + 1);
	if (n === 0) return out;
	if (n === 1) {
		out[0] = x[0] - 0.5;
		out[1] = x[0] + 0.5;
		return out;
	}
	for (let i = 1; i < n; i++) out[i] = 0.5 * (x[i - 1] + x[i]);
	out[0] = x[0] - (out[1] - x[0]);
	out[n] = x[n - 1] + (x[n - 1] - out[n - 1]);
	return out;
}

/** The lines a frequency axis can draw: every one on a linear axis; on a log axis, those whose whole bin lies above zero. */
export function drawnLines(edges: ArrayLike<number>, log: boolean): { first: number; last: number } | null {
	const n = edges.length - 1;
	let first = 0;
	if (log) while (first < n && !(edges[first] > 0)) first++;
	return first < n ? { first, last: n - 1 } : null;
}

/** The pixel across `width` that frequency `f` sits at, between `lo` and `hi`, on a linear or log axis. */
export function place(f: number, lo: number, hi: number, log: boolean, width: number): number {
	if (log) return ((Math.log(f) - Math.log(lo)) / (Math.log(hi) - Math.log(lo))) * width;
	return ((f - lo) / (hi - lo)) * width;
}

/** The frequency at pixel `px` across `width`: `place` the other way. */
export function frequencyAt(px: number, lo: number, hi: number, log: boolean, width: number): number {
	const t = px / width;
	return log ? Math.exp(Math.log(lo) + t * (Math.log(hi) - Math.log(lo))) : lo + t * (hi - lo);
}

/** The line whose bin holds `f`, by bisection on the edges; null outside every bin. */
export function lineAt(f: number, edges: ArrayLike<number>): number | null {
	const n = edges.length - 1;
	if (n < 1 || !(f >= edges[0]) || !(f <= edges[n])) return null;
	let lo = 0;
	let hi = n;
	while (hi - lo > 1) {
		const mid = (lo + hi) >> 1;
		if (edges[mid] <= f) lo = mid;
		else hi = mid;
	}
	return lo;
}
