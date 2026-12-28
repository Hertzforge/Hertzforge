import { describe, expect, it } from 'vitest';
import { along, bandEdges, keptRange, labeledEdges, niceStep, niceTicks, rangedColumns, snappedRange, type Point } from './axes';
import { logRange } from './logTicks';

describe('the y range of a plot with alarm and abort bands', () => {
	const bands = [
		{ kind: 'warning' as const, x: [10, 100, 1000], lower: [0.5, 0.5, 0.5], upper: [2, 2, 2] },
		{ kind: 'over' as const, x: [10, 100, 1000], lower: [4, 4, 40], upper: null },
		{ kind: 'under' as const, x: [10, 100, 1000], lower: null, upper: [0.25, 0.25, null] }
	];
	it('takes in the edges of its bands, so a limit the legend names is on the plot', () => {
		expect(bandEdges(bands).flat().filter((v) => v !== null).sort((a, b) => (a as number) - (b as number))).toEqual([0.25, 0.25, 0.5, 0.5, 0.5, 2, 2, 2, 4, 4, 40]);
		expect(bandEdges(undefined)).toEqual([]);
	});
	it('takes in only the part of them the plot opens on', () => {
		expect(bandEdges(bands, [10, 100]).flat()).not.toContain(40);
	});
});

describe('the x range a rebuilt plot opens on', () => {
	const shown = { min: 1, max: 10 };
	it("is the data's own while nobody has zoomed, whatever the plot before it showed", () => {
		// an empty first frame, or an earlier report's figure of the same title
		expect(keptRange({ shown, zoomedX: false, sameTitle: true, followX: false })).toBeNull();
	});
	it('is the one zoomed to by hand, on the same plot only', () => {
		expect(keptRange({ shown, zoomedX: true, sameTitle: true, followX: false })).toEqual(shown);
		expect(keptRange({ shown, zoomedX: true, sameTitle: false, followX: false })).toBeNull();
		expect(keptRange({ shown, zoomedX: true, sameTitle: true, followX: true })).toBeNull();
		expect(keptRange({ shown: { min: null, max: null }, zoomedX: true, sameTitle: true, followX: false })).toBeNull();
	});
});

describe('niceTicks', () => {
	it('steps by 1, 2 or 5 times a power of ten and writes the decimals the step needs', () => {
		expect(niceTicks(0, 0.7)).toEqual({ values: [0, 0.2, 0.4, 0.6], decimals: 1 });
		expect(niceTicks(-8, 8)).toEqual({ values: [-5, 0, 5], decimals: 0 });
		expect(niceTicks(-3.2, 3.2)).toEqual({ values: [-2, 0, 2], decimals: 0 });
		expect(niceTicks(-0.041, 0.038)).toEqual({ values: [-0.04, -0.02, 0, 0.02], decimals: 2 });
		expect(niceTicks(0, 1234)).toEqual({ values: [0, 200, 400, 600, 800, 1000, 1200], decimals: 0 });
	});
	it('keeps the ticks inside the range and copes with a flat one', () => {
		const { values } = niceTicks(0.13, 0.47);
		expect(values[0]).toBeGreaterThanOrEqual(0.13);
		expect(values.at(-1)).toBeLessThanOrEqual(0.47);
		expect(niceTicks(2, 2)).toEqual({ values: [2], decimals: 0 });
	});
});

describe('snappedRange', () => {
	it('pads the data and snaps outward to the step of the linear ticks', () => {
		const [a, b] = snappedRange(0, 1);
		expect(a).toBe(0);
		// about seven parts of one is a step of 0.1, so 1.04 snaps to 1.1
		expect(b).toBeCloseTo(1.1, 12);
		expect(snappedRange(-8, 8)).toEqual([-10, 10]);
		expect(snappedRange(0.3, 9.6)).toEqual([0, 10]);
		for (const [lo, hi] of [[0, 1], [-8, 8], [0.3, 9.6], [12, 4100]]) {
			const step = niceStep(lo, hi, 7);
			for (const end of snappedRange(lo, hi)) expect(Math.abs(end / step - Math.round(end / step))).toBeLessThan(1e-9);
		}
	});
	it('pads a single value by a tenth of itself, or by one at zero', () => {
		expect(snappedRange(5, 5)).toEqual([4.5, 5.5]);
		expect(snappedRange(0, 0)).toEqual([-1, 1]);
	});
});

describe('labeledEdges', () => {
	// a unit cube seen face on, the picture's y down: x along the screen, y up the screen, z toward the viewer (no offset)
	const corners: Point[] = [];
	for (let i = 0; i < 8; i++) corners.push({ x: 100 + (i & 1 ? 50 : -50) + (i & 4 ? 10 : 0), y: 100 + (i & 2 ? -50 : 50) + (i & 4 ? -10 : 0) });
	const centre = { x: 105, y: 95 };
	it('labels one edge per axis, the lowest and outermost, with its labels pointing outward', () => {
		const [x, y, z] = labeledEdges(corners, centre);
		expect(x.to - x.from).toBe(1);
		expect(y.to - y.from).toBe(2);
		expect(z.to - z.from).toBe(4);
		// the x edge picked is the one at the bottom front (y low, z low): its middle is lowest on the picture
		expect(x.from).toBe(0);
		expect(x.out.y).toBeGreaterThan(0);
		expect(Math.hypot(x.out.x, x.out.y)).toBeCloseTo(1);
	});
});

describe('along', () => {
	it('places a value on the edge in proportion', () => {
		expect(along({ x: 0, y: 0 }, { x: 10, y: 20 }, -1, 1, 0)).toEqual({ x: 5, y: 10 });
		expect(along({ x: 0, y: 0 }, { x: 10, y: 20 }, 2, 2, 2)).toEqual({ x: 5, y: 10 });
	});
});

describe('rangedColumns', () => {
	// a CMIF measured from 1e-3 to 1, and its synthesis from modes with no rigid-body modes, which
	// falls to 1e-12 at the low end
	const measured = [1e-3, 0.5, 1];
	const synthesized = [1e-12, 0.4, 1.2];
	const extent = (cols: number[][]): [number, number] => [Math.min(...cols.flat()), Math.max(...cols.flat())];

	it('leaves a series the service sends with autoscale false out of the range, on a log axis and a linear one', () => {
		const series = [{}, { autoscale: false as const }];
		const cols = rangedColumns(series, [measured, synthesized]);
		expect(cols).toEqual([measured]);
		expect(logRange(...extent(cols))).toEqual([1e-3, 1]);
		expect(snappedRange(...extent(cols))[1]).toBeLessThan(1.2);
	});

	it('ranges on every series kept on the plot when none is marked', () => {
		const cols = rangedColumns([{}, {}], [measured, synthesized]);
		expect(logRange(...extent(cols))).toEqual([1e-12, 10]);
	});

	it('leaves out a series hidden from the plot as well', () => {
		expect(rangedColumns([{}, {}], [measured, synthesized], (i) => i !== 0)).toEqual([synthesized]);
	});
});
