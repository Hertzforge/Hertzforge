/**
 * A specification matrix as a grid reads it: each channel's level on the diagonal, the coherence of
 * each pair above it and their phase below it. The service sends every element's magnitude and phase
 * on the same lines (`project.show`, flat); coherence is read from them line by line.
 *
 * The matrix holds conj(X_a) X_b at row a, column b, so its phase is the phase of the column's
 * channel less that of the row's: positive where the column's channel leads.
 */

import type { SeriesOverride } from './paneOptions';
import type { NumericArray, SpectrumView } from '$lib/protocol/types';
import { formatTick } from './format';
import { logTicks } from './logTicks';
import { edgesFromCenters } from './matrixGrid';

export interface SpecMatrix {
	names: string[];
	/** The frequency of each line, and whether the axis is logarithmic. */
	x: NumericArray;
	log: boolean;
	/** The unit of each channel's level, and the axis's word for a level. */
	units: (string | null)[];
	label: string;
	/** Row by row, every element's magnitude and phase in degrees. */
	magnitude: NumericArray[];
	phase: NumericArray[];
}

export type Quantity = 'level' | 'coherence' | 'phase';

export const PHASE_RANGE: [number, number] = [-180, 180];
export const COHERENCE_RANGE: [number, number] = [0, 1];

export const quantityAt = (r: number, c: number): Quantity => (r === c ? 'level' : r < c ? 'coherence' : 'phase');

/** The matrix two flat plots of one object hold, or null when they do not hold every pair of the same channels once. */
export function readMatrix(magnitude: SpectrumView, phase: SpectrumView): SpecMatrix | null {
	const n = Math.round(Math.sqrt(magnitude.series.length));
	if (n < 2 || n * n !== magnitude.series.length || phase.series.length !== n * n) return null;
	const pairs = magnitude.series.map((s) => s.name.split('/'));
	if (pairs.some((p) => p.length !== 2)) return null;
	const names = [...new Set(pairs.map((p) => p[0]))];
	// a log axis leaves out the lines that are zero, so the lines are those of the longest record
	const x = [...magnitude.series, ...phase.series].reduce((long, s) => (s.x.length > long.length ? s.x : long), magnitude.series[0].x);
	const place = new Map(Array.from(x, (f, k) => [f, k]));
	const whole = (s: { x: NumericArray; y: NumericArray }): NumericArray | null => {
		if (s.x.length !== s.y.length) return null;
		if (s.x.length === x.length) return s.y;
		const out = new Float64Array(x.length).fill(NaN);
		for (let k = 0; k < s.x.length; k++) {
			const at = place.get(s.x[k]);
			if (at === undefined) return null;
			out[at] = s.y[k];
		}
		return out;
	};
	const at = new Map(magnitude.series.map((s, i) => [s.name, i]));
	const phases = new Map(phase.series.map((s) => [s.name, s]));
	const log = magnitude.x.scale === 'log';
	// the line at zero frequency has no place on a logarithmic axis, and would leave none to the rest
	const from = log ? Math.max(0, x.findIndex((f) => f > 0)) : 0;
	const out: SpecMatrix = { names, x: x.slice(from), log, units: names.map((a) => magnitude.series[at.get(`${a}/${a}`) ?? 0].unit ?? magnitude.y.unit), label: magnitude.y.label, magnitude: [], phase: [] };
	for (const a of names) {
		for (const b of names) {
			const [i, turned] = [at.get(`${a}/${b}`), phases.get(`${a}/${b}`)];
			const [size, angle] = [i === undefined ? null : whole(magnitude.series[i]), turned ? whole(turned) : null];
			if (!size || !angle) return null;
			// a line with a phase and no magnitude is one whose magnitude is zero
			out.magnitude.push(Float64Array.from(size, (v, k) => (Number.isNaN(v) && Number.isFinite(angle[k]) ? 0 : v)).slice(from));
			out.phase.push(angle.slice(from));
		}
	}
	return names.length === n ? out : null;
}

/** Under this coherence a line's phase is noise, and is not drawn. */
export const PHASE_COHERENCE = 0.1;

