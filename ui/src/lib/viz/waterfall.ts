/**
 * The waterfall's arithmetic, kept out of the component so it can be tested without a GPU: which
 * points join into segments, the level range the colors span, the ticks, and which records are
 * named. The vertex shader repeats the axis mapping (`fraction`, as `stageMap`'s `x` and `z` apply
 * it) on the GPU, so changing an axis between linear and log moves no data.
 */

import { niceTicks, openingFoot } from './axes';
import { logTicks } from './logTicks';

/** Where a level tick stands on the stage, at a fraction `f` of the level axis: the back left
 * edge, at the low end of the abscissa where the records are named, for every kind of data
 * (Brandon, 2026-11-21). It first stood at the back right. */
export function levelAt(f: number): [number, number, number] {
	return [-0.02, STAGE.y, f * STAGE.z];
}

/** Closest two labels of one kind may stand on screen, in pixels; nearer ones are skipped. */
export const LABEL_GAP_PX = 12;

/** A label pinned over the stage: whether it is in front of the camera, where it lands on screen,
 * the box its text takes there, and the kind it is thinned among ('rec' a record name, 'z' a
 * level, null never thinned). */
export interface ScreenLabel {
	sx: number;
	sy: number;
	box: { left: number; top: number; right: number; bottom: number };
	front: boolean;
	thinned: 'rec' | 'z' | null;
}

/**
 * Which labels are shown. Record names and levels are each thinned by where they land on screen,
 * so forty names on a depth axis seen end-on, or a decade every few pixels, do not overprint. The
 * levels stand by the record names at the back left edge: the names are placed first, and a
 * level whose text would cross a name's is skipped.
 */
export function shownLabels(labels: ScreenLabel[], gap = LABEL_GAP_PX): boolean[] {
	const shown = labels.map((l) => l.front);
	const near = (a: ScreenLabel, b: ScreenLabel) => Math.hypot(a.sx - b.sx, a.sy - b.sy) < gap;
	// a level and a name both end at their points, so their texts can cross while the points
	// stand apart: they are judged by the boxes they take
	const over = (a: ScreenLabel, b: ScreenLabel) =>
		a.box.left < b.box.right && b.box.left < a.box.right && a.box.top < b.box.bottom && b.box.top < a.box.bottom;
	const names: ScreenLabel[] = [];
	for (const kind of ['rec', 'z'] as const) {
		let last: ScreenLabel | null = null;
		labels.forEach((l, i) => {
			if (!shown[i] || l.thinned !== kind) return;
			if ((last && near(l, last)) || (kind === 'z' && names.some((n) => over(l, n)))) {
				shown[i] = false;
				return;
			}
			last = l;
			if (kind === 'rec') names.push(l);
		});
	}
	return shown;
}

/** Whether a label lies under a bar over the stage: its end would show beside the bar as a word cut off. */
export const underBar = (label: ScreenLabel['box'], bar: ScreenLabel['box']): boolean => label.left < bar.right && bar.left < label.right && label.top < bar.bottom && bar.top < label.bottom;

/** How far down, in pixels, a title goes to stand clear of the ticks of its axis, which turn with the stage and it does not. */
export function clearBelow(title: ScreenLabel['box'], ticks: ScreenLabel['box'][]): number {
	let down = 0;
	for (const t of [...ticks].sort((a, b) => a.top - b.top)) {
		if (t.left < title.right && title.left < t.right && t.top < title.bottom + down && title.top + down < t.bottom) down = t.bottom + 2 - title.top;
	}
	return down;
}

/** At most this many record labels; past it every nth record is named. */
export const LABEL_LIMIT = 40;

/** Stage size: abscissa across, records receding, level up. Wide and shallow. */
export const STAGE = { x: 1.6, y: 0.9, z: 0.5 } as const;

