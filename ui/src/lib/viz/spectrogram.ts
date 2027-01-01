/**
 * A live spectrogram's arithmetic, apart from the canvas: its level range, where a frequency and a
 * time stand, the color of each pixel of the map, and the traces of the waterfall. The numbers are
 * the service's; nothing here changes one.
 */

import type { SpectrogramView } from '$lib/protocol/types';
import { colormapBytes } from './colormap';

/** The levels drawn, and whether they are spaced by their logarithm. */
export interface LevelScale {
	low: number;
	high: number;
	log: boolean;
}

/** The most decades drawn below the largest level: 80 dB of amplitude, 60 dB of density. */
const DECADES = { amplitude: 4, density: 6 };

/**
 * The levels to draw, each end on a half decade so that the colors hold still from frame to frame:
 * from the largest shown down to the noise the quietest tenth of it lies in, so that the scale is
 * spent on what stands above it, and never less than two decades. Only the frequencies on screen
 * count: past a Random test's band there is nothing but noise.
 */
export function levelScale(view: SpectrogramView, log: boolean, fixed: [number, number] | null, across: Across): LevelScale {
	if (fixed && fixed[1] > fixed[0] && (!log || fixed[0] > 0)) return { low: fixed[0], high: fixed[1], log };
	const n = view.edges.length - 1;
	// a column the range only touches is left out
	let c0 = 0;
	let c1 = n;
	while (c0 < n - 1 && view.edges[c0] < across.low * (1 - 1e-9)) c0++;
	while (c1 > c0 + 1 && view.edges[c1] > across.high * (1 + 1e-9)) c1--;
	let top = 0;
	const some: number[] = [];
	const step = Math.max(1, Math.floor((view.times.length * (c1 - c0)) / 2003));
	let i = 0;
	for (let r = 0; r < view.times.length; r++) {
		for (let c = c0; c < c1; c++) {
			const v = view.values[r * n + c];
			if (v > top && v < Infinity) top = v;
			if (i++ % step === 0 && v > 0) some.push(v);
		}
	}
	if (!(top > 0)) top = 1;
	const high = Math.ceil(Math.log10(top) * 2 - 1e-9) / 2;
	some.sort((a, b) => a - b);
	const quiet = some.length ? Math.floor(Math.log10(some[Math.floor(some.length / 10)]) * 2) / 2 : -Infinity;
	const most = view.value.unit?.includes('/Hz') ? DECADES.density : DECADES.amplitude;
	const low = Math.max(high - most, Math.min(high - 2, quiet));
	return { low: log ? 10 ** low : 0, high: 10 ** high, log };
}

/** Where `v` stands in the scale, 0 at its low end to 1 at its high end; NaN for no value. */
export function levelFraction(v: number, s: LevelScale): number {
	if (!Number.isFinite(v)) return NaN;
	const t = s.log ? (v > 0 ? Math.log(v / s.low) / Math.log(s.high / s.low) : 0) : (v - s.low) / (s.high - s.low);
	return Math.min(1, Math.max(0, t));
}

/** The frequencies drawn across. */
export interface Across {
	low: number;
	high: number;
	log: boolean;
}

/** The frequency range to open on: the one held, the view's own band, or all of it. */
export function acrossOf(view: SpectrogramView, log: boolean, fixed: [number, number] | null): Across {
	const e = view.edges;
	const all: [number, number] = [e[0] ?? 1, e[e.length - 1] ?? 2];
	let [low, high] = fixed ?? view.x_home ?? all;
	if (log && low <= 0) low = all[0];
	if (!(high > low)) [low, high] = all;
	return { low, high, log };
}

export function hzAt(fraction: number, a: Across): number {
	return a.log ? a.low * (a.high / a.low) ** fraction : a.low + fraction * (a.high - a.low);
}

export function fractionOf(hz: number, a: Across): number {
	return a.log ? Math.log(hz / a.low) / Math.log(a.high / a.low) : (hz - a.low) / (a.high - a.low);
}

/** The column a frequency falls in, or -1. */
export function columnAt(edges: ArrayLike<number>, hz: number): number {
	const n = edges.length - 1;
	if (n < 1 || !(hz >= edges[0]) || hz > edges[n]) return -1;
	let lo = 0;
	let hi = n - 1;
	while (lo < hi) {
		const mid = (lo + hi + 1) >> 1;
		if (edges[mid] <= hz) lo = mid;
		else hi = mid - 1;
	}
	return lo;
}

/** The row nearest `age` seconds before the newest sample, or -1 where nothing was measured. */
export function rowAt(view: SpectrogramView, age: number): number {
	const t = view.end_s - age;
	let best = -1;
	let off = view.row_s * 0.75 + 1e-9;
	// the newest rows stand half a transform before the newest sample
	const newest = view.times[view.times.length - 1];
	if (t > newest && t - newest < 1) return view.times.length - 1;
	for (let r = 0; r < view.times.length; r++) {
		const d = Math.abs(view.times[r] - t);
		if (d <= off) {
			best = r;
			off = d;
		}
	}
	return best;
}

