import { describe, expect, it } from 'vitest';
import { controlErrorView, errorOf } from './controlError';

const x = { label: 'Frequency', unit: 'Hz', scale: 'log' as const };
const ys = (v: ReturnType<typeof controlErrorView>, name: string) => Array.from(v.series.find((s) => s.name.startsWith(name))!.y);

describe('the example Control Error view', () => {
	it('draws the limited channel in the control\'s place where a limit holds, and names the stretch', () => {
		const v = controlErrorView({ x, points: [100, 102, 104, 200, 300], controls: [{ name: 'Control', db: [1, -5, -6, -7, 0] }], held: [{ channel: 3, description: 'Fixture', db: [NaN, 0.2, 0.1, 0, NaN] }], bounds: [{ at: () => [-3, 3, -6, 6] }] });
		expect(v.title).toBe('Control Error');
		expect(ys(v, 'Control')).toEqual([1, NaN, NaN, NaN, 0]);
		expect(ys(v, 'Active limit: Channel 3, Fixture')).toEqual([NaN, 0.2, 0.1, 0, NaN]);
		expect(ys(v, 'Target')).toEqual([0, 0, 0, 0, 0]);
		expect(ys(v, 'Alarm low')).toEqual([-3, -3, -3, -3, -3]);
		expect(v.regions).toEqual([{ x0: 101, x1: 250, kind: 'segment', status: 'info', label: 'Ch 3 Limit Active' }]);
	});

	it('draws no bounds where the test has none, and no region where no limit acts', () => {
		const v = controlErrorView({ x, points: [100, 200], controls: [{ name: 'Control', db: [1, 2] }] });
		expect(v.series.map((s) => s.name)).toEqual(['Control', 'Target']);
		expect(v.regions).toBeUndefined();
	});

	it('has no error where either side is not positive', () => {
		expect(errorOf(2, 1, 20)).toBeCloseTo(6.02, 2);
		expect(errorOf(0, 1, 20)).toBeNaN();
		expect(errorOf(1, NaN, 10)).toBeNaN();
	});
});