/**
 * Decades a log level axis spans at most, below its highest value. A simulated plant's FRF falls
 * to 1e-14 at 0 Hz, and spanning that would press every resonance flat; anything lower than the
 * floor is drawn at the floor.
 */
export const LOG_DECADES = 8;

/** Whether a value can be drawn on an axis: finite, and positive when the axis is log. */
export function drawable(v: number, log: boolean): boolean {
	return Number.isFinite(v) && (!log || v > 0);
}

/**
 * Index pairs for one LineSegments draw: consecutive points of a record join when both are
 * drawable, so a gap (NaN, or a level at or below zero on a log axis) breaks the line, and no
 * segment ever crosses from one record to the next.
 */
export function segmentIndex(
	offsets: ArrayLike<number>,
	x: ArrayLike<number>,
	z: ArrayLike<number>,
	logX: boolean,
	logZ: boolean
): Uint32Array {
	const records = offsets.length - 1;
	let count = 0;
	for (let r = 0; r < records; r++) {
		for (let i = offsets[r]; i + 1 < offsets[r + 1]; i++) {
			if (drawable(x[i], logX) && drawable(x[i + 1], logX) && drawable(z[i], logZ) && drawable(z[i + 1], logZ)) count++;
		}
	}
	const out = new Uint32Array(2 * count);
	let k = 0;
	for (let r = 0; r < records; r++) {
		for (let i = offsets[r]; i + 1 < offsets[r + 1]; i++) {
			if (drawable(x[i], logX) && drawable(x[i + 1], logX) && drawable(z[i], logZ) && drawable(z[i + 1], logZ)) {
				out[k++] = i;
				out[k++] = i + 1;
			}
		}
	}
	return out;
}

/** The record each point belongs to, for the depth attribute. */
export function recordOf(offsets: ArrayLike<number>, points: number): Float32Array {
	const out = new Float32Array(points);
	for (let r = 0; r + 1 < offsets.length; r++) out.fill(r, offsets[r], offsets[r + 1]);
	return out;
}

/**
 * The levels a stage's range is set from: every record's, less a record `autoscale` marks false (a
 * model's prediction beside its measurement, which the range is the measurement's alone).
 */
export function rangedLevels(z: ArrayLike<number>, offsets: ArrayLike<number>, autoscale?: readonly boolean[]): ArrayLike<number> {
	if (!autoscale || autoscale.every(Boolean)) return z;
	const out: number[] = [];
	for (let r = 0; r + 1 < offsets.length; r++) {
		if (autoscale[r] === false) continue;
		for (let i = offsets[r]; i < offsets[r + 1]; i++) out.push(z[i]);
	}
	return out;
}

/**
 * The level range the stage and the colors span: the pinned range when the data pins one (and the
 * axis is linear), else the drawable values' own range. On a log axis the range is in real
 * values, never below the smallest positive level, and at most `LOG_DECADES` deep.
 */
export function levelRange(z: ArrayLike<number>, log: boolean, pinned?: [number, number]): [number, number] {
	if (pinned && !log) return pinned;
	let lo = Infinity;
	let hi = -Infinity;
	for (let i = 0; i < z.length; i++) {
		const v = z[i];
		if (!drawable(v, log)) continue;
		if (v < lo) lo = v;
		if (v > hi) hi = v;
	}
	if (!(hi >= lo)) return log ? [1, 10] : [0, 1];
	if (log) lo = Math.max(lo, hi / 10 ** LOG_DECADES, openingFoot([z], [], LOG_DECADES) ?? 0);
	if (hi === lo) return log ? [lo / 10 ** 0.5, hi * 10 ** 0.5] : [lo - 0.5 || -0.5, hi + 0.5];
	return [lo, hi];
}

/**
 * The abscissa range the stage spans: the range the view sends, which covers only the points
 * drawn. On a log axis a range that starts at or below zero starts instead at the first positive
 * abscissa; a range sent from 20 Hz keeps 20 Hz, though the records carry lines from 1 Hz with
 * nothing drawn on them.
 */
