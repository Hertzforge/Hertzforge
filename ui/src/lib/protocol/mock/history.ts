/** The mock services' time windows and spectrograms: made up from what the run plays now. */

import type { SpectrogramView, SpectrumView } from '../types';

/** A plot's `window_s`, checked as the service checks it: up to a minute of time, five seconds to ten minutes of spectra. */
export function windowOf(quantity: string, raw: unknown, refuse: (message: string) => never): { window_s?: number } {
	const range = { time: [0.001, 60], spectrogram: [5, 600] }[quantity];
	if (raw === undefined || raw === null) return quantity === 'spectrogram' ? { window_s: 30 } : {};
	if (!range) return refuse('"window_s" applies to time and spectrogram plots only');
	if (typeof raw !== 'number' || !(raw >= range[0] && raw <= range[1])) return refuse(`a ${quantity} plot's "window_s" is a number of seconds from ${range[0]} to ${range[1]}`);
	return { window_s: raw };
}

interface Signal {
	title: string;
	unit: string;
	/** The station's time now, s. */
	now: number;
	fs: number;
}

/** The last `seconds` of a signal: its samples where they fit in `points`, else the smallest and largest of each interval, `peak(t)` either side of zero. */
export function timeWindow(s: Signal & { name: string }, seconds: number, points: number, at: (t: number) => number, peak: (t: number) => number): SpectrumView {
	const from = Math.max(0, s.now - seconds);
	const every = (s.now - from) * s.fs <= points;
	const n = every ? Math.max(2, Math.floor((s.now - from) * s.fs)) : points;
	const x = Float64Array.from({ length: n }, (_, i) => from + ((s.now - from) * i) / (n - 1));
	const y = x.map((t, i) => (every ? at(t) : (i % 2 ? 1 : -1) * peak(t)));
	return { view: 'spectrum', title: s.title, x: { label: 'Time', unit: 's', scale: 'linear' }, y: { label: 'Amplitude', unit: s.unit, scale: 'linear' }, series: [{ name: s.name, role: 'measured', x, y }] } as SpectrumView;
}

const kept = new WeakMap<object, Map<string, { t: number; levels: Float32Array }[]>>();
const ROW_S = 0.25;

/** The run's spectra so far, one taken now; `level` is the level from `lo` to `hi` Hz. */
export function spectrogram(run: object, s: Signal, seconds: number, home: [number, number], density: boolean, level: (lo: number, hi: number) => number): SpectrogramView {
	const df = 2;
	const edges = [1];
	while (edges[edges.length - 1] < s.fs / 2) edges.push(Math.max(edges[edges.length - 1] + df, edges[edges.length - 1] * 2 ** (1 / 96)));
	const cols = edges.length - 1;
	const all = kept.get(run) ?? new Map<string, { t: number; levels: Float32Array }[]>();
	kept.set(run, all);
	const rows = all.get(s.title) ?? [];
	all.set(s.title, rows);
	const last = rows[rows.length - 1]?.t ?? -Infinity;
	if (s.now < last - ROW_S) rows.length = 0;
	if (s.now - last >= ROW_S * 0.9) rows.push({ t: Math.round(s.now / ROW_S) * ROW_S, levels: Float32Array.from({ length: cols }, (_, c) => level(edges[c], edges[c + 1])) });
	const shown = rows.filter((r) => r.t >= s.now - seconds);
	const values = new Float32Array(shown.length * cols);
	shown.forEach((r, i) => values.set(r.levels, i * cols));
	return {
		view: 'spectrogram',
		title: s.title,
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		x_home: home,
		edges: Float64Array.from(edges),
		times: Float64Array.from(shown, (r) => r.t),
		row_s: ROW_S,
		span_s: seconds,
		end_s: s.now,
		values,
		value: density ? { label: 'PSD', unit: `${s.unit}²/Hz` } : { label: 'Amplitude', unit: s.unit }
	};
}

/** A tone's levels: its peak where it is, with its second and third harmonics, over a noise floor. */
export function toneLevels(hz: number, peak: number, floor: number): (lo: number, hi: number) => number {
	return (lo, hi) => {
		let v = floor * (0.6 + 0.8 * Math.random());
		for (const [k, part] of [[1, 1], [2, 0.03], [3, 0.012]]) {
			const f = hz * k;
			if (f >= lo - 2 && f <= hi + 2) v = Math.max(v, peak * part * (f >= lo && f <= hi ? 1 : 0.4));
		}
		return v;
	};
}
