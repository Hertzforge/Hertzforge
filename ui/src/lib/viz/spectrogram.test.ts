import { describe, expect, it } from 'vitest';
import type { SpectrogramView } from '$lib/protocol/types';
import { acrossOf, columnAt, fractionOf, hzAt, levelFraction, levelScale, mapPixels, pixelColumns, pixelLevel, rowAt, SURFACE, surfaceMesh, waterfallRows } from './spectrogram';

/** Rows a second apart to 10 s, a 2 g tone at 100 Hz until 5 s and at 400 Hz after, over 0.001 g. */
function view(over: Partial<SpectrogramView> = {}): SpectrogramView {
	const edges = Float64Array.from({ length: 101 }, (_, i) => 5 + i * 10);
	const times = Float64Array.from({ length: 10 }, (_, i) => i + 0.5);
	const values = new Float32Array(1000).fill(0.001);
	times.forEach((t, r) => (values[r * 100 + columnAt(edges, t < 5 ? 100 : 400)] = 2));
	return { view: 'spectrogram', title: 'Channel 1', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, edges, times, row_s: 1, span_s: 20, end_s: 10, values, value: { label: 'Amplitude', unit: 'g' }, ...over };
}

/** Every frequency of the view. */
const whole = { low: 5, high: 1005, log: false };

describe('the live spectrogram', () => {
	it('places a frequency in its column and reads it back', () => {
		const v = view();
		expect([columnAt(v.edges, 4), columnAt(v.edges, 5), columnAt(v.edges, 100), columnAt(v.edges, 1005), columnAt(v.edges, 1006)]).toEqual([-1, 0, 9, 99, -1]);
		for (const log of [true, false]) {
			const a = acrossOf(v, log, [20, 500]);
			expect(hzAt(fractionOf(123, a), a)).toBeCloseTo(123, 9);
		}
		expect(acrossOf(view({ x_home: [20, 200] }), true, null)).toMatchObject({ low: 20, high: 200 });
	});

	it('steps over no line, however few pixels there are', () => {
		const v = view();
		const cols = pixelColumns(v.edges, acrossOf(v, true, null), 7);
		expect(Math.max(...Array.from({ length: 7 }, (_, x) => pixelLevel(v, 0, cols, x)))).toBe(2);
	});

	it('finds the row a time ago, and none before the run or in a gap', () => {
		const v = view();
		expect(rowAt(v, 0)).toBe(9);
		expect(rowAt(v, 9.5)).toBe(0);
		expect(rowAt(v, 15)).toBe(-1);
		const gap = view({ times: Float64Array.from([0.5, 1.5, 2.5, 6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5]), end_s: 13 });
		expect(rowAt(gap, 13 - 4.5)).toBe(-1);
	});

	it('scales from the largest level down to the noise, on half decades', () => {
		const s = levelScale(view(), true, null, whole);
		expect(s.high).toBeCloseTo(10 ** 0.5, 9);
		expect(s.low).toBeCloseTo(0.001, 9);
		// a slightly larger level leaves the colors as they were
		const louder = view();
		louder.values[3] = 2.4;
		expect(levelScale(louder, true, null, whole)).toEqual(s);
		expect(levelScale(view(), true, [0.01, 1], whole)).toEqual({ low: 0.01, high: 1, log: true });
		// what lies past the frequencies on screen has no say
		const noisy = view();
		noisy.times.forEach((_, r) => noisy.values.fill(1e-9, r * 100 + 50, r * 100 + 100));
		expect(levelScale(noisy, true, null, { low: 5, high: 505, log: false })).toEqual(s);
		expect([levelFraction(0, s), levelFraction(99, s), levelFraction(NaN, s)]).toEqual([0, 1, NaN]);
	});

	it('draws the newest time at the bottom and nothing before the run', () => {
		const v = view();
		const [w, h] = [100, 40];
		const px = new Uint8ClampedArray(w * h * 4);
		const a = acrossOf(v, false, null);
		mapPixels(v, a, levelScale(v, true, null, whole), w, h, px);
		const at = (hz: number, ago: number) => {
			const i = (Math.floor((1 - ago / 20) * h - 0.01) * w + Math.floor(fractionOf(hz, a) * w)) * 4;
			return Array.from(px.subarray(i, i + 4));
		};
		expect(at(400, 1)[0]).toBeGreaterThan(150);
		expect(at(400, 8)[0]).toBeLessThan(90);
		expect(at(100, 8)[0]).toBeGreaterThan(150);
		expect(at(100, 15)[3]).toBe(0);
	});

	it('keeps the same traces as time comes in', () => {
		const times = (from: number) => Float64Array.from({ length: 10 }, (_, i) => from + i);
		const shown = (from: number) => {
			const v = view({ times: times(from), end_s: from + 10 });
			return waterfallRows(v, 5).map((r) => v.times[r]);
		};
		const [a, b] = [shown(8), shown(9)];
		expect(a.length).toBeGreaterThan(1);
		expect(b.filter((t) => t < 18)).toEqual(a.filter((t) => t >= 9));
	});

	it('stands the newest row at the front of the 3-D view, as high as its level', () => {
		const v = view();
		const a = acrossOf(v, false, null);
		const m = surfaceMesh(v, a, levelScale(v, true, null, whole));
		const at = (r: number, hz: number) => r * m.columns + columnAt(v.edges, hz);
		expect(m.positions[3 * at(9, 400) + 1]).toBeLessThan(m.positions[3 * at(0, 400) + 1]);
		expect(m.positions[3 * at(9, 400) + 2]).toBeGreaterThan(SURFACE.z * 0.9);
		expect(m.positions[3 * at(9, 100) + 2]).toBeCloseTo(0, 6);
		expect(m.levels[at(9, 400)]).toBe(2);
		expect(m.index.length).toBe(9 * (m.columns - 1) * 6);
	});

	it('leaves a gap in the samples open in the 3-D view', () => {
		const v = view({ times: Float64Array.from([0.5, 1.5, 2.5, 6.5, 7.5, 8.5, 9.5, 10.5, 11.5, 12.5]), end_s: 13 });
		const m = surfaceMesh(v, acrossOf(v, false, null), levelScale(v, true, null, whole));
		expect(m.index.length).toBe(8 * (m.columns - 1) * 6);
	});
});