export function abscissaRange(range: [number, number], x: ArrayLike<number>, log: boolean): [number, number] {
	const [a, b] = range;
	if (!log) return a < b ? [a, b] : [a, a + 1];
	const top = b > 0 ? b : 1;
	if (a > 0 && a < top) return [a, top];
	let lo = Infinity;
	for (let i = 0; i < x.length; i++) if (x[i] > 0 && x[i] < lo) lo = x[i];
	return [Math.min(Number.isFinite(lo) ? lo : top / 10, top / 1.0001), top];
}

/** A value's place on an axis span, 0 at `range[0]` and 1 at `range[1]`, in log10 when `log`. */
export function fraction(v: number, range: [number, number], log: boolean): number {
	if (log) {
		const a = Math.log10(range[0]);
		const b = Math.log10(range[1]);
		return (Math.log10(v) - a) / (b - a);
	}
	return (v - range[0]) / (range[1] - range[0]);
}

/** Ticks for an axis span: about five on a linear axis (`niceTicks`), decades on a log axis. */
export function axisTicks(range: [number, number], log: boolean): number[] {
	if (!log) return niceTicks(range[0], range[1], 5).values;
	const ticks = logTicks(range[0], range[1], [1]);
	return ticks.length >= 2 ? ticks : logTicks(range[0], range[1]);
}

/** Which records get a label: every one up to `limit`, then every nth, always the last. */
export function namedRecords(count: number, limit = LABEL_LIMIT): number[] {
	if (count <= limit) return Array.from({ length: count }, (_, i) => i);
	const stride = Math.ceil(count / limit);
	const out: number[] = [];
	for (let i = 0; i < count; i += stride) out.push(i);
	if (out[out.length - 1] !== count - 1) out.push(count - 1);
	return out;
}

/**
 * The point under the cursor from a GPU pick: `pixels` is a `size` x `size` RGBA8 read back
 * around the cursor, each covered pixel holding its point's index plus one in little-endian
 * bytes and an empty one zero. Returns the point nearest the center, or null when none is.
 */
export function pickedPoint(pixels: Uint8Array, size: number): number | null {
	const c = (size - 1) / 2;
	let best: number | null = null;
	let bestDistance = Infinity;
	for (let j = 0; j < size; j++) {
		for (let i = 0; i < size; i++) {
			const k = 4 * (j * size + i);
			const id = pixels[k] + pixels[k + 1] * 256 + pixels[k + 2] * 65536 + pixels[k + 3] * 16777216;
			if (!id) continue;
			const distance = (i - c) ** 2 + (j - c) ** 2;
			if (distance < bestDistance) {
				bestDistance = distance;
				best = id - 1;
			}
		}
	}
	return best;
}

/**
 * Triangle indices for a surface: record r and r + 1 are joined between points i and i + 1 when
 * the two records have as many points and all four corners are drawable. A scalogram's rows are
 * on one clock, so every row pair joins.
 */
export function surfaceIndex(
	offsets: ArrayLike<number>,
	x: ArrayLike<number>,
	z: ArrayLike<number>,
	logX: boolean,
	logZ: boolean
): Uint32Array {
	const out: number[] = [];
	const ok = (i: number) => drawable(x[i], logX) && drawable(z[i], logZ);
	for (let r = 0; r + 2 < offsets.length; r++) {
		const a = offsets[r];
		const b = offsets[r + 1];
		const n = b - a;
		if (offsets[r + 2] - b !== n) continue;
		for (let i = 0; i + 1 < n; i++) {
			const p = a + i;
			const q = b + i;
			if (ok(p) && ok(p + 1) && ok(q) && ok(q + 1)) out.push(p, p + 1, q + 1, p, q + 1, q);
		}
	}
	return Uint32Array.from(out);
}

