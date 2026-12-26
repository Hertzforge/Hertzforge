/**
 * The coherence and phase of every pair of a matrix open as a map, a row to a pair: 66 curves
 * overlaid are a black block. The views are as `ops_specify_mimo.matrix_views` sends them.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { HeatmapView, Series, SpectrumView, View } from '$lib/protocol/types';
import { ALL, chosenCurves, MAP, pairMap, pairsOf, withoutTwice } from './pairs';
import PairPane from './PairPane.svelte';
import ViewRenderer from './ViewRenderer.svelte';

const channels = Array.from({ length: 12 }, (_, i) => `${i + 1}X+`);
const names = channels.flatMap((a, i) => channels.slice(i + 1).map((b) => `${a} and ${b}`));
const curves = (label: string, unit: string | null, series: Series[]): SpectrumView => ({ view: 'spectrum', title: `Reference: ${label.toLowerCase()}`, x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label, unit, scale: 'linear' }, series });
const phase = curves('Phase', '°', names.map((name, k) => ({ name, role: 'reference', x: Float64Array.of(10, 20, 30), y: Float64Array.of(k, -k, 170) })));
const coherence = curves('Coherence', null, names.map((name) => ({ name, role: 'reference', x: Float64Array.of(10, 20, 30), y: Float64Array.of(0, 0.5, 1) })));

describe('the pairs of a matrix', () => {
	it('is known by its curves, and a level or a single pair is not', () => {
		expect(names).toHaveLength(66);
		expect([pairsOf(phase), pairsOf(coherence)]).toEqual(['phase', 'coherence']);
		expect(pairsOf(curves('Level', 'g²/Hz', phase.series))).toBeNull();
		expect(pairsOf({ ...phase, series: phase.series.slice(0, 1) })).toBeNull();
		expect(pairsOf(curves('Phase', '°', [{ ...phase.series[0], name: 'H11' }, { ...phase.series[1], name: 'H12' }]))).toBeNull();
	});

	it('opens as the map, with its scale in numbers and a pair picker, and no curve drawn', () => {
		const { body } = render(ViewRenderer, { props: { view: phase } });
		expect(body).toContain('data-testid="coherence-map"');
		expect(body).toContain('data-rows="66"');
		for (const mark of ['-180°', '-90°', '0°', '90°', '180°', 'hatched: negative']) expect(body).toContain(mark);
		expect(body.match(/<option/g)).toHaveLength(68);
		expect(body).not.toContain('data-testid="spectrum-area"');
		expect(render(ViewRenderer, { props: { view: coherence } }).body).toContain('0.25');
	});

	it('shows the curve of the pair picked, and says how many are drawn when all are asked for', () => {
		expect(chosenCurves(phase, MAP)).toBeNull();
		expect(chosenCurves(phase, '3')!.series.map((s) => s.name)).toEqual(['1X+ and 5X+']);
		expect(chosenCurves(phase, '99')).toBeNull();
		expect(chosenCurves(phase, ALL)!.series).toHaveLength(66);
		expect(render(PairPane, { props: { view: phase, choice: '3' } }).body).toContain('1 of 66 pairs.');
		expect(render(PairPane, { props: { view: phase, choice: ALL } }).body).toContain('66 curves are drawn, one over another.');
	});

	it('breaks a picked phase where it passes 180 degrees', () => {
		const one = curves('Phase', '°', [{ ...phase.series[0], y: Float64Array.of(170, -170, -160) }, phase.series[1]]);
		expect(chosenCurves(one, '0')!.series.map((s) => Array.from(s.y))).toEqual([[170, 180], [-180, -170, -160]]);
	});

	it('leaves a line one pair has no value at blank in its row alone', () => {
		const map = pairMap(curves('Phase', '°', [{ ...phase.series[1], x: Float64Array.of(10, 30), y: Float64Array.of(1, 2) }, phase.series[2]]));
		expect(Array.from(map.x_values)).toEqual([10, 20, 30]);
		expect(Array.from(map.values)).toEqual([1, Number.NaN, 2, 2, -2, 170]);
	});

	it('does not draw the coherence map a second time beside its curves', () => {
		const map: HeatmapView = { ...pairMap(coherence), title: 'Reference: coherence of every pair' };
		const errors = { ...map, row_bands: [{ alarm_db: [3, 3], abort_db: [6, 6] }] } as HeatmapView;
		expect(withoutTwice([coherence, phase, map] as View[])).toEqual([coherence, phase]);
		expect(withoutTwice([phase, map, errors] as View[])).toEqual([phase, map, errors]);
	});
});
