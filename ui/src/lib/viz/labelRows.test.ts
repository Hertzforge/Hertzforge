import { describe, expect, it } from 'vitest';
import { labelRows } from './paneDraw';

describe('labels on vertical lines', () => {
	it('stay in the top row when they do not overlap', () => {
		expect(labelRows([0, 100, 200], [60, 60, 60], 6)).toEqual([0, 0, 0]);
	});

	it('step down a row where they would overlap, and come back up once clear', () => {
		// two close modes, then one far off: the far one returns to the top row
		expect(labelRows([0, 30, 200], [60, 60, 60], 6)).toEqual([0, 1, 0]);
	});

	it('are read from the left whatever order the lines come in', () => {
		expect(labelRows([30, 0, 10], [60, 60, 60], 6)).toEqual([2, 0, 1]);
	});

	it('keep the gap between labels in one row', () => {
		// 64 ends at 0 + 60, plus a gap of 6 is 66: a label at 64 is too close
		expect(labelRows([0, 64], [60, 60], 6)).toEqual([0, 1]);
		expect(labelRows([0, 66], [60, 60], 6)).toEqual([0, 0]);
	});

	it('give nothing for no lines', () => {
		expect(labelRows([], [], 6)).toEqual([]);
	});
});
