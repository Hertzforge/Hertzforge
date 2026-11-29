import { describe, expect, it } from 'vitest';
import type { Region } from '$lib/protocol/types';
import { heldWithin, previewCuts, spanText } from './keptSpan';

const within = { low: 2, high: 12 };
const was = { x0: 4, x1: 9 };

describe('a kept span dragged on a record', () => {
	it('slides with its length kept, and stops at either end of the record', () => {
		expect(heldWithin(within, 'move', was, 5, 10)).toEqual({ x0: 5, x1: 10 });
		expect(heldWithin(within, 'move', was, 9.5, 14.5)).toEqual({ x0: 7, x1: 12 });
		expect(heldWithin(within, 'move', was, -3, 2)).toEqual({ x0: 2, x1: 7 });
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
	});
});
