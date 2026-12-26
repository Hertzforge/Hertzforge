import { describe, expect, it } from 'vitest';
import { alignSeries, nearestLine, valueAt } from './align';
import { formatFixed, formatNumber, formatTick } from './format';
import { decadeStride, logRange, logTicks } from './logTicks';
import type { Series } from '$lib/protocol/types';

const s = (x: number[], y: number[]): Series => ({ name: 'n', role: 'measured', x: Float64Array.from(x), y: Float64Array.from(y) });

describe('log ticks', () => {
	it('are bounded and finite on degenerate input', () => {
		for (const [a, b] of [
			[0, 10],
			[-5, 5],
			[NaN, NaN],
			[10, 1],
			[1e-300, 1e300]
		]) {
			const t = logTicks(a, b);
			expect(t.length).toBeGreaterThan(0);
			expect(t.length).toBeLessThanOrEqual(120);
			expect(t.every((v) => Number.isFinite(v) && v > 0)).toBe(true);
		}
	});

	it('label a frequency band with 1, 2, 5', () => {
		expect(logTicks(20, 2000, [1, 2, 5])).toEqual([20, 50, 100, 200, 500, 1000, 2000]);
	});

	it('tick every other decade or fewer when a short axis spans many decades', () => {
		// A drive PSD over 1e-8 to 1e-3 in 110 px: 22 px a decade, too close for six labels.
		expect(decadeStride(22)).toBe(2);
		expect(decadeStride(30)).toBe(1);
		expect(decadeStride(7)).toBe(4);
		expect(logTicks(1e-8, 1e-3, [1], decadeStride(22))).toEqual([1e-8, 1e-6, 1e-4]);
		expect(logTicks(1e-8, 1e-3, [1])).toHaveLength(6);
	});

	it('snap ranges to decades', () => {
		expect(logRange(0.0021, 0.16)).toEqual([0.001, 1]);
	});
});

describe('alignment', () => {
	it('merges different x grids and leaves gaps', () => {
		const [x, a, b] = alignSeries([s([1, 2, 3], [10, 20, 30]), s([1, 3], [5, 7])], false, false);
		expect(Array.from(x)).toEqual([1, 2, 3]);
		expect(Array.from(a)).toEqual([10, 20, 30]);
		expect(Array.from(b)).toEqual([5, null, 7]);
	});

	it('drops values a log axis cannot show', () => {
		const [x, a] = alignSeries([s([0, 1, 2], [1, 0, 3])], true, true);
		expect(Array.from(x)).toEqual([1, 2]);
		expect(Array.from(a)).toEqual([null, 3]);
	});

	it('reads values along the drawn segment, in log-log space when the axes are log', () => {
		const spec = s([20, 80], [0.01, 0.04]);
		expect(valueAt(spec, 40, true, true)).toBeCloseTo(0.02, 10);
		expect(valueAt(spec, 50, false, false)).toBeCloseTo(0.025, 10);
		expect(valueAt(spec, 10, true, true)).toBeNull();
	});
});

describe('formatting', () => {
	it('keeps readouts compact and stable', () => {
		expect(formatNumber(0.041234)).toBe('0.04123');
		expect(formatNumber(1250)).toBe('1250');
		expect(formatFixed(6.1, 4)).toBe('6.100');
		expect(formatTick(1000)).toBe('1000');
		expect(formatTick(20000)).toBe('20,000');
		expect(formatTick(0.003)).toBe('0.003');
		expect(formatTick(1e-7)).toBe('1e-7');
	});

	it('writes a tick no reader has to count the zeros of, and never rounds one to another value', () => {
		expect([0.00001, 0.00002, 0.00005, 0.0001, 0.0005].map(formatTick)).toEqual(['1e-5', '2e-5', '5e-5', '0.0001', '0.0005']);
		// a linear axis' ticks: two a step apart never read the same
		expect([0.000025, 0.0000275].map(formatTick)).toEqual(['2.5e-5', '2.75e-5']);
		expect([-5e-5, 3e-5 + 1e-21, 1e6, 2.5e6, 0].map(formatTick)).toEqual(['-5e-5', '3e-5', '1e6', '2.5e6', '0']);
	});
});

describe('nearestLine', () => {
	// an FRF on 0.5 Hz lines, as Synthesize Modal FRFs makes them: 0, 0.5, ... 20 Hz
	const f = Array.from({ length: 41 }, (_, k) => k * 0.5);
	const frf = s(f, f.map((x) => 1 / (1 + (x - 10) ** 2)));

	it('rests the cursor on the computed line nearest the pointer', () => {
		expect(nearestLine(frf, 10.2, false)).toBe(10);
		expect(nearestLine(frf, 10.3, false)).toBe(10.5);
		expect(nearestLine(frf, 0.1, false)).toBe(0);
		expect(nearestLine(frf, 19.9, false)).toBe(20);
	});

	it('reads the value computed at that line, not one between two lines', () => {
		const at = nearestLine(frf, 10.2, false)!;
		expect(valueAt(frf, at, false, false)).toBe(1);
		// what the pointer's own x reads: between the 10 and 10.5 Hz values
		expect(valueAt(frf, 10.2, false, false)).toBeLessThan(1);
	});

	it('measures nearness as a log axis draws it', () => {
		const lines = s([1, 2, 3, 4], [1, 1, 1, 1]);
		// 1.45 Hz is nearer 1 Hz on a linear axis and nearer 2 Hz on a log one
		expect(nearestLine(lines, 1.45, false)).toBe(1);
		expect(nearestLine(lines, 1.45, true)).toBe(2);
	});

	it('passes over the 0 Hz line on a log axis', () => {
		expect(nearestLine(frf, 0.4, true)).toBe(0.5);
		expect(nearestLine(frf, 0.3, true)).toBeNull();
	});

	it('lets the cursor go free past half a spacing beyond either end', () => {
		expect(nearestLine(frf, -0.2, false)).toBe(0);
		expect(nearestLine(frf, -0.3, false)).toBeNull();
		expect(nearestLine(frf, 20.2, false)).toBe(20);
		expect(nearestLine(frf, 20.3, false)).toBeNull();
	});

	it('leaves alone a series not computed per line, and an empty one', () => {
		const binned: Series = { ...frf, shape: 'steps', edges: Float64Array.from([...f.map((x) => x - 0.25), 20.25]) };
		const law: Series = { ...frf, shape: 'law' };
		expect(nearestLine(binned, 10.2, false)).toBeNull();
		expect(nearestLine(law, 10.2, false)).toBeNull();
		expect(nearestLine(s([], []), 1, false)).toBeNull();
		expect(nearestLine(frf, NaN, false)).toBeNull();
		expect(nearestLine(s([3], [1]), 7, false)).toBe(3);
	});
});
