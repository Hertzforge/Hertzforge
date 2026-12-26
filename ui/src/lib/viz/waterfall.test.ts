import { describe, expect, it } from 'vitest';
import { niceTicks } from './axes';
import {
	abscissaRange,
	STAGE,
	axisTicks,
	exceedTriangles,
	fraction,
	levelRange,
	rangedLevels,
	namedRecords,
	onStage,
	pickedPoint,
	cutVeil,
	regionMarks,
	recordOf,
	segmentIndex,
	stageMap,
	stationOf,
	surfaceIndex,
	unfraction,
	wallTriangles,
	zoneTriangles, zoneEdge, EDGE_DASHES, regionHandles, handleStrokes, levelAt, clearBelow, underBar, shownLabels, type ScreenLabel } from './waterfall';

describe('segmentIndex', () => {
	const offsets = [0, 4, 8];
	const x = [10, 20, 30, 40, 10, 20, 30, 40];

	it('joins consecutive points within a record and never across records', () => {
		const z = [1, 2, 3, 4, 5, 6, 7, 8];
		expect(Array.from(segmentIndex(offsets, x, z, false, false))).toEqual([0, 1, 1, 2, 2, 3, 4, 5, 5, 6, 6, 7]);
	});

	it('breaks the line at a NaN gap', () => {
		const z = [1, 2, NaN, 4, 5, 6, 7, 8];
		expect(Array.from(segmentIndex(offsets, x, z, false, false))).toEqual([0, 1, 4, 5, 5, 6, 6, 7]);
	});

	it('breaks a log axis at a level at or below zero, and keeps it on a linear one', () => {
		const z = [1, 0, 3, -1, 5, 6, 7, 8];
		expect(Array.from(segmentIndex(offsets, x, z, false, true))).toEqual([4, 5, 5, 6, 6, 7]);
		expect(segmentIndex(offsets, x, z, false, false).length).toBe(12);
	});

	it('breaks a log abscissa at zero frequency', () => {
		const xs = [0, 20, 30, 40, 0, 20, 30, 40];
		const z = [1, 2, 3, 4, 5, 6, 7, 8];
		expect(Array.from(segmentIndex(offsets, xs, z, true, false))).toEqual([1, 2, 2, 3, 5, 6, 6, 7]);
	});

	it('draws nothing for a record of one point', () => {
		expect(segmentIndex([0, 1], [1], [1], false, false).length).toBe(0);
	});
});

describe('recordOf', () => {
	it('gives each point its record number', () => {
		expect(Array.from(recordOf([0, 2, 5], 5))).toEqual([0, 0, 1, 1, 1]);
	});
});

describe('levelRange', () => {
	it('spans the drawable values, skipping gaps and, on a log axis, non-positive levels', () => {
		expect(levelRange([3, NaN, -2, 7], false)).toEqual([-2, 7]);
		expect(levelRange([3, NaN, -2, 0, 7], true)).toEqual([3, 7]);
	});

	it('takes the pinned range on a linear axis only', () => {
		expect(levelRange([0.9, 0.95], false, [0, 1.05])).toEqual([0, 1.05]);
		expect(levelRange([0.9, 0.95], true, [0, 1.05])).toEqual([0.9, 0.95]);
	});

	it('spans at most LOG_DECADES on a log axis, below the highest level', () => {
		expect(levelRange([1e-14, 1e-3, 125], true)).toEqual([125e-8, 125]);
		expect(levelRange([1e-14, 125], false)).toEqual([1e-14, 125]);
	});

	it('is the measurements\' alone when the stage marks a synthesis beside each', () => {
		// two records, a synthesis then its measurement: the synthesis falls to 1e-12, the measurement spans 1e-3 to 1
		const z = [1e-12, 0.4, 1.2, 1e-3, 0.5, 1];
		const offsets = [0, 3, 6];
		expect(levelRange(rangedLevels(z, offsets, [false, true]), true)).toEqual([1e-3, 1]);
		expect(levelRange(rangedLevels(z, offsets, [false, true]), false)).toEqual([1e-3, 1]);
		expect(levelRange(rangedLevels(z, offsets), true)).toEqual([1.2e-8, 1.2]);
	});

	it('widens a flat record so it still stands on the stage', () => {
		const [lo, hi] = levelRange([2, 2], true);
		expect(lo).toBeLessThan(2);
		expect(hi).toBeGreaterThan(2);
		expect(levelRange([NaN], false)).toEqual([0, 1]);
	});
});

