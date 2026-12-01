import { describe, expect, it } from 'vitest';
import type { Region } from '$lib/protocol/types';
import { draggedEdges, drawnEdges, gridded, gridFigures, heldIn, heldWithin, letGo, onGrid, pressed, pressedPart, previewCuts, settled, spanText } from './keptSpan';

const within = { low: 2, high: 12 };
const was = { x0: 4, x1: 9 };

describe('a kept span dragged on a record', () => {
	it('slides with its length kept, and stops at either end of the record', () => {
		expect(heldWithin(within, 'move', was, 5, 10)).toEqual({ x0: 5, x1: 10 });
		expect(heldWithin(within, 'move', was, 9.5, 14.5)).toEqual({ x0: 7, x1: 12 });
		expect(heldWithin(within, 'move', was, -3, 2)).toEqual({ x0: 2, x1: 7 });
	});

	it('slid along a log axis, keeps the ratio of its edges and stops at either end', () => {
		const band = { low: 2, high: 2000 };
		expect(heldWithin(band, 'move', { x0: 20, x1: 400 }, 40, 800, true)).toEqual({ x0: 40, x1: 800 });
		expect(heldWithin(band, 'move', { x0: 20, x1: 400 }, 500, 10000, true)).toEqual({ x0: 100, x1: 2000 });
		expect(heldWithin(band, 'move', { x0: 20, x1: 400 }, 0.5, 10, true)).toEqual({ x0: 2, x1: 40 });
		// on a linear axis the same slide keeps the difference
		expect(heldWithin(band, 'move', { x0: 20, x1: 400 }, 40, 800)).toEqual({ x0: 40, x1: 420 });
	});

	it('moves one edge, which stops at the end of the record and at the other edge', () => {
		expect(heldWithin(within, 'low', was, 3, 9)).toEqual({ x0: 3, x1: 9 });
		expect(heldWithin(within, 'low', was, -1, 9)).toEqual({ x0: 2, x1: 9 });
		expect(heldWithin(within, 'low', was, 11, 9)).toEqual({ x0: 9, x1: 9 });
		expect(heldWithin(within, 'high', was, 4, 11)).toEqual({ x0: 4, x1: 11 });
		expect(heldWithin(within, 'high', was, 4, 40)).toEqual({ x0: 4, x1: 12 });
		expect(heldWithin(within, 'high', was, 4, 1)).toEqual({ x0: 4, x1: 4 });
	});

	it('draws the cut ends at its edges as they stand, and leaves the other regions', () => {
		const span: Region = { x0: 4, x1: 9, kind: 'span', within, drag: { op: 'project.set_truncation', params: {}, low: 'start', high: 'stop' } };
		const frame: Region = { x0: 5, x1: 6, kind: 'frame' };
		const drawn: Region[] = [{ x0: 2, x1: 4, kind: 'cut' }, { x0: 9, x1: 12, kind: 'cut' }, frame, span];
		expect(previewCuts(drawn, within, { x0: 6, x1: 8 })).toEqual([{ x0: 2, x1: 6, kind: 'cut' }, { x0: 8, x1: 12, kind: 'cut' }, frame, span]);
		// an edge at the record's end cuts nothing there
		expect(previewCuts(drawn, within, { x0: 2, x1: 8 })).toEqual([{ x0: 8, x1: 12, kind: 'cut' }, frame, span]);
		expect(previewCuts(drawn, within, { x0: 2, x1: 12 })).toEqual([frame, span]);
	});

	it('says its edges with the axis unit', () => {
		expect(spanText({ x0: 0.5, x1: 1.25 }, 's')).toBe('0.5 to 1.25 s');
		expect(spanText({ x0: 10, x1: 2000 }, null)).toBe('10 to 2000');
		// a span with one edge to drag says that edge
		expect(spanText({ x0: 0.0833, x1: 437 }, 'Hz', 'high')).toBe('437 Hz');
		expect(spanText({ x0: 20, x1: 2046 }, 'Hz', 'low')).toBe('20 Hz');
	});

	it('is sent with a dragged edge rounded to the figures the region asks, and the other as it stood', () => {
		const band = { figures: 3, within: { low: 2, high: 2046 } };
		expect(settled(band, 'high', 20, 437.2819)).toEqual({ x0: 20, x1: 437 });
		expect(settled(band, 'low', 12.3456, 437.2819)).toEqual({ x0: 12.3, x1: 437.2819 });
		expect(settled(band, 'move', 12.3456, 1234.5)).toEqual({ x0: 12.3, x1: 1230 });
		// rounding up past the end of the plot stops at its end
		expect(settled(band, 'high', 20, 2045.6)).toEqual({ x0: 20, x1: 2046 });
		// a region with no figures is sent as it was let go
		expect(settled({ within }, 'move', 4.123456, 9.87654)).toEqual({ x0: 4.123456, x1: 9.87654 });
	});

	it('sends the one edge a drag moves, or both', () => {
		const drag = { op: 'project.set_filter', params: {}, low: 'low', high: 'high' };
		expect(draggedEdges(drag, 20, 400)).toEqual({ low: 20, high: 400 });
		expect(draggedEdges({ ...drag, only: 'high' }, 2, 400)).toEqual({ high: 400 });
		expect(draggedEdges({ ...drag, only: 'low' }, 20, 2046)).toEqual({ low: 20 });
		// a span that only slides has one param
		expect(draggedEdges({ op: 'x', params: {}, low: 'start' }, 3, 5)).toEqual({ start: 3 });
	});
});

