import { describe, expect, it } from 'vitest';
import type { Series, SpectrumView } from '$lib/protocol/types';
import { bandedView, hasBands } from './bandView';

const lines = Float64Array.from([10, 12, 14, 16]);
const edges = Float64Array.from([9, 11, 13, 15, 17]);
const centers = Float64Array.from([10.6, 14.2]);
const bandEdges = Float64Array.from([8.9, 12.6, 17.8]);
const density = (name: string, role: Series['role'], y: number[], banded: number[]): Series => ({
	name,
	role,
	x: lines,
	y: Float64Array.from(y),
	shape: 'steps',
	edges,
	octave: Float64Array.from(banded)
});

function run(extra: Series[] = []): SpectrumView {
	return {
		view: 'spectrum',
		title: 'Control',
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' },
		series: [density('Control', 'measured', [1, 9, 1, 1], [3, 1]), density('Reference', 'reference', [1, 1, 1, 1], [1, 1]), density('Abort high', 'abort', [4, 4, 4, 4], [4, 4]), ...extra],
		regions: [{ x0: 11, x1: 13, kind: 'over' }],
		octave: { per_octave: 6, x: centers, edges: bandEdges }
	};
}

describe('a run plot on octave bands', () => {
	it('draws every banded density on the view’s bands, flat across each', () => {
		const { view } = bandedView(run());
		for (const s of view.series.slice(0, 3)) {
			expect(s.x).toBe(centers);
			expect(s.edges).toBe(bandEdges);
			expect(s.shape).toBe('steps');
			expect(s.octave).toBeUndefined();
		}
		expect(Array.from(view.series[0].y)).toEqual([3, 1]);
		expect(Array.from(view.series[2].y)).toEqual([4, 4]);
	});

	it('draws the measured density again on its own lines, after the rest, following its banded self', () => {
		const { view, lines: added } = bandedView(run());
		expect(added).toBe(1);
		const faint = view.series[3];
		expect(faint).toMatchObject({ name: 'Control (lines)', role: 'measured', follows: 0, x: lines, edges });
		expect(Array.from(faint.y)).toEqual([1, 9, 1, 1]);
		// the past-abort marks stay the lines'
		expect(view.regions).toEqual([{ x0: 11, x1: 13, kind: 'over' }]);
	});

	it('leaves a curve that is not a density as it is, and a thinned one’s envelope off its bands', () => {
		const coherence: Series = { name: 'Coherence', role: 'other', x: lines, y: Float64Array.from([1, 1, 1, 1]) };
		const thinned: Series = { ...density('Control', 'measured', [1, 9, 1, 1], [3, 1]), y_min: Float64Array.from([0, 0, 0, 0]) };
		const v = run([coherence]);
		v.series[0] = thinned;
		const { view } = bandedView(v);
		expect(view.series[3]).toEqual(coherence);
		expect(view.series[0].y_min).toBeUndefined();
		// the lines drawn behind keep the envelope they were sent with
		expect(view.series[4].y_min).toBe(thinned.y_min);
	});

	it('is the view itself when the service sent no bands', () => {
		const v = run();
		delete v.octave;
		expect(hasBands(v)).toBe(false);
		expect(bandedView(v)).toEqual({ view: v, lines: 0 });
	});
});