/** The station each point stands at: its record's, from `depths`, or the record itself. */
export function stationOf(offsets: ArrayLike<number>, points: number, depths?: ArrayLike<number>): Float32Array {
	const out = recordOf(offsets, points);
	if (depths) for (let i = 0; i < points; i++) out[i] = depths[out[i]];
	return out;
}

/** Where a value lands on the stage: x across, z up (null past the axis), station or `y` back. */
export interface StageMap {
	x(v: number): number | null;
	z(v: number): number | null;
	depth(station: number): number;
	/** On a stage of paths: the depth of a value on the `y` axis. */
	y(v: number): number;
}

/**
 * A map onto `STAGE` for these ranges; a level past the range is held at the top or floor. With
 * `yRange`, points stand at depths of their own on it (a stage of paths).
 */
export function stageMap(
	xRange: [number, number],
	logX: boolean,
	zRange: [number, number],
	logZ: boolean,
	stations: number,
	yRange?: [number, number]
): StageMap {
	const span = yRange ? yRange[1] - yRange[0] : 0;
	return {
		x: (v) => (drawable(v, logX) ? fraction(v, xRange, logX) * STAGE.x : null),
		z: (v) => (drawable(v, logZ) ? Math.min(1, Math.max(0, fraction(v, zRange, logZ))) * STAGE.z : null),
		depth: (s) => (stations > 1 ? (s / (stations - 1)) * STAGE.y : 0),
		y: (v) => (yRange && span > 0 ? Math.min(1, Math.max(0, (v - yRange[0]) / span)) * STAGE.y : 0)
	};
}

function quad(out: number[], a: number[], b: number[], c: number[], d: number[]) {
	out.push(...a, ...b, ...c, ...a, ...c, ...d);
}

/**
 * A limit band's triangles at its station, between `inner` and `outer`, or out to the top (an
 * upper band) or floor (a lower one) when there is no `outer`. A segment with a gap at either end
 * is left out.
 */
export function zoneTriangles(
	zone: { station: number; side: 'upper' | 'lower'; x: ArrayLike<number>; y?: ArrayLike<number>; inner: ArrayLike<number>; outer?: ArrayLike<number> },
	map: StageMap,
	out: number[] = []
): number[] {
	const station = map.depth(zone.station);
	const edge = zone.side === 'upper' ? STAGE.z : 0;
	const at = (i: number): [number, number, number, number] | null => {
		const x = map.x(zone.x[i]);
		const a = map.z(zone.inner[i]);
		const b = zone.outer ? map.z(zone.outer[i]) : edge;
		const y = zone.y ? map.y(zone.y[i]) : station;
		return x === null || a === null || b === null ? null : [x, y, a, b];
	};
	for (let i = 0; i + 1 < zone.x.length; i++) {
		const p = at(i);
		const q = at(i + 1);
		if (!p || !q) continue;
		quad(out, [p[0], p[1], p[2]], [q[0], q[1], q[2]], [q[0], q[1], q[3]], [p[0], p[1], p[3]]);
	}
	return out;
}

/** The pattern a zone's edge is drawn in, a dash and a gap in stage lengths: an alarm limit dashed, an abort limit dotted, as on a flat plot. */
export const EDGE_DASHES = { warning: [0.022, 0.013], abort: [0.004, 0.007] } as const;

