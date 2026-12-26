/**
 * Where a coherence map's cells go, apart from the canvas: each line drawn across its own bin,
 * on a linear or log frequency axis, and which cell is under a point. The values and the bin
 * edges are the service's, but for a view that gives none; nothing here changes one, it only places it.
 */

/**
 * The edges of each line's bin: the service's, or, for a view that says only where its lines are,
 * halfway between one line and the next, the first and the last as wide on both sides. Empty for a
 * single line, which has no width.
 */
export function binEdges(view: { x_values: ArrayLike<number>; edges?: Float64Array }): Float64Array {
	const x = view.x_values;
	const n = x.length;
	if (view.edges) return view.edges;
	if (n < 2) return new Float64Array(0);
	const inner = Float64Array.from({ length: n - 1 }, (_, i) => (x[i] + x[i + 1]) / 2);
	return Float64Array.of(2 * x[0] - inner[0], ...inner, 2 * x[n - 1] - inner[n - 2]);
}

/** The lines a frequency axis can draw: every one on a linear axis; on a log axis, those whose whole bin lies above zero. None without edges. */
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