describe('abscissaRange', () => {
	it('spans the range sent, though the records carry lines below it with nothing drawn', () => {
		const lines = Float64Array.from({ length: 4097 }, (_, i) => i);
		expect(abscissaRange([19.5, 4000.5], lines, true)).toEqual([19.5, 4000.5]);
		expect(abscissaRange([19.5, 4000.5], lines, false)).toEqual([19.5, 4000.5]);
	});
	it('starts a log axis at the first positive abscissa when the range starts at zero', () => {
		expect(abscissaRange([0, 100], [0, 5, 10, 100], true)).toEqual([5, 100]);
	});
});

describe('fraction', () => {
	it('is linear or in decades', () => {
		expect(fraction(5, [0, 10], false)).toBe(0.5);
		expect(fraction(10, [1, 100], true)).toBeCloseTo(0.5, 12);
	});
});

describe('ticks', () => {
	it('lands linear ticks on round values inside the span, at the 1-2-5 steps of every linear axis', () => {
		expect(axisTicks([0, 2048], false)).toEqual([0, 500, 1000, 1500, 2000]);
		expect(axisTicks([0, 0.5], false)).toEqual([0, 0.1, 0.2, 0.3, 0.4, 0.5]);
		// a span a step of 2.5 would divide into five takes the nearer step of 2
		expect(axisTicks([0, 1.2], false)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1, 1.2]);
		expect(axisTicks([0, 1.2], false)).toEqual(niceTicks(0, 1.2, 5).values);
	});

	it('uses decades on a log axis', () => {
		expect(axisTicks([1e-6, 1e-2], true)).toEqual([1e-6, 1e-5, 1e-4, 1e-3, 1e-2]);
	});
});

describe('namedRecords', () => {
	it('names every record up to the limit, then every nth and the last', () => {
		expect(namedRecords(5, 40)).toEqual([0, 1, 2, 3, 4]);
		const named = namedRecords(900, 40);
		expect(named.length).toBeLessThanOrEqual(41);
		expect(named[0]).toBe(0);
		expect(named[named.length - 1]).toBe(899);
	});
});

describe('pickedPoint', () => {
	/** A 5 x 5 read-back with point ids (plus one) at the given pixels. */
	function pixels(hits: [number, number, number][]): Uint8Array {
		const out = new Uint8Array(4 * 25);
		for (const [i, j, id] of hits) {
			const k = 4 * (j * 5 + i);
			out[k] = id & 255;
			out[k + 1] = (id >> 8) & 255;
			out[k + 2] = (id >> 16) & 255;
			out[k + 3] = (id >>> 24) & 255;
		}
		return out;
	}

	it('is null when nothing is under the cursor', () => {
		expect(pickedPoint(pixels([]), 5)).toBeNull();
	});

	it('takes the hit nearest the center, less one', () => {
		expect(pickedPoint(pixels([[0, 0, 7], [3, 2, 12], [4, 4, 9]]), 5)).toBe(11);
	});

	it('reads all four bytes, for scenes of millions of points', () => {
		expect(pickedPoint(pixels([[2, 2, 9_876_543 + 1]]), 5)).toBe(9_876_543);
		expect(pickedPoint(pixels([[2, 2, 2 ** 31 + 5]]), 5)).toBe(2 ** 31 + 4);
	});
});