/** The limit a zone starts at (its `inner` edge) as the segments of a broken line, whose pattern says which limit it is. */
export function zoneEdge(zone: { station: number; x: ArrayLike<number>; y?: ArrayLike<number>; inner: ArrayLike<number> }, map: StageMap, [dash, gap]: readonly [number, number] | readonly number[], out: number[] = []): number[] {
	const station = map.depth(zone.station);
	const at = (i: number): [number, number, number] | null => {
		const x = map.x(zone.x[i]);
		const z = map.z(zone.inner[i]);
		return x === null || z === null ? null : [x, zone.y ? map.y(zone.y[i]) : station, z];
	};
	let along = 0;
	for (let i = 0; i + 1 < zone.x.length; i++) {
		const p = at(i);
		const q = at(i + 1);
		if (!p || !q) continue;
		const length = Math.hypot(q[0] - p[0], q[1] - p[1], q[2] - p[2]);
		const point = (s: number) => p.map((v, k) => v + ((q[k] - v) * s) / length);
		for (let s = 0; s < length - 1e-9; ) {
			const phase = (along + s) % (dash + gap);
			const inDash = phase < dash - 1e-9;
			const end = Math.min(length, s + Math.max(1e-6, (inDash ? dash : dash + gap) - phase));
			if (inDash) out.push(...point(s), ...point(end));
			s = end;
		}
		along += length;
	}
	return out;
}

/** Each line past an abort limit as a rectangle across its bin, from the limit to the top or floor. */
export function exceedTriangles(
	hit: { station: number; side: 'upper' | 'lower'; x0: ArrayLike<number>; x1: ArrayLike<number>; y0?: ArrayLike<number>; y1?: ArrayLike<number>; z: ArrayLike<number> },
	map: StageMap,
	out: number[] = []
): number[] {
	const station = map.depth(hit.station);
	const edge = hit.side === 'upper' ? STAGE.z : 0;
	for (let i = 0; i < hit.x0.length; i++) {
		const a = map.x(hit.x0[i]);
		const b = map.x(hit.x1[i]);
		const z = map.z(hit.z[i]);
		if (a === null || b === null || z === null) continue;
		const lo = Math.max(0, Math.min(STAGE.x, a));
		const hi = Math.max(0, Math.min(STAGE.x, b));
		const ya = hit.y0 ? map.y(hit.y0[i]) : station;
		const yb = hit.y1 ? map.y(hit.y1[i]) : station;
		// a path's rectangle runs along the path, so its two edges stand at their own depths
		if (hi > lo || ya !== yb) quad(out, [a, ya, z], [b, yb, z], [b, yb, edge], [a, ya, edge]);
	}
	return out;
}

/** A wall from floor to top through one abscissa a station, as a scalogram's cone is drawn. */
export function wallTriangles(wall: ArrayLike<number>, map: StageMap, out: number[] = []): number[] {
	for (let k = 0; k + 1 < wall.length; k++) {
		const a = map.x(wall[k]);
		const b = map.x(wall[k + 1]);
		if (a === null || b === null) continue;
		const ya = map.depth(k);
		const yb = map.depth(k + 1);
		quad(out, [a, ya, 0], [b, yb, 0], [b, yb, STAGE.z], [a, ya, STAGE.z]);
	}
	return out;
}

/** The value at a place on an axis span, `fraction`'s inverse. */
export function unfraction(t: number, range: [number, number], log: boolean): number {
	if (log) {
		const a = Math.log10(range[0]);
		const b = Math.log10(range[1]);
		return 10 ** (a + t * (b - a));
	}
	return range[0] + t * (range[1] - range[0]);
}

/**
 * Where a ray (`origin` + t `direction`, in stage coordinates) meets the stage: the floor, or the
 * back wall when the view looks along the floor. The point, or null when it meets neither in front
 * of the camera.
 */
export function onStage(origin: [number, number, number], direction: [number, number, number]): [number, number, number] | null {
	const [ox, oy, oz] = origin;
	const [dx, dy, dz] = direction;
	const floor = Math.abs(dz) > 0.15 * Math.hypot(dx, dy, dz);
	const t = floor ? -oz / dz : dy !== 0 ? (STAGE.y - oy) / dy : -1;
	if (!(t > 0) || !Number.isFinite(t)) return null;
	return [ox + t * dx, oy + t * dy, oz + t * dz];
}

/**
 * A region's marks on the stage: its floor and back wall shaded as triangles, and its two edges as
 * lines on both, between stage x `a` and `b`.
 */
