/**
 * The shell's one rule for linear ticks (`niceStep`, `niceTicks`), which every linear axis it labels
 * itself takes (bars, the coherence map, the waterfall, the 3-D axes) and the spectrum's range snaps
 * to (`snappedRange`); and the labeled axes about a model: the box at the model's bounds carries
 * tick marks and values along one edge per axis, the edge on the outside of the box as seen from
 * the camera, with the axis titled by its unit. The pane projects the box's corners to the screen
 * each frame; this places the labels on the picture.
 */

/** A point on the picture, in pixels from the top left. */
export interface Point {
	x: number;
	y: number;
}

/**
 * The step of 1, 2 or 5 times a power of ten nearest to dividing `lo` to `hi` into `want` parts:
 * every linear axis the shell labels itself takes its ticks at this step. `hi` above `lo`, both
 * finite.
 */
export function niceStep(lo: number, hi: number, want = 4): number {
	const raw = (hi - lo) / want;
	const power = 10 ** Math.floor(Math.log10(raw));
	const unit = raw / power;
	return (unit < 1.5 ? 1 : unit < 3.5 ? 2 : unit < 7.5 ? 5 : 10) * power;
}

/** The tick values between `lo` and `hi`, at a step of 1, 2 or 5 times a power of ten that gives about `want` of them (`niceStep`), and the decimals they are written with. */
export function niceTicks(lo: number, hi: number, want = 4): { values: number[]; decimals: number } {
	if (!(hi > lo) || !Number.isFinite(lo) || !Number.isFinite(hi)) return { values: [lo], decimals: 0 };
	const step = niceStep(lo, hi, want);
	const decimals = Math.max(0, -Math.floor(Math.log10(step)));
	const values: number[] = [];
	for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + step * 1e-9; v += step) {
		values.push(Number(v.toFixed(decimals)));
	}
	return { values, decimals };
}

/**
 * A linear range about data from `lo` to `hi`, padded by 4% of the span each side and snapped
 * outward to the tick step (`niceStep`, about seven parts); data that starts at or just above
 * zero keeps zero as its floor. A single value is padded by a tenth of itself, or by one at zero.
 */
export function snappedRange(lo: number, hi: number): [number, number] {
	if (lo === hi) {
		const pad = Math.abs(lo) * 0.1 || 1;
		return [lo - pad, hi + pad];
	}
	const span = hi - lo;
	const step = niceStep(lo, hi, 7);
	const a = lo >= 0 && lo - span * 0.04 < 0 ? 0 : Math.floor((lo - span * 0.04) / step) * step;
	const b = Math.ceil((hi + span * 0.04) / step) * step;
	return [a, b];
}

/** The x a plot is at when all of it is at one, to within rounding (a tone that dwells); null for a plot with a length. */
export function oneX(xs: ArrayLike<number> | undefined): number | null {
	if (!xs?.length) return null;
	const [a, b] = [xs[0], xs[xs.length - 1]];
	return Number.isFinite(a) && Number.isFinite(b) && a > 0 && Math.abs(b - a) <= 1e-4 * a ? a : null;
}

/** Decades under a plot's highest value that its log axis opens on: below them a measured spectrum is its noise. */
export const OPEN_DECADES = 6;
/** The share of a curve's points that may lie under the axis it opens on, and by how much more than this factor. */
const STRAY_SHARE = 0.02;
const STRAY_FACTOR = 10;
/** And by how much under a curve's middle value they lie: a band-limited record's levels outside its band. */
const UNDER_MIDDLE = 1e3;
/** A curve of fewer points than this has none to call stray. */
const FEW_POINTS = 20;

/**
 * Where a log axis opens at its foot. The few points far under the rest of a curve (the line at zero
 * frequency, a filter's stop band) would squeeze the band the data is in flat, so they are left under
 * the axis; a curve in `whole` (a reference, a limit) is in view down to its lowest, but for a measured one with the
 * same far points. Null when nothing is left out.
 */