describe('stages', () => {
	const map = stageMap([0, 10], false, [0, 1], false, 3);

	it('stands records at their stations', () => {
		expect(Array.from(stationOf([0, 2, 4, 6], 6, [0, 0, 1]))).toEqual([0, 0, 0, 0, 1, 1]);
		expect(Array.from(stationOf([0, 2, 4], 4))).toEqual([0, 0, 1, 1]);
	});

	it('joins two rows of one clock into a surface and skips a gap', () => {
		const offsets = [0, 3, 6];
		const x = [0, 1, 2, 0, 1, 2];
		expect(Array.from(surfaceIndex(offsets, x, [1, 1, 1, 1, 1, 1], false, false))).toEqual([0, 1, 4, 0, 4, 3, 1, 2, 5, 1, 5, 4]);
		expect(surfaceIndex(offsets, x, [1, NaN, 1, 1, 1, 1], false, false).length).toBe(0);
		expect(surfaceIndex([0, 3, 5], x, [1, 1, 1, 1, 1, 1], false, false).length).toBe(0);
	});

	it('runs a band with no outer edge to the top or the floor', () => {
		const upper = zoneTriangles({ station: 1, side: 'upper', x: [0, 10], inner: [0.5, 0.5] }, map);
		expect(upper).toHaveLength(18);
		const heights = upper.filter((_v, i) => i % 3 === 2);
		expect(Math.max(...heights)).toBeCloseTo(STAGE.z);
		expect(upper[1]).toBeCloseTo(STAGE.y / 2);
		const lower = zoneTriangles({ station: 0, side: 'lower', x: [0, 10], inner: [0.5, 0.5] }, map);
		expect(Math.min(...lower.filter((_v, i) => i % 3 === 2))).toBe(0);
		const between = zoneTriangles({ station: 0, side: 'upper', x: [0, 10], inner: [0.2, 0.2], outer: [0.4, 0.4] }, map);
		expect(Math.max(...between.filter((_v, i) => i % 3 === 2))).toBeCloseTo(0.4 * STAGE.z);
	});

	it('draws the limit a zone starts at as a broken line: dashes for an alarm, dots for an abort', () => {
		const zone = { station: 0, x: [0, 10], inner: [0.5, 0.5] };
		const lengths = (which: 'warning' | 'abort') => {
			const p = zoneEdge(zone, map, EDGE_DASHES[which]);
			return Array.from({ length: p.length / 6 }, (_, i) => p[6 * i + 3] - p[6 * i]);
		};
		const dashes = lengths('warning');
		const dots = lengths('abort');
		expect(Math.max(...dashes)).toBeCloseTo(EDGE_DASHES.warning[0], 6);
		expect(Math.max(...dots)).toBeCloseTo(EDGE_DASHES.abort[0], 6);
		expect(dots.length).toBeGreaterThan(2 * dashes.length);
		// a broken line, not a whole one
		expect(dashes.reduce((a, b) => a + b, 0)).toBeLessThan(0.7 * STAGE.x);
	});

	it('draws a rectangle across each bin past the limit, and skips a gap', () => {
		const hits = exceedTriangles({ station: 2, side: 'upper', x0: [1, 3], x1: [2, 4], z: [0.5, NaN] }, map);
		expect(hits).toHaveLength(18);
		expect(hits[0]).toBeCloseTo(0.1 * STAGE.x);
		expect(hits[3]).toBeCloseTo(0.2 * STAGE.x);
	});

	it('stands a wall through one abscissa a station', () => {
		expect(wallTriangles([1, 2, 3], map)).toHaveLength(36);
		expect(wallTriangles([1, NaN, 3], map)).toHaveLength(0);
	});
});

describe('regions on the stage', () => {
	it('maps a place back to its value, linear or in decades', () => {
		expect(unfraction(0.5, [0, 10], false)).toBeCloseTo(5);
		expect(unfraction(0.5, [1, 100], true)).toBeCloseTo(10);
		expect(unfraction(fraction(42, [1, 1000], true), [1, 1000], true)).toBeCloseTo(42);
	});

	it('meets the floor, or the back wall when the view looks along the floor', () => {
		expect(onStage([0.5, 0.2, 1], [0, 0, -1])).toEqual([0.5, 0.2, 0]);
		const wall = onStage([0.5, -1, 0.2], [0, 1, 0])!;
		expect(wall[1]).toBeCloseTo(STAGE.y);
		expect(onStage([0.5, 0.2, 1], [0, 0, 1])).toBeNull();
	});

	it('veils a cut span from the front, the back and the top, on the stage alone', () => {
		const veil = cutVeil(0.2, 0.4);
		// three faces of two triangles each
		expect(veil).toHaveLength(3 * 6 * 3);
		const corners = Array.from({ length: veil.length / 3 }, (_, k) => veil.slice(3 * k, 3 * k + 3));
		expect(new Set(corners.map((c) => c[0]))).toEqual(new Set([0.2, 0.4]));
		const face = (k: number) => corners.slice(6 * k, 6 * k + 6);
		expect(face(0).every((c) => c[1] === 0)).toBe(true);
		expect(face(1).every((c) => c[1] === STAGE.y)).toBe(true);
		expect(face(2).every((c) => c[2] === STAGE.z)).toBe(true);
		// a span off the stage has no veil, and one that runs past it stops at its end
		expect(cutVeil(-1, -0.5)).toHaveLength(0);
		expect(Math.max(...cutVeil(1, 9).filter((_v, i) => i % 3 === 0))).toBeCloseTo(STAGE.x);
	});

	it('shades the floor and back wall between its edges, held on the stage', () => {
		const { faces, edges } = regionMarks(0.2, 0.4);
		expect(faces).toHaveLength(36);
		expect(edges).toHaveLength(24);
		expect(regionMarks(-1, -0.5).faces).toHaveLength(0);
		expect(Math.max(...regionMarks(1, 9).faces.filter((_v, i) => i % 3 === 0))).toBeCloseTo(STAGE.x);
	});
});