export function regionMarks(a: number, b: number): { faces: number[]; edges: number[] } {
	const { y: Y, z: Z } = STAGE;
	const lo = Math.max(0, Math.min(STAGE.x, Math.min(a, b)));
	const hi = Math.max(0, Math.min(STAGE.x, Math.max(a, b)));
	const faces: number[] = [];
	const edges: number[] = [];
	if (hi <= lo) return { faces, edges };
	faces.push(lo, 0, 0, hi, 0, 0, hi, Y, 0, lo, 0, 0, hi, Y, 0, lo, Y, 0);
	faces.push(lo, Y, 0, hi, Y, 0, hi, Y, Z, lo, Y, 0, hi, Y, Z, lo, Y, Z);
	for (const x of [lo, hi]) edges.push(x, 0, 0, x, Y, 0, x, Y, 0, x, Y, Z);
	return { faces, edges };
}

/**
 * The veil over a span the stage leaves out (a `cut` region), between stage x `a` and `b`: the
 * front, the back and the top of the box that span takes up, as triangles. Drawn in the plot's
 * background at part opacity, it dims every record's curve inside the span from wherever the stage
 * is looked at, as the flat plot's shading dims them.
 */
export function cutVeil(a: number, b: number): number[] {
	const { y: Y, z: Z } = STAGE;
	const lo = Math.max(0, Math.min(STAGE.x, Math.min(a, b)));
	const hi = Math.max(0, Math.min(STAGE.x, Math.max(a, b)));
	if (hi <= lo) return [];
	const faces: number[] = [];
	for (const y of [0, Y]) faces.push(lo, y, 0, hi, y, 0, hi, y, Z, lo, y, 0, hi, y, Z, lo, y, Z);
	faces.push(lo, 0, Z, hi, 0, Z, hi, Y, Z, lo, 0, Z, hi, Y, Z, lo, Y, Z);
	return faces;
}

/** Which part of a draggable region a handle moves: its low edge, the whole of it, or its high edge. */
export type HandlePart = 'low' | 'move' | 'high';

/**
 * The handles a draggable region is moved by on the stage, along the floor's front edge between
 * stage x `a` and `b`: one at each end when the span has two edges to drag, and one in the middle
 * that slides the whole of it; with `only`, the handle of that edge alone. The rest of the stage
 * stays the camera's. A span that runs past the stage keeps its handles on the part that shows;
 * one wholly off it has none.
 */
export function regionHandles(a: number, b: number, two: boolean, only?: 'low' | 'high'): { part: HandlePart; at: [number, number, number] }[] {
	if (Math.max(a, b) < 0 || Math.min(a, b) > STAGE.x) return [];
	const lo = Math.max(0, Math.min(a, b));
	const hi = Math.min(STAGE.x, Math.max(a, b));
	if (only) return [{ part: only, at: [only === 'low' ? lo : hi, 0, 0] }];
	const middle: { part: HandlePart; at: [number, number, number] } = { part: 'move', at: [(lo + hi) / 2, 0, 0] };
	return two ? [{ part: 'low', at: [lo, 0, 0] }, middle, { part: 'high', at: [hi, 0, 0] }] : [middle];
}

/**
 * The strokes of a handle's face, in fractions of its width, as [x0, y0, x1, y1]: an arrow pointing
 * left on the low end, one pointing right on the high end, and three bars on the middle.
 */
export function handleStrokes(part: HandlePart): [number, number, number, number][] {
	if (part === 'move') return [0.36, 0.5, 0.64].map((y) => [0.3, y, 0.7, y]);
	const tip = part === 'low' ? 0.26 : 0.74;
	const back = part === 'low' ? 0.47 : 0.53;
	return [
		[1 - tip, 0.5, tip, 0.5],
		[back, 0.29, tip, 0.5],
		[back, 0.71, tip, 0.5]
	];
}