/** What the cell at row r, column c draws, line by line; NaN where there is none. */
export function cellValues(m: SpecMatrix, r: number, c: number): Float64Array {
	const n = m.names.length;
	const kind = quantityAt(r, c);
	const g = m.magnitude[r * n + c];
	if (kind === 'level') return Float64Array.from(g, (v) => (v > 0 ? v : NaN));
	const [a, b] = [m.magnitude[r * n + r], m.magnitude[c * n + c]];
	const coherence = Float64Array.from(g, (v, k) => (a[k] > 0 && b[k] > 0 ? (v * v) / (a[k] * b[k]) : NaN));
	return kind === 'phase' ? Float64Array.from(m.phase[r * n + c], (v, k) => (coherence[k] >= PHASE_COHERENCE ? v : NaN)) : coherence;
}

/** A coherence averaged over `band`, the whole of it unless one is given, each line by the part of its bin inside; null with none. */
export function bandAverage(m: SpecMatrix, r: number, c: number, band: readonly [number, number] = [0, Infinity]): number | null {
	const values = cellValues(m, r, c);
	const edges = edgesFromCenters(m.x, m.log);
	let [sum, width] = [0, 0];
	values.forEach((v, k) => {
		const inside = Math.min(edges[k + 1], band[1]) - Math.max(edges[k], band[0]);
		if (!Number.isFinite(v) || !(inside > 0)) return;
		sum += v * inside;
		width += inside;
	});
	return width > 0 ? sum / width : null;
}

/** The band asked for by its two ends as typed, an end left out being the matrix's own; or why it is none. */
export function bandOf(m: SpecMatrix, from: string, to: string): { band: [number, number] } | { why: string } {
	const [lo, hi] = [m.x[0], m.x[m.x.length - 1]];
	const end = (text: string, own: number) => (text.trim() ? Number(text) : own);
	const band: [number, number] = [end(from, lo), end(to, hi)];
	if (!band.every(Number.isFinite)) return { why: 'A band is two frequencies in Hz.' };
	if (!(band[0] < band[1])) return { why: 'The band starts below where it ends.' };
	if (band[1] < lo || band[0] > hi) return { why: `The matrix runs from ${formatTick(lo)} to ${formatTick(hi)} Hz.` };
	return { band: [Math.max(lo, band[0]), Math.min(hi, band[1])] };
}

/** Which columns are shown, from the one at `from`, and how many are out of view on each side. */
export function columnsSaid(from: number, shown: number, n: number): string {
	const after = n - from - shown;
	return `Columns ${from + 1} to ${from + shown} of ${n}: ${[from && `${from} before`, after && `${after} more`].filter(Boolean).join(', ')}.`;
}

/** The five steps coherence is shaded in, by pattern: 0 the emptiest. */
export const STEPS = ['0 to 0.2', '0.2 to 0.4', '0.4 to 0.6', '0.6 to 0.8', '0.8 to 1'];
export const stepOf = (coherence: number): number => Math.min(4, Math.max(0, Math.floor(coherence * 5 + 1e-9)));

/** The range the levels of these channels share, of all of them unless some are given: whole decades. */
export function levelRange(m: SpecMatrix, of: number[] = m.names.map((_, k) => k)): [number, number] {
	let [lo, hi] = [Infinity, -Infinity];
	of.forEach((k) => cellValues(m, k, k).forEach((v) => {
		if (Number.isFinite(v)) [lo, hi] = [Math.min(lo, v), Math.max(hi, v)];
	}));
	if (!(hi > 0)) return [1e-6, 1];
	const [a, b] = [Math.floor(Math.log10(lo) + 1e-9), Math.ceil(Math.log10(hi) - 1e-9)];
	return [10 ** a, 10 ** Math.max(b, a + 1)];
}

/** The scale of each unit the levels are in: no two units have an axis in common. */
export function levelScales(m: SpecMatrix): { unit: string | null; range: [number, number]; names: string[] }[] {
	return [...new Set(m.units)].map((unit) => {
		const of = m.names.flatMap((_, k) => (m.units[k] === unit ? [k] : []));
		return { unit, range: levelRange(m, of), names: of.map((k) => m.names[k]) };
	});
}

/**
 * A phase as the runs to draw: where it passes 180 degrees between two lines the curve goes to that
 * edge and comes in again at the other one, and does not cross the cell. `wraps` is where.
 */