describe('a span dragged in the gap its neighbors leave', () => {
	// a shock window: held between the window before it and the one after, with nothing cut around it
	const gap = { low: 1.4, high: 2.75 };

	it('is held between the ends of its gap, as a kept span is on its record', () => {
		expect(heldIn({ between: gap })).toEqual(gap);
		expect(heldIn({ within, between: gap })).toEqual(within);
		expect(heldIn({})).toBeUndefined();
		expect(heldWithin(heldIn({ between: gap })!, 'move', { x0: 1.5, x1: 1.9 }, 2.6, 3)).toEqual({ x0: 2.35, x1: 2.75 });
	});

	it('let go, is sent inside its gap', () => {
		expect(settled({ between: gap }, 'move', 1.2, 1.6)).toEqual({ x0: 1.4, x1: 1.6 });
		expect(settled({ between: gap }, 'high', 1.5, 3.1)).toEqual({ x0: 1.5, x1: 2.75 });
		// with no gap and no record the edges are sent as they were let go
		expect(settled({}, 'move', 1.2, 3.1)).toEqual({ x0: 1.2, x1: 3.1 });
	});
});

describe('a span let go, before the answer comes back', () => {
	const band: Region = { x0: 1.5, x1: 101.5, kind: 'span', label: 'Band, chosen', drag: { op: 'project.geometry_from_motion', params: {}, low: 'low', high: 'high' } };
	const cut: Region = { x0: 0, x1: 1.5, kind: 'cut' };

	it('is drawn at the edges it was let go at, so a zoom places it there', () => {
		const { regions, at } = letGo([cut, band], 1, band, { x0: 1.5, x1: 48.59 });
		expect(at).toBe(1);
		expect(regions[1]).toEqual({ ...band, x1: 48.59 });
		// the region the plot had keeps its edges; only the drawn copy moves
		expect(band.x1).toBe(101.5);
		expect(regions[0]).toBe(cut);
	});

	it('drawn apart from the others while dragged, is added with those edges', () => {
		const { regions, at } = letGo([cut], -1, band, { x0: 3, x1: 40 });
		expect(at).toBe(1);
		expect(regions.map((r) => [r.x0, r.x1])).toEqual([[0, 1.5], [3, 40]]);
	});

	it('is pressed where it is drawn, so its new low edge is taken and not the whole span', () => {
		// let go with its low edge moved up from 1.5 to 20.5, before the answer: the plot's own
		// regions still have the edge at 1.5
		const { regions, at } = letGo([cut, band], 1, band, { x0: 20.5, x1: 101.5 });
		const held = pressed(regions, at, [cut, band], 1);
		expect([held?.x0, held?.x1]).toEqual([20.5, 101.5]);
		// one pixel to a hertz: a press 3 pixels inside the new low edge takes that edge
		const px = (x: number) => x;
		expect(pressedPart(23.5, px(held!.x0), px(held!.x1), true, 6)).toBe('low');
		// measured against the edges before the drag, the same press was in the middle
		expect(pressedPart(23.5, px(band.x0), px(band.x1), true, 6)).toBe('move');
	});

	it('pressed with nothing drawn for it yet, is the region the plot has', () => {
		expect(pressed([], -1, [cut, band], 1)).toBe(band);
	});
});