export function openingFoot(curves: readonly ArrayLike<number | null>[], whole: readonly ArrayLike<number | null>[], decades = OPEN_DECADES): number | null {
	// a stage holds a million points: an even sample of them places its foot as well
	const sampled = (col: ArrayLike<number | null>) => (col.length <= 40000 ? Array.from(col) : Array.from({ length: 20000 }, (_, i) => col[Math.floor((i * col.length) / 20000)]));
	const usable = (col: ArrayLike<number | null>) => sampled(col).filter((v): v is number => v !== null && Number.isFinite(v) && v > 0).sort((a, b) => a - b);
	const drawn = curves.map(usable).filter((c) => c.length);
	const kept = whole.map(usable).filter((c) => c.length);
	if (!drawn.length) return null;
	const top = Math.max(...drawn.map((c) => c[c.length - 1]), ...kept.map((c) => c[c.length - 1]));
	const footOf = (c: number[]) => {
		if (c.length < FEW_POINTS) return Math.max(c[0], Math.min(top / 10 ** decades, c[c.length - 1]));
		const stray = c[Math.floor(c.length * STRAY_SHARE)];
		return Math.max(stray > c[0] * STRAY_FACTOR ? stray : c[0], c[Math.floor(c.length / 2)] / UNDER_MIDDLE, Math.min(top / 10 ** decades, c[c.length - 1]));
	};
	// a measured floor can come as the reference: one that falls further than an axis opens on has the same skirts as a record
	const foot = Math.min(...drawn.map(footOf), ...kept.map((c) => (c.length < FEW_POINTS || c[0] >= c[c.length - 1] / 10 ** decades ? c[0] : footOf(c))));
	return foot > Math.min(...drawn.map((c) => c[0])) * STRAY_FACTOR ? foot : null;
}

/**
 * The columns, one a series, a plot's y range is set from: each series still on the plot, less one
 * the service sends with `autoscale: false`. That is a model's prediction, drawn on the range its
 * measurements set and clipped outside it: an FRF synthesized from modes with no rigid-body modes
 * falls toward zero at low frequency and would otherwise pull the floor decades under the data.
 */
export function rangedColumns<T>(series: readonly { autoscale?: boolean }[], cols: readonly T[], kept: (index: number) => boolean = () => true): T[] {
	return cols.filter((_, i) => kept(i) && series[i]?.autoscale !== false);
}

/** An axis's labeled edge on the picture: the box corners it runs between, by index, and the unit direction pointing away from the box, where its labels go. */
export interface LabeledEdge {
	from: number;
	to: number;
	out: Point;
}

/**
 * For each axis, the edge of the box to label: of the four parallel to it, the one whose middle
 * lies lowest on the picture and, among those, outermost, so the labels sit below and beside the
 * model rather than across it. `corners` are the eight projected corners, indexed by bits (1 for
 * x at the high end, 2 for y, 4 for z); `centre` is the projected centre of the box. `out` points
 * from the box's middle through the edge's, where the labels go.
 */
export function labeledEdges(corners: Point[], centre: Point): LabeledEdge[] {
	return [1, 2, 4].map((bit) => {
		let best: LabeledEdge | null = null;
		let score = -Infinity;
		for (let from = 0; from < 8; from++) {
			if (from & bit) continue;
			const to = from | bit;
			const mx = (corners[from].x + corners[to].x) / 2 - centre.x;
			const my = (corners[from].y + corners[to].y) / 2 - centre.y;
			const s = my + Math.abs(mx);
			if (s > score) {
				score = s;
				const d = Math.hypot(mx, my);
				best = { from, to, out: d > 0 ? { x: mx / d, y: my / d } : { x: 0, y: 1 } };
			}
		}
		return best!;
	});
}

/** Where a value `v` in `lo`..`hi` falls on the edge from `a` to `b`. */
export function along(a: Point, b: Point, lo: number, hi: number, v: number): Point {
	const t = hi > lo ? (v - lo) / (hi - lo) : 0.5;
	return { x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t };
}

/**
 * The x range a plot built again opens on in place of its data's own: the one the person zoomed to
 * on the same plot, and null when nobody has. A range the data gave is not kept: a run's first
 * frame is empty, and a report's figure of the same title is another record's.
 */
export function keptRange(was: { shown: { min?: number | null; max?: number | null } | null; zoomedX: boolean; sameTitle: boolean; followX: boolean }): { min: number; max: number } | null {
	const { shown } = was;
	if (was.followX || !was.zoomedX || !was.sameTitle || shown?.min == null || shown.max == null) return null;
	return { min: shown.min, max: shown.max };
}

/**
 * The edges of a view's alarm and abort zones, one column each, for the y range to take in: a
 * limit the legend names is on the plot. `within` leaves out what is off the x the plot opens on.
 */
export function bandEdges(bands: readonly { x: readonly (number | null)[]; lower: readonly (number | null)[] | null; upper: readonly (number | null)[] | null }[] | undefined, within?: readonly [number, number]): (number | null)[][] {
	const inside = (x: number | null) => !within || (x !== null && x >= within[0] && x <= within[1]);
	return (bands ?? []).flatMap((b) => [b.lower, b.upper].flatMap((edge) => (edge ? [edge.map((v, i) => (inside(b.x[i]) ? v : null))] : [])));
}