export function wrapped(x: ArrayLike<number>, phase: ArrayLike<number>): { runs: [number, number][][]; wraps: { x: number; up: boolean }[] } {
	const runs: [number, number][][] = [];
	const wraps: { x: number; up: boolean }[] = [];
	let run: [number, number][] = [];
	const end = () => {
		if (run.length) runs.push(run);
		run = [];
	};
	for (let k = 0; k < phase.length; k++) {
		if (!Number.isFinite(phase[k])) {
			end();
			continue;
		}
		const last = run.at(-1);
		if (last && Math.abs(phase[k] - last[1]) > 180) {
			const up = phase[k] < last[1];
			const next = phase[k] + (up ? 360 : -360);
			const edge = up ? 180 : -180;
			const at = next === last[1] ? 0 : (edge - last[1]) / (next - last[1]);
			const crossed = last[0] + at * (x[k] - last[0]);
			run.push([crossed, edge]);
			end();
			wraps.push({ x: crossed, up });
			run.push([crossed, -edge]);
		}
		run.push([x[k], phase[k]]);
	}
	end();
	return { runs, wraps };
}

/** How a curve broken into runs is drawn: every run alike, off the ramp a plot of many curves is colored along, so that it reads as the one curve it is. */
export const ONE_CURVE = { dash: [], marker: null, colorVar: '--series-measured', offRamp: true } satisfies SeriesOverride;

/** A cell opened large: one curve on its own axes, its phase a curve for each run between wraps, since the pane draws across a gap. */
export function largeView(m: SpecMatrix, r: number, c: number): SpectrumView {
	const [row, column] = [m.names[r], m.names[c]];
	const kind = quantityAt(r, c);
	const axis = { label: 'Frequency', unit: 'Hz', scale: m.log ? 'log' : 'linear' } as const;
	const values = cellValues(m, r, c);
	if (kind !== 'phase') {
		const level = kind === 'level';
		return { view: 'spectrum', title: level ? `Level of ${row}` : `Coherence of ${row} and ${column}`, x: axis, y: level ? { label: m.label, unit: m.units[r], scale: 'log' } : { label: 'Coherence', unit: null, scale: 'linear' }, series: [{ name: level ? row : `${row} and ${column}`, role: 'measured', x: m.x, y: values }] };
	}
	return { view: 'spectrum', title: `Phase of ${column} relative to ${row}`, x: axis, y: { label: 'Phase', unit: '°', scale: 'linear' }, series: (values.some(Number.isFinite) ? wrapped(m.x, values).runs : [Array.from(m.x, (x): [number, number] => [x, NaN])]).map((run) => ({ name: `${column} relative to ${row}`, role: 'measured', x: Float64Array.from(run, (p) => p[0]), y: Float64Array.from(run, (p) => p[1]) })) };
}

// ---- where things go ------------------------------------------------------------------------

/** The least cell curves can be read in, and the least a number fits in, CSS pixels. */
export const CURVE_CELL = { w: 84, h: 62 };
export const NUMBER_CELL = 27;
/** Width of a character of a name or a tick label at the grid's 11 px, at most. */
const CHAR = 7;

export interface MatrixLayout {
	/** Curves in every cell, or numbers and sketches. */
	curves: boolean;
	width: number;
	height: number;
	left: number;
	top: number;
	cell: { w: number; h: number };
	gap: number;
	/** Columns drawn at once: all of them, or as many as the pane holds a number in. */
	columns: number;
	/** Whether the names over the columns stand on end, where their cells are narrower than they are. */
	upright: boolean;
	/** Characters of a name that fit beside its row, and above its column. */
	chars: { row: number; column: number };
}

/** The grid in a pane `width` wide. It is as tall as it needs and never wider: where a number would not fit its cell it holds fewer columns. */
export function matrixLayout(names: string[], width: number, summary = false): MatrixLayout {
	const n = names.length;
	const longest = Math.max(...names.map((name) => name.length));
	const row = Math.min(longest, 16);
	const names_ = row * CHAR + 8;
	const room = (left: number, right: number, gap: number) => Math.floor((width - left - right + gap) / n) - gap;
	const left = names_ + 74;
	const w = Math.min(420, room(left, 50, 8));
	const curves = !summary && w >= CURVE_CELL.w;
	if (curves) {
		const h = Math.max(CURVE_CELL.h, Math.min(190, Math.round(w * 0.62)));
		return { curves, columns: n, upright: false, left, top: 24, cell: { w, h }, gap: 8, width: left + n * (w + 8) - 8 + 50, height: 24 + n * (h + 8) - 8 + 40, chars: { row, column: Math.floor(w / CHAR) } };
	}
	const across = width - names_ - 4 + 3;
	const columns = Math.max(1, Math.min(n, Math.floor(across / (NUMBER_CELL + 3))));
	const side = Math.max(NUMBER_CELL, Math.min(72, Math.floor(across / columns) - 3));
	const upright = longest * CHAR > side;
	const top = upright ? names_ : 24;
	const h = Math.max(26, Math.round(side * 0.6));
	return { curves, columns, upright, left: names_, top, cell: { w: side, h }, gap: 3, width: names_ + columns * (side + 3) + 1, height: top + n * (h + 3), chars: { row, column: row } };
}

