/**
 * The Model Finder's plots, from the service's numbers: the plan as level against time, a finished
 * burst's spectrum beside its prediction and limit, and the frequency response at every level over
 * each other. Lines differ by dash as well as by color. Presentation only.
 */
import type { FinderBurstSpectra, FinderFrf, FinderLive, FinderMatrix, FinderPlan, FinderPrediction, FinderRun } from '$lib/protocol/modelFinder';
import type { Series, SpectrumView } from '$lib/protocol/types';
import type { SeriesOverride } from '$lib/viz/paneOptions';
import { curveLook } from '$lib/model/modelWords';
import { FINDER_PART_WORDS, shortLevel } from './finderWords';

const f64 = (v: ArrayLike<number>) => Float64Array.from(v);

/** The plan's response against time, dB against the highest test, with the climb's ceiling over it. */
export function planView(p: FinderPlan): { view: SpectrumView; styles: SeriesOverride[]; y: [number, number] } | null {
	if (!p.rows.length) return null;
	const x: number[] = [];
	const y: number[] = [];
	const last = p.rows[p.rows.length - 1];
	const end = last.start_s + last.time_s;
	for (const r of p.rows) {
		// a hair after the row before ends: two values at one time would draw a slope for a step
		x.push(r.start_s + end * 1e-6, r.start_s + r.time_s);
		y.push(r.response_db, r.response_db);
	}
	const low = Math.min(...y);
	const top = Math.max(0, p.ceiling_db) + 3;
	return {
		view: {
			view: 'spectrum',
			title: 'Level Against Time',
			x: { label: 'Time Driven', unit: 's', scale: 'linear' },
			y: { label: 'Response', unit: 'dB', scale: 'linear' },
			series: [
				{ name: 'Planned level', role: 'measured', x: f64(x), y: f64(y) },
				{ name: 'Ceiling', role: 'reference', x: f64([0, end]), y: f64([p.ceiling_db, p.ceiling_db]) },
				{ name: 'Highest test', role: 'reference', x: f64([0, end]), y: f64([0, 0]) }
			],
			// the region the climb never enters
			bands: [{ kind: 'over', x: [0, end], lower: [p.ceiling_db, p.ceiling_db], upper: null }]
		},
		styles: [
			{ color: '#3d8fd1', width: 2, dash: [], dashName: 'solid' },
			{ color: '#d98a00', width: 2, dash: [8, 4], dashName: 'dashed' },
			{ color: '#8290a0', width: 1.4, dash: [2, 3], dashName: 'dotted' }
		],
		y: [low - 4, top]
	};
}

export const BURST_LOOKS: Record<'measured' | 'predicted' | 'limit' | 'asked', SeriesOverride> = {
	measured: { color: '#3d8fd1', width: 2, dash: [], dashName: 'solid' },
	predicted: { color: '#d98a00', width: 2, dash: [8, 4], dashName: 'dashed' },
	limit: { color: '#d0602a', width: 1.6, dash: [2, 3], dashName: 'dotted' },
	asked: { color: '#8290a0', width: 1.4, dash: [9, 3, 2, 3], dashName: 'dash-dot' }
};

type Lines = Record<keyof typeof BURST_LOOKS, number[] | null>;

/** What was measured solid, what was predicted dashed, the limit dotted, what was asked for dash-dot; a line that is not there is left out. */
function against(b: Lines & { frequency_hz: number[]; unit: string }, title: string, pane: string): { view: SpectrumView; styles: SeriesOverride[] } {
	const x = f64(b.frequency_hz);
	const NAMES = [['measured', 'Measured'], ['predicted', 'Predicted'], ['asked', 'Asked For'], ['limit', 'Limit']] as const;
	const shown = NAMES.filter(([k]) => b[k] !== null);
	return {
		view: {
			view: 'spectrum',
			title,
			pane,
			x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
			y: { label: 'PSD', unit: b.unit, scale: 'log' },
			series: shown.map(([k, name]) => ({ name, role: k === 'measured' ? 'measured' : 'reference', x, y: f64(b[k] as number[]) }))
		},
		styles: shown.map(([k]) => BURST_LOOKS[k])
	};
}

