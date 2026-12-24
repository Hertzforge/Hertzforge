/**
 * The Model Finder's plots, from the service's numbers: the plan as level against time, a finished
 * burst's spectrum beside its prediction and limit, and the frequency response at every level over
 * each other. Lines differ by dash as well as by color. Presentation only.
 */
import type { FinderBurstSpectra, FinderFrf, FinderLive, FinderPlan } from '$lib/protocol/modelFinder';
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
	const curves = over === 'levels' ? f.levels.map((l) => ({ ...l, name: shortLevel(l.level_db) })) : [...f.levels.slice(0, 1).map((l) => ({ ...l, name: FINDER_PART_WORDS.opening_survey_1 })), ...f.surveys.map((s) => ({ ...s, name: FINDER_PART_WORDS[s.part] }))];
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
