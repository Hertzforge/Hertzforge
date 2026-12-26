/**
 * The coherence and the phase of every pair of a matrix's channels, as the service sends them: a
 * curve a pair, named "one and other". Twelve channels make 66 pairs, which overlaid are a black
 * block, so they open as a map, a row to a pair, and a pair picked shows its curve.
 */
import type { HeatmapView, SpectrumView, View } from '$lib/protocol/types';
import { wrapped } from './specMatrix';

/** Which quantity of pairs a spectrum draws; null for one that is of no pairs, or of a single one, which is its own curve. */
export function pairsOf(view: View): 'coherence' | 'phase' | null {
	if (view.view !== 'spectrum' || view.series.length < 2 || !view.series.every((s) => s.name.includes(' and '))) return null;
	return view.y.label === 'Coherence' ? 'coherence' : view.y.label === 'Phase' ? 'phase' : null;
}

/** The pairs' curves as rows of a map, on every line any of them has: a line a pair has no value at is left blank in its row. */
export function pairMap(view: SpectrumView): HeatmapView {
	const lines = Float64Array.from(new Set(view.series.flatMap((s) => Array.from(s.x)))).sort();
	const at = new Map(Array.from(lines, (f, i) => [f, i]));
	const values = new Float32Array(view.series.length * lines.length).fill(Number.NaN);
	view.series.forEach((s, r) => {
		for (let k = 0; k < s.x.length; k++) values[r * lines.length + at.get(Number(s.x[k]))!] = Number(s.y[k]);
	});
	return { view: 'heatmap', title: view.title, rows: { label: 'Pair', ticks: view.series.map((s) => s.name) }, x: view.x, x_values: lines, values, value: { label: view.y.label, unit: view.y.unit }, row_bands: [] };
}

/** The views without a map whose rows are the pairs of curves beside it: those curves open as that map themselves. */
export function withoutTwice(views: View[]): View[] {
	const same = (map: HeatmapView, of: View) => pairsOf(of) !== null && of.view === 'spectrum' && of.y.label === map.value.label && of.series.length === map.rows.ticks.length && of.series.every((s, i) => s.name === map.rows.ticks[i]);
	return views.filter((v) => !(v.view === 'heatmap' && !v.row_bands.length && views.some((of) => same(v, of))));
}

/** What is drawn for a choice of the picker: the map, one pair's curve, or all of them. */
export const MAP = 'map';
export const ALL = 'all';
export function chosenCurves(view: SpectrumView, choice: string): SpectrumView | null {
	if (choice === MAP) return null;
	if (choice === ALL) return view;
	const series = view.series[Number(choice)];
	if (!series) return null;
	// a phase that passes 180 degrees comes in again at the other edge, and does not cross the plot
	const drawn = pairsOf(view) === 'phase' ? wrapped(series.x, series.y).runs.map((run) => ({ ...series, x: Float64Array.from(run, (p) => p[0]), y: Float64Array.from(run, (p) => p[1]) })) : [series];
	return { ...view, title: `${view.title}, ${series.name}`, series: drawn };
}