/**
 * Columns of the values to draw at each of `width` pixels, as `[first, last]` pairs: every column a
 * pixel covers, so that a narrow line is not stepped over.
 */
export function pixelColumns(edges: ArrayLike<number>, a: Across, width: number): Int32Array {
	const out = new Int32Array(width * 2);
	for (let x = 0; x < width; x++) {
		const c0 = columnAt(edges, hzAt(x / width, a));
		const c1 = columnAt(edges, hzAt((x + 1) / width, a));
		out[2 * x] = c0 < 0 ? c1 : c0;
		out[2 * x + 1] = c1 < 0 ? c0 : c1 > c0 ? c1 - (x + 1 < width ? 1 : 0) : c1;
	}
	return out;
}

/** The largest level of row `r` over the columns of pixel `x`; NaN where there is none. */
export function pixelLevel(view: SpectrogramView, r: number, cols: Int32Array, x: number): number {
	const c0 = cols[2 * x];
	if (c0 < 0) return NaN;
	const base = r * (view.edges.length - 1);
	let v = view.values[base + c0];
	for (let c = c0 + 1; c <= cols[2 * x + 1]; c++) v = Math.max(v, view.values[base + c]);
	return v;
}

/** The map as RGBA: frequency across, the oldest time at the top and the newest at the bottom. */
export function mapPixels(view: SpectrogramView, a: Across, s: LevelScale, width: number, height: number, out: Uint8ClampedArray): void {
	const cols = pixelColumns(view.edges, a, width);
	const bytes = colormapBytes(256);
	out.fill(0);
	let drawn = -2;
	for (let y = 0; y < height; y++) {
		const r = rowAt(view, view.span_s * (1 - (y + 0.5) / height));
		const at = y * width * 4;
		if (r === drawn && r >= 0) {
			out.copyWithin(at, at - width * 4, at);
			continue;
		}
		drawn = r;
		if (r < 0) continue;
		for (let x = 0; x < width; x++) {
			const t = levelFraction(pixelLevel(view, r, cols, x), s);
			if (Number.isNaN(t)) continue;
			const k = Math.round(t * 255) * 4;
			out[at + x * 4] = bytes[k];
			out[at + x * 4 + 1] = bytes[k + 1];
			out[at + x * 4 + 2] = bytes[k + 2];
			out[at + x * 4 + 3] = 255;
		}
	}
}

/** The rows a waterfall of `most` traces draws, oldest first: evenly spaced, fixed to the station's time so that a trace is the same one from frame to frame. */
export function waterfallRows(view: SpectrogramView, most: number): number[] {
	const every = Math.max(1, Math.ceil(view.span_s / view.row_s / most));
	const out: number[] = [];
	view.times.forEach((t, r) => {
		if (Math.round(t / view.row_s) % every === 0) out.push(r);
	});
	return out;
}

/** The 3-D view's stage: frequency across, time receding, level up. */
export const SURFACE = { x: 1.6, y: 1.0, z: 0.45 } as const;

/** Points across the surface, at most. */
const SURFACE_COLUMNS = 400;

/**
 * The surface: a point for each frequency column of each row, its height and color the level, and
 * the triangles between them. No triangle spans a gap in the samples, and the newest row stands at
 * the front (y = 0).
 */
export function surfaceMesh(view: SpectrogramView, a: Across, s: LevelScale) {
	const columns = Math.min(SURFACE_COLUMNS, Math.max(2, view.edges.length - 1));
	const rows = view.times.length;
	const cols = pixelColumns(view.edges, a, columns);
	const bytes = colormapBytes(256);
	const positions = new Float32Array(rows * columns * 3);
	const colors = new Uint8Array(rows * columns * 3);
	const levels = new Float32Array(rows * columns);
	const hz = Float64Array.from({ length: columns }, (_, c) => hzAt((c + 0.5) / columns, a));
	const index: number[] = [];
	for (let r = 0; r < rows; r++) {
		const y = ((view.end_s - view.times[r]) / view.span_s) * SURFACE.y;
		const inside = y <= SURFACE.y * 1.0001;
		const joined = r > 0 && inside && view.times[r] - view.times[r - 1] < view.row_s * 1.5 && positions[(r - 1) * columns * 3 + 1] <= SURFACE.y * 1.0001;
		for (let c = 0; c < columns; c++) {
			const i = r * columns + c;
			const v = pixelLevel(view, r, cols, c);
			const t = levelFraction(v, s);
			const f = Number.isNaN(t) ? 0 : t;
			levels[i] = v;
			positions[3 * i] = (c / (columns - 1)) * SURFACE.x;
			positions[3 * i + 1] = y;
			positions[3 * i + 2] = f * SURFACE.z;
			const k = Math.round(f * 255) * 4;
			for (let b = 0; b < 3; b++) colors[3 * i + b] = bytes[k + b];
			if (joined && c > 0) index.push(i - columns - 1, i - columns, i, i - columns - 1, i, i - 1);
		}
	}
	return { columns, positions, colors, levels, hz, index: Uint32Array.from(index) };
}