/** One finished burst at one gauge. */
export const burstView = (b: FinderBurstSpectra, label: string) => against(b, `Burst ${b.burst} at ${label}`, 'Burst Against Its Prediction');

/** The running response at one gauge against its limit, or null when nothing plays. */
export const liveView = (l: FinderLive, label: string) => (l.what === 'nothing' ? null : against(l, `Running Response at ${label}`, 'Playing Now'));

export type FrfShown = 'magnitude' | 'phase' | 'coherence' | 'singular';
export const FRF_SHOWN: { id: FrfShown; label: string }[] = [
	{ id: 'magnitude', label: 'Magnitude' },
	{ id: 'phase', label: 'Phase' },
	{ id: 'coherence', label: 'Coherence' },
	{ id: 'singular', label: 'Singular Values' }
];

/** What the frequency response is compared over: the levels of the climb, or the surveys, which are all at one level. */
export type FrfOver = 'levels' | 'surveys';

/** The frequency response at every level measured, or at every survey, one line style to each. */
export function frfView(f: FinderFrf, what: FrfShown, over: FrfOver = 'levels'): { view: SpectrumView; styles: SeriesOverride[] } {
	const x = f64(f.frequency_hz);
	const series: Series[] = [];
	const styles: SeriesOverride[] = [];
	const curves = over === 'levels' ? f.levels.map((l) => ({ ...l, name: l.level_db === null ? `Level ${l.level}, Survey` : `Level ${l.level}, ${shortLevel(l.level_db)}` })) : [...f.levels.slice(0, 1).map((l) => ({ ...l, name: FINDER_PART_WORDS.opening_survey_1 })), ...f.surveys.map((s) => ({ ...s, name: FINDER_PART_WORDS[s.part] }))];
	curves.forEach((l, i) => {
		const lists = what === 'magnitude' ? [l.magnitude] : what === 'phase' ? [l.phase_deg] : what === 'coherence' ? [l.coherence] : l.singular_values;
		lists.forEach((y, k) => {
			// the legend names a curve once: its other singular values share its line style
			series.push({ name: k ? `${l.name}, value ${k + 1}` : l.name, role: 'measured', x, y: f64(y) });
			styles.push(curveLook(i));
		});
	});
	const y = { magnitude: { label: 'Magnitude', unit: f.unit, scale: 'log' }, phase: { label: 'Phase', unit: 'deg', scale: 'linear' }, coherence: { label: 'Multiple Coherence', unit: '', scale: 'linear' }, singular: { label: 'Singular Values', unit: '', scale: 'log' } } as const;
	return { view: { view: 'spectrum', title: `Frequency Response, ${FRF_SHOWN.find((s) => s.id === what)?.label}`, pane: over === 'levels' ? 'Frequency Response by Level' : 'Frequency Response by Survey', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: y[what], series }, styles };
}

// --- what each gauge is to see ------------------------------------------------------------

/** The plan's control response by gauge and level: a row for each control, a column for each level. The surveys, all at one level, are one column. */
export function controlTable(p: FinderPlan): { levels: string[]; rows: { channel: number; label: string; unit: string; rms: (number | null)[] }[] } {
	const at = new Map<string, FinderPlan['rows'][number]>();
	for (const r of p.rows) {
		const level = r.level_db === null ? 'Surveys' : shortLevel(r.level_db);
		if (r.control_rms.length && !at.has(level)) at.set(level, r);
	}
	const columns = [...at.values()];
	return {
		levels: [...at.keys()],
		rows: p.gauges.filter((g) => g.role === 'control').map((g) => ({ channel: g.channel, label: g.label, unit: g.unit, rms: columns.map((r) => r.control_rms.find((c) => c.channel === g.channel)?.rms ?? null) }))
	};
}

// --- what each level is expected to take ---------------------------------------------------

export interface AheadRow {
	level_db: number;
	/** What became of it so far. */
	now: 'playing' | 'next' | 'played' | 'not_reached' | 'to_come' | 'not_played';
	p: FinderPrediction;
}