describe('the handles of a draggable region', () => {
	it('puts one at each end and one in the middle, on the floor in front', () => {
		const handles = regionHandles(1.2, 0.4, true);
		expect(handles.map((h) => h.part)).toEqual(['low', 'move', 'high']);
		expect(handles.map((h) => h.at[0])).toEqual([0.4, 0.8, 1.2]);
		expect(handles.every((h) => h.at[1] === 0 && h.at[2] === 0)).toBe(true);
	});

	it('gives a span that only slides its middle handle alone', () => {
		expect(regionHandles(0.4, 1.2, false)).toEqual([{ part: 'move', at: [0.8, 0, 0] }]);
		// a span with one edge to drag has that edge's handle and no other
		expect(regionHandles(0.4, 1.2, true, 'high')).toEqual([{ part: 'high', at: [1.2, 0, 0] }]);
		expect(regionHandles(1.2, 0.4, true, 'low')).toEqual([{ part: 'low', at: [0.4, 0, 0] }]);
	});

	it('keeps the handles of a span that runs past the stage on the part that shows', () => {
		// the whole record, ending a sample past the last one drawn
		const whole = regionHandles(-1e-9, STAGE.x + 1e-5, true);
		expect(whole.map((h) => h.at[0])).toEqual([0, STAGE.x / 2, STAGE.x]);
		expect(regionHandles(-3, 0.5, true).map((h) => h.at[0])).toEqual([0, 0.25, 0.5]);
		expect(regionHandles(-3, -1, true)).toEqual([]);
		expect(regionHandles(STAGE.x + 1, STAGE.x + 2, true)).toEqual([]);
	});

	it('draws an arrow out of each end and three bars on the middle', () => {
		const tipOf = (part: 'low' | 'high') => handleStrokes(part)[1][2];
		expect(tipOf('low')).toBeLessThan(0.5);
		expect(tipOf('high')).toBeGreaterThan(0.5);
		// every stroke of an arrow ends on its tip
		for (const part of ['low', 'high'] as const) expect(new Set(handleStrokes(part).map((s) => `${s[2]},${s[3]}`)).size).toBe(1);
		const bars = handleStrokes('move');
		expect(bars).toHaveLength(3);
		expect(bars.every(([x0, y0, x1, y1]) => y0 === y1 && x0 < x1)).toBe(true);
	});
});

describe('the level axis', () => {
	it('stands at the low end of the abscissa, on the back edge', () => {
		const [x, y, z] = levelAt(0.5);
		expect(x).toBeLessThan(0);
		expect(y).toBe(STAGE.y);
		expect(z).toBeCloseTo(STAGE.z / 2);
	});

	// a label ending 4 px left of its point, as the low labels do, 10 px tall and `width` wide
	const ending = (sx: number, sy: number, thinned: ScreenLabel['thinned'], width = 40, front = true): ScreenLabel => ({
		sx, sy, front, thinned, box: { left: sx - 4 - width, top: sy - 5, right: sx - 4, bottom: sy + 5 }
	});

	it('skips a level whose text would cross a record name, and keeps the name', () => {
		// the levels come first in the page, the names after them, as the pane writes them; the
		// first level's point is 14 px from the name's, past the gap, but a long name reaches it
		const labels = [ending(100, 300, 'z'), ending(100, 200, 'z'), ending(100, 100, 'z'), ending(114, 309, 'rec', 60), ending(60, 400, 'rec')];
		expect(shownLabels(labels)).toEqual([false, true, true, true, true]);
	});

	it('keeps a level beside a name it does not touch', () => {
		const labels = [ending(100, 300, 'z'), ending(100, 312, 'rec')];
		expect(shownLabels(labels)).toEqual([true, true]);
	});

	it('thins each kind on its own, and never a label of no kind', () => {
		const at = (sx: number, thinned: ScreenLabel['thinned'], front = true) => ending(sx, 0, thinned, 2, front);
		const labels = [at(0, 'rec'), at(5, 'rec'), at(20, 'rec'), at(30, 'z'), at(35, 'z'), at(5, null), at(6, null), at(40, 'rec', false)];
		expect(shownLabels(labels)).toEqual([true, false, true, true, false, true, true, false]);
	});
});

describe('the title of an axis on the stage', () => {
	it('is left out where the toolbar lies over it', () => {
		const box = (left: number, top: number, right: number, bottom: number) => ({ left, top, right, bottom });
		expect(underBar(box(100, 60, 170, 74), box(10, 10, 400, 70))).toBe(true);
		expect(underBar(box(100, 72, 170, 86), box(10, 10, 400, 70))).toBe(false);
	});

	it('goes down past the ticks it lies over, and stays where it is clear of them', () => {
		const box = (left: number, top: number) => ({ left, top, right: left + 30, bottom: top + 12 });
		expect(clearBelow(box(100, 50), [box(0, 40), box(200, 60)])).toBe(0);
		expect(clearBelow(box(100, 50), [box(90, 45)])).toBe(9);
		expect(clearBelow(box(100, 50), [box(120, 60), box(90, 45)]), 'moved off one it lies over the next').toBe(24);
	});
});