/** The first of the `shown` columns drawn of `n`, from `from`, moved no further than brings column `c` in. */
export const columnsFrom = (from: number, shown: number, n: number, c: number): number => Math.max(0, Math.min(n - shown, c, Math.max(from, c - shown + 1)));

/** Whether curves fit the pane at all, so that a choice between them and the summary is worth asking. */
export const curvesFit = (names: string[], width: number): boolean => matrixLayout(names, width).curves;

/** A name in at most `chars` characters: both ends of it, since channels of one part differ at the end. */
export function shortName(name: string, chars: number): string {
	if (name.length <= chars) return name;
	if (chars < 4) return name.slice(-Math.max(1, chars));
	const tail = Math.ceil((chars - 1) / 2);
	return `${name.slice(0, chars - 1 - tail)}…${name.slice(-tail)}`;
}

export const place = (v: number, [lo, hi]: readonly [number, number], log: boolean): number => (log ? Math.log(v / lo) / Math.log(hi / lo) : (v - lo) / (hi - lo));

/** Frequency labels under one cell, none over another or past its sides. */
export function frequencyTicks(range: [number, number], log: boolean, width: number): { at: number; text: string; anchor: 'start' | 'middle' | 'end' }[] {
	const [lo, hi] = range;
	const step = 10 ** Math.floor(Math.log10(hi - lo));
	const all = log ? [...logTicks(lo, hi, [1]), ...logTicks(lo, hi, [2, 5])] : Array.from({ length: 11 }, (_, k) => Math.ceil(lo / step + k) * step).filter((v) => v <= hi);
	const kept: { at: number; text: string; anchor: 'start' | 'middle' | 'end'; from: number; to: number }[] = [];
	for (const v of all) {
		const at = place(v, range, log) * width;
		const text = formatTick(v);
		const size = text.length * CHAR;
		const anchor = at < size / 2 ? 'start' : at > width - size / 2 ? 'end' : 'middle';
		const from = anchor === 'start' ? at : anchor === 'end' ? at - size : at - size / 2;
		if (kept.every((k) => from >= k.to + 8 || from + size <= k.from - 8)) kept.push({ at, text, anchor, from, to: from + size });
	}
	// a band inside one decade may hold a single round number of a log axis, which gives no scale to read it by
	if (log && kept.length < 2) return frequencyTicks(range, false, width).map((t) => ({ ...t, at: place(Number(t.text), range, true) * width }));
	return kept.sort((a, b) => a.at - b.at).map(({ at, text, anchor }) => ({ at, text, anchor }));
}

/** An end of a level axis, or a decade on it. */
export const levelText = (v: number): string => (v < 0.01 ? v.toExponential(0) : formatTick(v));

/** Labels for a level axis `height` tall: whole decades, as many as have room. */
export function levelTicks([lo, hi]: [number, number], height: number): { v: number; text: string }[] {
	const [a, b] = [Math.round(Math.log10(lo)), Math.round(Math.log10(hi))];
	const every = Math.max(1, Math.ceil((b - a) / Math.max(1, Math.floor(height / 18))));
	return Array.from({ length: Math.floor((b - a) / every) + 1 }, (_, k) => 10 ** (a + k * every)).map((v) => ({ v, text: levelText(v) }));
}

/** The next cell an arrow key goes to, or null for any other key. */
export function step(key: string, r: number, c: number, n: number): { r: number; c: number } | null {
	const by = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[key];
	if (!by) return null;
	const keep = (v: number) => Math.min(n - 1, Math.max(0, v));
	return { r: keep(r + by[0]), c: keep(c + by[1]) };
}