/** The levels that have a prediction, in the plan's order; none before the second opening survey. */
export function aheadRows(r: Pick<FinderRun, 'plan' | 'bursts' | 'state'> & Partial<Pick<FinderRun, 'playing' | 'next'>>): AheadRow[] {
	return r.plan.rows.flatMap((x) => {
		if (!x.predicted || x.level_db === null) return [];
		const tried = r.bursts.filter((b) => b.asked_db === x.level_db && b.outcome.what !== 'refused');
		const at = r.state !== 'running' ? null : r.playing?.asked_db === x.level_db ? 'playing' : !r.playing && r.next?.asked_db === x.level_db ? 'next' : null;
		const now = at ?? (tried.some((b) => b.outcome.what === 'completed') ? 'played' : tried.length ? 'not_reached' : r.state === 'finished' ? 'not_played' : 'to_come');
		return [{ level_db: x.level_db, now, p: x.predicted }];
	});
}

/** A frequency's place across a log axis over `band`, percent. */
export function hzPlace(hz: number, [low, high]: readonly [number, number]): number {
	const f = Math.max(low, Math.min(high, hz));
	return Number(((100 * Math.log(f / low)) / Math.log(high / low)).toFixed(3));
}

/** The frequencies marked under a small log axis: a few round ones, none against an end. */
export function hzTicks(band: readonly [number, number]): number[] {
	for (const steps of [[1, 2, 5], [1, 1.5, 2, 3, 5, 7]]) {
		const all = [1, 10, 100, 1000, 10000].flatMap((d) => steps.map((k) => k * d)).filter((f) => hzPlace(f, band) > 3 && hzPlace(f, band) < 97);
		if (all.length >= 2) return all;
	}
	// a band narrower still: three even steps, rounded
	const [low, high] = band;
	return [...new Set([0.2, 0.5, 0.8].map((t) => Number((low * (high / low) ** t).toPrecision(2))))];
}

// --- every pair at once --------------------------------------------------------------------

/** The levels a matrix is asked for: all, or the survey and the highest (fewer levels, more points). */
export function matrixLevels(known: { level: number; level_db: number | null }[], all: boolean): number[] {
	if (all || known.length <= 2) return known.map((l) => l.level);
	const top = known.slice(1).reduce((a, b) => ((b.level_db ?? -Infinity) >= (a.level_db ?? -Infinity) ? b : a));
	return [known[0].level, top.level];
}

export interface MatrixRow {
	low: number;
	high: number;
	/** Where each decade line is, 0 at the top and 60 at the bottom. */
	decades: number[];
	/** `cells[drive][level]`, a path on a 100 by 60 box. */
	cells: string[][];
}

/** The small plots of `model_finder.frf_matrix`: one log scale to a gauge, a line style to a level. */
export function matrixCells(m: FinderMatrix): { rows: MatrixRow[]; ticks: { hz: number; x: number }[]; looks: { level: number; level_db: number | null; look: ReturnType<typeof curveLook> }[] } {
	const band: [number, number] = [m.frequency_hz[0], m.frequency_hz[m.frequency_hz.length - 1]];
	const xs = m.frequency_hz.map((f) => hzPlace(f, band));
	const rows = m.gauges.map((_, g): MatrixRow => {
		const values = m.levels.flatMap((l) => l.magnitude[g].flat()).filter((v) => v > 0 && Number.isFinite(v));
		const high = values.length ? Math.max(...values) : 1;
		// four decades are enough to see an anti-resonance without flattening the peaks
		const low = Math.max(values.length ? Math.min(...values) : 0.1, high * 1e-4);
		const span = Math.log10(high / low) || 1;
		const y = (v: number) => Number((2 + 56 * (Math.log10(high / Math.max(v, low)) / span)).toFixed(2));
		const decades: number[] = [];
		for (let d = Math.ceil(Math.log10(low)); d <= Math.floor(Math.log10(high)); d++) decades.push(y(10 ** d));
		return { low, high, decades, cells: m.drives.map((_, d) => m.levels.map((l) => l.magnitude[g][d].map((v, i) => `${i ? 'L' : 'M'}${xs[i]} ${y(v)}`).join(''))) };
	});
	return { rows, ticks: hzTicks(band).map((hz) => ({ hz, x: hzPlace(hz, band) })), looks: m.levels.map((l, i) => ({ level: l.level, level_db: l.level_db, look: curveLook(i) })) };
}
