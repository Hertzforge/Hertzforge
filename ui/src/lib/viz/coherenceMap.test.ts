/**
 * A coherence map draws each line across its own bin, on a linear or log frequency axis, as the
 * report's coherence figure and a density's steps do: the cell under the pointer is the line whose
 * bin holds it, and a log axis leaves out the line at zero, whose bin it cannot draw.
 */
import { describe, expect, it } from 'vitest';
import { binEdges, drawnLines, frequencyAt, lineAt, place } from './coherenceMap';

describe('a coherence map', () => {
	const lines = [0, 0.5, 1, 1.5, 2];

	it('draws each line across its own bin, halfway to its neighbors', () => {
		expect(Array.from(binEdges(lines))).toEqual([-0.25, 0.25, 0.75, 1.25, 1.75, 2.25]);
		expect(Array.from(binEdges([10]))).toEqual([9.5, 10.5]);
		expect(binEdges([]).length).toBe(1);
	});

	it('leaves out the line at zero on a log axis, and draws it on a linear one', () => {
		const edges = binEdges(lines);
		expect(drawnLines(edges, false)).toEqual({ first: 0, last: 4 });
		expect(drawnLines(edges, true)).toEqual({ first: 1, last: 4 });
		expect(drawnLines(binEdges([0]), true)).toBeNull();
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
		const edges = binEdges(lines);
		expect(lineAt(0.26, edges)).toBe(1);
		expect(lineAt(0.75, edges)).toBe(2);
		expect(lineAt(2.25, edges)).toBe(4);
		expect(lineAt(-0.3, edges)).toBeNull();
		expect(lineAt(2.3, edges)).toBeNull();
		expect(lineAt(Number.NaN, edges)).toBeNull();
	});
});
