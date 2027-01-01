/**
 * The Control Error view of the example data (PROTOCOL.md, "Control Error"), for every test type:
 * the target flat at 0 dB, each control's error, and where a limit holds the drive down the limited
 * channel's own error in the controls' place, its stretch named. The service builds the real one
 * (`views::control_error`).
 */

import type { LimitRow, SpectrumView } from '../types';

type Values = ArrayLike<number>;

export interface HeldBy {
	channel: number;
	description?: string;
	/** dB on the points the channel held, NaN on the rest. */
	db: Values;
}

export interface ErrorBounds {
	/** What follows the names, where each control has its own bounds. */
	suffix?: string;
	/** dB about 0 on each point: alarm low, alarm high, and abort low, abort high where the test has them. */
	at: (i: number) => readonly [number, number, number?, number?];
}

export interface ControlError {
	x: SpectrumView['x'];
	link?: string;
	points: Values;
	/** The bins' edges, where the points are spectral lines. */
	edges?: Values;
	controls: { name: string; db: Values }[];
	/** What is controlled at one frequency (a tone, a narrowband): a short bar at its own error. */
	parts?: { name: string; hz: number; db: number }[];
	held?: HeldBy[];
	bounds?: ErrorBounds[];
}

/** Points nearer than this ratio of frequency are one stretch held by a limit. */
const STRETCH = 1.06;

export function controlErrorView(e: ControlError): SpectrumView {
	const n = e.points.length;
	const at = (v: Values) => Float64Array.from({ length: n }, (_, i) => v[i]);
	const mid = (i: number) => (i <= 0 ? e.points[0] : i >= n ? e.points[n - 1] : (e.points[i - 1] + e.points[i]) / 2);
	const edge = (i: number) => e.edges?.[i] ?? mid(i);
	const held = (e.held ?? []).filter((h) => Array.from({ length: n }, (_, i) => h.db[i]).some((y) => !Number.isNaN(y)));
	const curve = (name: string, role: SpectrumView['series'][number]['role'], y: Float64Array) => ({
		name,
		role,
		x: at(e.points),
		y,
		...(e.edges ? { shape: 'steps' as const, edges: Float64Array.from(e.edges) } : {})
	});
	const series: SpectrumView['series'] = e.controls.map((c) => curve(c.name, 'measured', at(c.db).map((y, i) => (held.some((h) => !Number.isNaN(h.db[i])) ? NaN : y))));
	for (const p of e.parts ?? []) series.push({ name: p.name, role: 'other', x: Float64Array.of(p.hz), y: Float64Array.of(p.db), shape: 'steps', edges: Float64Array.of(p.hz * 0.98, p.hz * 1.02) });
	const regions: NonNullable<SpectrumView['regions']> = [];
	for (const h of held) {
		series.push(curve(`Active limit: Channel ${h.channel}${h.description ? `, ${h.description}` : ''}`, 'limit', at(h.db)));
		let last: { region: (typeof regions)[number]; i: number } | null = null;
		for (let i = 0; i < n; i++) {
			if (Number.isNaN(h.db[i])) continue;
			const [lo, hi] = [edge(i), edge(i + 1)];
			if (last && (i === last.i + 1 || lo <= (last.region.x1 ?? 0) * STRETCH)) {
				last.region.x1 = hi;
				last.i = i;
			} else {
				const region: (typeof regions)[number] = { x0: lo, x1: hi, kind: 'segment', status: 'info', label: `Ch ${h.channel} Limit Active` };
				regions.push(region);
				last = { region, i };
			}
		}
	}
	series.push(curve('Target', 'reference', new Float64Array(n)));
	for (const b of e.bounds ?? []) {
		const line = (k: 0 | 1 | 2 | 3) => Float64Array.from({ length: n }, (_, i) => b.at(i)[k] ?? NaN);
		const named = (name: string) => `${name}${b.suffix ?? ''}`;
		series.push(curve(named('Alarm high'), 'tolerance', line(1)), curve(named('Alarm low'), 'tolerance', line(0)));
		if (n && b.at(0)[2] !== undefined) series.push(curve(named('Abort high'), 'abort', line(3)), curve(named('Abort low'), 'abort', line(2)));
	}
	return {
		view: 'spectrum',
		title: 'Control Error',
		x: e.x,
		y: { label: 'Error', unit: 'dB', scale: 'linear' },
		series,
		...(regions.length ? { regions } : {}),
		link: e.link ?? 'frequency'
	};
}

/** `x` against `of` in dB, `per` a decade: 10 for a density, 20 for an amplitude. */
export const errorOf = (x: number, of: number, per: number): number => (x > 0 && of > 0 ? per * Math.log10(x / of) : NaN);

/** A limit's ceiling at `f`, straight in log and log between its rows; none outside them. */
export function limitAt(rows: { freq_hz: number; ceiling: number }[], f: number): number {
	if (!rows.length || f < rows[0].freq_hz || f > rows[rows.length - 1].freq_hz) return Infinity;
	let k = 0;
	while (k < rows.length - 2 && f > rows[k + 1].freq_hz) k++;
	const a = rows[k];
	const b = rows[Math.min(k + 1, rows.length - 1)];
	if (b.freq_hz === a.freq_hz || a.ceiling <= 0 || b.ceiling <= 0) return a.ceiling;
	return a.ceiling * (b.ceiling / a.ceiling) ** (Math.log(f / a.freq_hz) / Math.log(b.freq_hz / a.freq_hz));
}

/**
 * A limited channel's row of the review after identification, in the service's words: `margins` are
 * hertz and how far under its limit the channel is predicted there, dB (negative: over it).
 */
export function limitRow(channel: number, description: string, margins: readonly (readonly [number, number])[]): LimitRow {
	const hz = (f: number) => String(Number(f.toPrecision(3)));
	const over = margins.filter(([, db]) => db < 0);
	const near = margins.reduce<readonly [number, number] | null>((a, b) => (!a || b[1] < a[1] ? b : a), null);
	const row = (mark: LimitRow['mark'], words: string) => ({ channel, description, mark, words });
	if (over.length) {
		const [lo, hi] = [over[0][0], over[over.length - 1][0]];
		const cut = Math.max(...over.map(([, db]) => -db));
		return row('limiting', `Limit will be active ${lo < hi ? `from ${hz(lo)} to ${hz(hi)} Hz` : `at ${hz(lo)} Hz`}: it holds the drive down on ${over.length} line${over.length === 1 ? '' : 's'}, by up to ${cut.toFixed(1)} dB`);
	}
	return row('plain', near ? `Limit will not be active: ${near[1].toFixed(1)} dB under it at the nearest, ${hz(near[0])} Hz` : 'Limit will not be active');
}
