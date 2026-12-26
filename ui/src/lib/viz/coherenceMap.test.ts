/**
 * A coherence map draws each line across its own bin, on a linear or log frequency axis, as the
 * report's coherence figure and a density's steps do: the cell under the pointer is the line whose
 * bin holds it, and a log axis leaves out the line at zero, whose bin it cannot draw. The edges are
 * the service's (`edges` on the view), as it sends them for lines 0, 0.5, 1, 1.5 and 2 Hz.
 */
import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import type { HeatmapView } from '$lib/protocol/types';
import { binEdges, drawnLines, frequencyAt, lineAt, place } from './coherenceMap';
import CoherenceMapPane from './CoherenceMapPane.svelte';

describe('a coherence map', () => {
	const edges = [-0.25, 0.25, 0.75, 1.25, 1.75, 2.25];

	it('leaves out the line at zero on a log axis, and draws it on a linear one', () => {
		expect(drawnLines(edges, false)).toEqual({ first: 0, last: 4 });
		expect(drawnLines(edges, true)).toEqual({ first: 1, last: 4 });
		expect(drawnLines([-0.25, 0.25], true)).toBeNull();
	});

	it('draws nothing without edges, as a single line comes', () => {
		expect(drawnLines([], false)).toBeNull();
		expect(drawnLines([], true)).toBeNull();
	});

	it('places a frequency the same way both ways, linear and log', () => {
		for (const log of [false, true]) {
			for (const f of [0.3, 1, 2.2]) {
				const px = place(f, 0.25, 2.25, log, 600);
				expect(frequencyAt(px, 0.25, 2.25, log, 600)).toBeCloseTo(f, 12);
			}
		}
		// a decade takes the same width wherever it is on a log axis
		expect(place(10, 1, 100, true, 200)).toBeCloseTo(100, 12);
		expect(place(50.5, 1, 100, false, 198)).toBeCloseTo(99, 12);
	});

	it('reads the line whose bin holds the frequency, at its edges too', () => {
		expect(lineAt(0.26, edges)).toBe(1);
		expect(lineAt(0.75, edges)).toBe(2);
		expect(lineAt(2.25, edges)).toBe(4);
		expect(lineAt(-0.3, edges)).toBeNull();
		expect(lineAt(2.3, edges)).toBeNull();
		expect(lineAt(Number.NaN, edges)).toBeNull();
	});

	/** The coherence of a pair of channels, as a reference matrix's map comes: with no bin edges. */
	const matrix = (x: number[]): HeatmapView => ({
		view: 'heatmap', title: 'Coherence', rows: { label: 'Pair', ticks: ['1Z+ / 2Z+'] }, x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		x_values: Float64Array.from(x), values: Float32Array.from(x, () => 0.6), value: { label: 'Coherence', unit: null }, row_bands: []
	});

	it('is drawn where the view says only where its lines are, each line reaching halfway to the next', () => {
		expect([...binEdges(matrix([100, 102, 106]))]).toEqual([99, 101, 104, 108]);
		expect([...binEdges({ ...matrix([1, 2]), edges: Float64Array.of(0, 1.6, 2) })]).toEqual([0, 1.6, 2]);
		const html = render(CoherenceMapPane as never, { props: { view: matrix([100, 102, 106]) } as never }).body;
		expect(html).toContain('data-testid="coherence-map-canvas"');
		expect(html).not.toContain('above zero frequency');
	});

	it('says that one line alone has no width to draw, and does not send the reader to another axis', () => {
		const html = render(CoherenceMapPane as never, { props: { view: matrix([100]) } as never }).body;
		expect(html).toContain('one line alone');
		expect(html).not.toContain('Choose Lin');
	});
});
