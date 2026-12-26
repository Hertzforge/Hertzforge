import { describe, expect, it } from 'vitest';
import type { ScatterView } from '$lib/protocol/types';
import { laidOut, leftOut, lineWithin, nearest } from './scatter';

function view(x: number[], y: number[]): ScatterView {
	return {
		view: 'scatter',
		title: 'Test Against Field',
		x: { label: 'Field RMS stress', unit: 'Pa', scale: 'log' },
		y: { label: 'Test RMS stress', unit: 'Pa', scale: 'log' },
		x_values: Float64Array.from(x),
		y_values: Float64Array.from(y),
		ids: Uint32Array.from(x, (_, i) => i + 1),
		point: 'Element',
		reads: { label: 'Test over field', unit: 'dB', values: new Float32Array(x.length) },
		lines: []
	};
}

describe('the range both axes take', () => {
	it('holds the smallest and largest of either axis', () => {
		// the smallest is on y and the largest on x, so a range from one axis alone would cut a point off
		const laid = laidOut(view([20, 5000], [3, 400]), true);
		expect(laid?.points).toEqual([0, 1]);
		const lo = laid?.lo ?? NaN;
		const hi = laid?.hi ?? NaN;
		expect(lo).toBeLessThan(3);
		expect(hi).toBeGreaterThan(5000);
		// clear by the same share of the span at each end, and no more than a tenth of it in all
		expect(3 / lo).toBeCloseTo(hi / 5000, 9);
		expect(Math.log(hi / lo) / Math.log(5000 / 3)).toBeCloseTo(1.1, 9);
	});

	it('has a width for a single value', () => {
		const laid = laidOut(view([10], [10]), true);
		expect([laid?.lo, laid?.hi]).toEqual([5, 20]);
	});

	it('leaves a point at zero off a log axis, says so, and draws it on a linear one', () => {
		const held = view([0, 10, 20], [5, 0, 30]);
		const log = laidOut(held, true);
		expect(log?.points).toEqual([2]);
		expect(leftOut(held, 1)).toBe('2 elements at zero on either axis have no place on a log axis and are not drawn.');
		expect(leftOut(held, 2)).toBe('1 element at zero on either axis has no place on a log axis and is not drawn.');
		const linear = laidOut(held, false);
		expect(linear?.points).toEqual([0, 1, 2]);
		expect(linear?.lo).toBe(0);
		expect(leftOut(held, 3)).toBeNull();
	});

	it('has none when no point has a place', () => {
		expect(laidOut(view([0, 0], [1, 2]), true)).toBeNull();
		expect(laidOut(view([], []), false)).toBeNull();
	});
});

describe('a line through the origin', () => {
	it('is cut where it leaves the square, above or below the diagonal', () => {
		expect(lineWithin(1, 1, 100)).toEqual({ x0: 1, y0: 1, x1: 100, y1: 100 });
		expect(lineWithin(2, 1, 100)).toEqual({ x0: 1, y0: 2, x1: 50, y1: 100 });
		expect(lineWithin(0.5, 1, 100)).toEqual({ x0: 2, y0: 1, x1: 100, y1: 50 });
		expect(lineWithin(2, 0, 100)).toEqual({ x0: 0, y0: 0, x1: 50, y1: 100 });
		expect(lineWithin(1000, 1, 100)).toBeNull();
	});
});

describe('the point under the pointer', () => {
	it('is the nearest within reach', () => {
		expect(nearest([10, 20, 24], [10, 10, 10], 23, 11, 12)).toBe(2);
		// a later point in reach but further away does not take its place
		expect(nearest([10, 20, 24], [10, 10, 10], 21, 11, 12)).toBe(1);
		expect(nearest([10, 20, 24], [10, 10, 10], 60, 10, 12)).toBeNull();
	});
});