describe('a band read on whole lines, dragged', () => {
	// lines 1 Hz apart: the edges lie midway between them
	const grid = { origin: 0.5, step: 1 };

	it('has each edge stop midway between the lines, as the service takes it', () => {
		expect(onGrid(grid, 29.15)).toBe(29.5);
		expect(onGrid(grid, 48.59)).toBe(48.5);
		// an edge on a line keeps [low, high): the line stays in a band it starts
		expect(onGrid(grid, 29)).toBe(28.5);
		expect(onGrid(grid, 1.5)).toBe(1.5);
		// never below midway between the lines at 0 and 1 Hz
		expect(onGrid(grid, -3)).toBe(0.5);
		expect(onGrid({ origin: 0.125, step: 0.25 }, 7.3)).toBe(7.375);
	});

	it('is at least one line wide, and an edge not dragged stays', () => {
		expect(gridded(grid, 'high', 20.5, 21.1)).toEqual({ x0: 20.5, x1: 21.5 });
		expect(gridded(grid, 'high', 20.5, 19)).toEqual({ x0: 20.5, x1: 21.5 });
		expect(gridded(grid, 'low', 30, 40.5)).toEqual({ x0: 29.5, x1: 40.5 });
		expect(gridded(grid, 'low', 45, 40.5)).toEqual({ x0: 39.5, x1: 40.5 });
		expect(gridded(grid, 'move', 10.2, 30.7)).toEqual({ x0: 10.5, x1: 30.5 });
	});

	it('is sent on the grid when it is let go', () => {
		const band: Region = { x0: 1.5, x1: 101.5, kind: 'span', grid, drag: { op: 'project.geometry_from_motion', params: {}, low: 'low', high: 'high' } };
		expect(settled(band, 'high', 1.5, 29.15)).toEqual({ x0: 1.5, x1: 29.5 });
		// without a grid the edge is sent where it was let go
		expect(settled({ ...band, grid: undefined }, 'high', 1.5, 29.15)).toEqual({ x0: 1.5, x1: 29.15 });
	});

	it('is shown to four figures, or as many more as keep it between the same two lines', () => {
		expect(gridFigures(grid, 29.5)).toBe(29.5);
		// lines 1/30 Hz apart: the edge below the line at 1234.5 Hz is 1234.483, which to four
		// figures is 1234, more than ten lines away
		const fine = { origin: 1 / 60, step: 1 / 30 };
		const edge = onGrid(fine, 1234.5);
		expect(edge).toBeCloseTo(1234.48333, 4);
		const shown = gridFigures(fine, edge);
		expect(Math.abs(shown - edge)).toBeLessThan(fine.step / 4);
		expect(onGrid(fine, shown)).toBeCloseTo(edge, 9);
		expect(Number(edge.toPrecision(4))).toBe(1234);
	});
});

describe('a press on a span with two edges', () => {
	it('takes the edge within reach, the nearer of two, and else the whole span', () => {
		expect(pressedPart(104, 100, 200, true, 6)).toBe('low');
		expect(pressedPart(196, 100, 200, true, 6)).toBe('high');
		expect(pressedPart(150, 100, 200, true, 6)).toBe('move');
		// a span narrower than two reaches: the nearer edge
		expect(pressedPart(103, 100, 108, true, 6)).toBe('low');
		expect(pressedPart(106, 100, 108, true, 6)).toBe('high');
		// a span with one edge to drag is moved whole wherever it is pressed off its grip
		expect(pressedPart(101, 100, 200, false, 6)).toBe('move');
	});

	it('whose low edge is off the plot is pressed at the side it is drawn at', () => {
		// the chosen band starts below the plot's lowest frequency: its edge is 40 pixels off the
		// left side, and the band is drawn from the side
		const [a, b] = drawnEdges(-40, 300, 800);
		expect([a, b]).toEqual([0, 300]);
		expect(pressedPart(3, a, b, true, 6)).toBe('low');
		// measured from the edge off the plot, the same press slid the whole band
		expect(pressedPart(3, -40, 300, true, 6)).toBe('move');
		expect(drawnEdges(100, 900, 800)).toEqual([100, 800]);
	});
});
