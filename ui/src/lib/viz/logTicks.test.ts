import { describe, expect, it } from 'vitest';
import { oneX, openingFoot } from './axes';
import { atLeastTwo, linearTicks, logTicks } from './logTicks';

describe('the labels of a linear axis', () => {
	it('are at the step its pixels have room for', () => {
		expect(linearTicks(-1, 1, 0.5)).toEqual([-1, -0.5, 0, 0.5, 1]);
	});
	it('are at least two, of a low plot about zero too', () => {
		for (const [low, high, step] of [[-7, 7, 10], [-0.4, 0.4, 0.5], [-15, 20, 50], [0.3, 0.9, 1]] as const) {
			const ticks = linearTicks(low, high, step);
			expect(ticks.length).toBeGreaterThanOrEqual(2);
			expect(ticks.every((v) => v >= low - 1e-9 && v <= high + 1e-9)).toBe(true);
		}
	});
});

describe('the labels of a log axis', () => {
	it('has at least two over any span, however short', () => {
		for (const [low, high] of [[100, 180], [51.8, 52.6], [34.8, 78.3], [21, 48]] as const) {
			const ticks = atLeastTwo(logTicks(low, high, [1]), low, high, 260);
			expect(ticks.length, `${low} to ${high}`).toBeGreaterThanOrEqual(2);
			expect(ticks.every((t) => t >= low * 0.999 && t <= high * 1.001)).toBe(true);
		}
	});

	it('leaves an axis that has them alone', () => {
		const ticks = logTicks(10, 1000, [1]);
		expect(atLeastTwo(ticks, 10, 1000, 260)).toBe(ticks);
	});
});

describe('a plot at one frequency', () => {
	it('is known for one through rounding, and a narrow sweep is not', () => {
		expect(oneX([96.9976, 96.9978])).toBe(96.9976);
		expect(oneX([242.5])).toBe(242.5);
		expect(oneX([402.3, 409.7])).toBeNull();
		expect(oneX([])).toBeNull();
	});
});

describe('where a log axis opens', () => {
	const band = Array.from({ length: 200 }, (_, i) => 1e-3 * (1 + (i % 7)));

	it('leaves the few points far under a curve below the axis', () => {
		expect(openingFoot([[1e-10, ...band]], [])).toBe(1e-3);
	});

	it('shows all of a curve that has no such points', () => {
		expect(openingFoot([band], [])).toBeNull();
	});

	it('opens on the band a record is in, not on the levels outside it', () => {
		const outside = Array.from({ length: 60 }, () => 1e-9);
		expect(openingFoot([[...outside, ...band]], [])).toBeGreaterThan(1e-7);
	});

	it('keeps a reference or a limit in view whole', () => {
		expect(openingFoot([[1e-10, ...band]], [[1e-11, 1e-2]])).toBeNull();
	});

	it('leaves the levels outside its band under the axis for a measured floor given as the reference', () => {
		const outside = Array.from({ length: 60 }, () => 1e-14);
		expect(openingFoot([[...outside, ...band]], [[...outside, ...band]])).toBeGreaterThan(1e-7);
	});

	it('opens on no more than six decades of a curve that falls away', () => {
		// a level that is met at once and then falls slowly: its middle is near its foot
		const falling = Array.from({ length: 100 }, (_, i) => (i ? 10 ** (-7 - i / 100) : 1));
		expect(openingFoot([falling], [])).toBeCloseTo(1e-6, 12);
	});
});
