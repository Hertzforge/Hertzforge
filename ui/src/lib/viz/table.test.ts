import { describe, expect, it } from 'vitest';
import { DRAWN_FROM, drawnRows, flagOn, scrollFor, stacks, tableHtml, TALLEST } from './table';
import { amount, blockText, currentRow, fillTargets, numeric, openedAtFirst, parseTsv, pasteTargets, pickable, removedIds, rideMark, riding, spanned, tableText, toggled } from './table';

describe('a table of words whose columns do not fit', () => {
	const words = [['1', 'Descent 1 Screened differs from what was recorded']];

	it('stacks its rows where it would run off the side, and stands again where it has the room', () => {
		// 700 wide once drawn, in a pane of 420
		expect(stacks(5, words, 420, 700)).toBe(true);
		expect(stacks(5, words, 700, 700)).toBe(false);
		expect(stacks(5, words, 900, 700)).toBe(false);
		// not drawn yet, so nothing is known of it
		expect(stacks(5, words, 0, 0)).toBe(false);
	});

	it('stacks nine columns at any width, and never a table of numbers', () => {
		expect(stacks(9, words, 1600, 0)).toBe(true);
		expect(stacks(9, [['1.5', '2.5']], 420, 700)).toBe(false);
	});

	it('stacks a few rows of short words that run off the side, and leaves many rows and rows of numbers as columns', () => {
		const issued = ['Rotor Life Run Up', 'Run Up', 'A', 'Rotor Life Run Up', 'Run Up Sine', 'R. Vale'];
		expect(stacks(6, [issued], 410, 520)).toBe(true);
		expect(stacks(6, [issued], 600, 520)).toBe(false);
		expect(stacks(6, Array(20).fill(issued), 410, 520)).toBe(false);
		expect(stacks(6, [['1', '2', '3', '4', '5', 'Hz']], 410, 520)).toBe(false);
	});
});

describe('table', () => {
	it('reads numbers as numbers and words as words', () => {
		for (const n of ['439.2000', '-0.5', '1e-3', '0.5-0.25j', '+2.1 %', '12']) expect(numeric(n)).toBe(true);
		for (const w of ['101X+', '—', '', 'Mode 1', '2X-']) expect(numeric(w)).toBe(false);
	});

	it('keeps a number with its unit, and a date with its time, on one line', () => {
		for (const whole of ['1.5 Hz', '2026-12-26 15:08 MST (UTC-7)', '2026-12-26 15:08:03']) expect(amount(whole)).toBe(true);
		for (const words of ['Highway', '2026-12-26 15:08 MST (UTC-7), for revision B']) expect(amount(words)).toBe(false);
	});

	it('copies as tab-separated text, headings first, a tab inside a cell made a space', () => {
		expect(tableText({ columns: ['Mode', 'Frequency [Hz]'], rows: [['1', '439.2'], ['2', 'a\tb']] })).toBe(
			'Mode\tFrequency (Hz)\n1\t439.2\n2\ta b'
		);
	});

	it('reads a pasted block, a trailing line break dropped', () => {
		expect(parseTsv('1\t2\r\n3\t4\n')).toEqual([
			['1', '2'],
			['3', '4']
		]);
	});

	it('pastes onto the editable columns only, and not past the last row', () => {
		const keys = ['channel', null, 'node', 'direction'];
		expect(pasteTargets([['7', 'X+'], ['8', 'Y+'], ['9', 'Z+']], 0, 2, keys, 2)).toEqual([
			{ row: 0, key: 'node', value: '7' },
			{ row: 0, key: 'direction', value: 'X+' },
			{ row: 1, key: 'node', value: '8' },
			{ row: 1, key: 'direction', value: 'Y+' }
		]);
		expect(pasteTargets([['a', 'b']], 0, 0, keys, 1)).toEqual([
			{ row: 0, key: 'channel', value: 'a' },
			{ row: 0, key: 'node', value: 'b' }
		]);
	});

	it('copies the selected block, whichever corner was clicked first', () => {
		const rows = [
			['1', 'a', 'x'],
			['2', 'b', 'y'],
			['3', 'c', 'z']
		];
		expect(blockText(rows, spanned({ row: 2, col: 2 }, { row: 1, col: 1 }))).toBe('b\ty\nc\tz');
	});

	it('fills down by repeating the block, alternation kept, read-only columns left alone', () => {
		const rows = [['A', 'p'], ['B', 'q'], ['', ''], ['', ''], ['', '']];
		const keys = ['name', null];
		const block = spanned({ row: 0, col: 0 }, { row: 1, col: 1 });
		expect(fillTargets(rows, block, 4, 1, keys)).toEqual([
			{ row: 2, key: 'name', value: 'A' },
			{ row: 3, key: 'name', value: 'B' },
			{ row: 4, key: 'name', value: 'A' }
		]);
	});

	it('fills up and across as well', () => {
		const rows = [['', '', ''], ['7', '', '']];
		const keys = ['a', 'b', 'c'];
		const block = spanned({ row: 1, col: 0 }, { row: 1, col: 0 });
		expect(fillTargets(rows, block, 0, 2, keys)).toEqual([
			{ row: 0, key: 'a', value: '7' },
			{ row: 0, key: 'b', value: '7' },
			{ row: 0, key: 'c', value: '7' },
			{ row: 1, key: 'b', value: '7' },
			{ row: 1, key: 'c', value: '7' }
		]);
	});
});

describe('tableHtml', () => {
	it('puts the headings in a thead and escapes the cells', () => {
		const html = tableHtml({ columns: ['DOF', 'Note'], rows: [['1Z+', 'a < b & c']] });
		expect(html).toBe('<table><thead><tr><th>DOF</th><th>Note</th></tr></thead><tbody><tr><td>1Z+</td><td>a &lt; b &amp; c</td></tr></tbody></table>');
	});
});

describe('flagOn', () => {
	it('reads the table\'s True and a file\'s yes or 1 as set', () => {
		expect(['True', 'true', 'yes', '1'].every(flagOn)).toBe(true);
		expect(['False', '', 'no', '0'].some(flagOn)).toBe(false);
	});
});

describe('a long table draws the rows in view', () => {
	it('draws a short table whole', () => {
		expect(drawnRows(DRAWN_FROM, 5000, 400, 24)).toEqual({ first: 0, last: DRAWN_FROM, before: 0, after: 0 });
	});

	it('draws the rows the scroll shows and some either side, never past the ends', () => {
		const top = drawnRows(10_000, 0, 400, 25, 30);
		expect([top.first, top.last, top.before]).toEqual([0, 46, 0]);
		const middle = drawnRows(10_000, 25 * 5000, 400, 25, 30);
		expect([middle.first, middle.last, middle.before]).toEqual([4970, 5046, 4970 * 25]);
		expect(middle.before + (middle.last - middle.first) * 25 + middle.after).toBe(10_000 * 25);
	});

	it('spans a million rows with a scroll no taller than a browser lays out', () => {
		const rows = 1_000_000;
		const laid = TALLEST;
		const half = drawnRows(rows, (laid - 400) / 2, 400, 27);
		expect(half.first + 30).toBeCloseTo(rows / 2, -2);
		const end = drawnRows(rows, laid - 400, 400, 27);
		expect(end.last).toBe(rows);
		expect(end.before + (end.last - end.first) * 27 + end.after).toBeCloseTo(laid, -2);
		// and back: the scroll that puts a row at the top shows that row
		const at = drawnRows(rows, scrollFor(rows, 750_000, 400, 27), 400, 27);
		expect(at.first + 30).toBeCloseTo(750_000, -1);
	});
});

describe('rows that open onto a table of their own', () => {
	it('start opened where the view says, counting from 1', () => {
		expect([...openedAtFirst([1, 3])]).toEqual([0, 2]);
		expect(openedAtFirst(undefined).size).toBe(0);
	});

	it('open and close on a click, leaving the set they came from alone', () => {
		const first = new Set([0]);
		const more = toggled(first, 2);
		expect([...more].sort()).toEqual([0, 2]);
		expect([...toggled(more, 0)]).toEqual([2]);
		expect([...first]).toEqual([0]);
	});
});

describe('removedIds', () => {
	const known = [['7', 'quad4'], ['9', 'quad4'], ['12', 'quad4'], ['15', 'quad4']];
	it('takes the rows marked here, apart or together, when they are marked by the id column', () => {
		expect(removedIds(known, 0, spanned({ row: 0, col: 0 }, { row: 0, col: 1 }), [9, 15], 0)).toEqual(['9', '15']);
	});
	it("takes the block's rows when nothing is marked here, or the marks are by another column", () => {
		const block = spanned({ row: 1, col: 1 }, { row: 2, col: 0 });
		expect(removedIds(known, 0, block, null, 0)).toEqual(['9', '12']);
		expect(removedIds(known, 0, block, [], 0)).toEqual(['9', '12']);
		expect(removedIds(known, 0, block, [7], 1)).toEqual(['9', '12']);
		expect(removedIds(known, 0, null, null, 0)).toEqual([]);
	});
});

describe('pickable', () => {
	const edit = { op: 'project.set_entity_cell', params: {}, columns: ['id'] };
	const select = { op: 'project.time_comparison', params: {}, param: 'station', column: 0 };
	it('takes a press on an editable table, and on a read-only one that picks rows', () => {
		expect(pickable({ edit }, true, false)).toBe(true);
		expect(pickable({ select }, false, true)).toBe(true);
	});
	it('takes none where the pane has no handler for what the table offers, or it offers neither', () => {
		expect(pickable({ select }, true, false)).toBe(false);
		expect(pickable({ edit }, false, true)).toBe(false);
		expect(pickable({}, true, true)).toBe(false);
	});

	// a station clicked on a comparison's geometry draws its traces; the table beside them selects
	// that station's row, which it is told by `select.current`, not by a row picked in it
	it("selects the row the views beside it are drawn for, and leaves a selection that is that row", () => {
		const view = { select: { op: 'o', params: {}, param: 'station', column: 0, current: '3' } };
		const rows = [['1', 'a'], ['2', 'b'], ['3', 'c']];
		expect(currentRow(view, rows, null)).toBe(2);
		expect(currentRow(view, rows, { r0: 0, r1: 0 })).toBe(2);
		expect(currentRow(view, rows, { r0: 2, r1: 2 })).toBeNull();
		expect(currentRow({ select: { ...view.select, current: '9' } }, rows, null)).toBeNull();
		expect(currentRow({ select: { op: 'o', params: {}, param: 'station', column: 0 } }, rows, null)).toBeNull();
	});
});


describe('rows riding with a pivot', () => {
	const ids = ['0', '1', '3', '5', '7'];

	it('adds a row with Cmd and takes it out again, and never the pivot', () => {
		let riders = riding([], '3', ids, 4, 'toggle');
		expect(riders).toEqual(['7']);
		riders = riding(riders, '3', ids, 0, 'toggle');
		expect(riders).toEqual(['7', '0']);
		expect(riding(riders, '3', ids, 2, 'toggle')).toEqual(['7', '0']);
		expect(riding(riders, '3', ids, 4, 'toggle')).toEqual(['0']);
	});

	it('takes the rows from the pivot to the one Shift-clicked, either way', () => {
		expect(riding(['7'], '1', ids, 3, 'range')).toEqual(['3', '5']);
		expect(riding([], '5', ids, 0, 'range')).toEqual(['0', '1', '3']);
	});

	it('adds nothing with no pivot or on a row not loaded', () => {
		expect(riding([], null, ids, 2, 'toggle')).toEqual([]);
		expect(riding(['1'], '3', [...ids, undefined], 5, 'toggle')).toEqual(['1']);
	});

	it('marks the pivot apart from the riders, and every row with the toggle on', () => {
		expect(rideMark('3', '3', ['7'], false)).toBe('pivot');
		expect(rideMark('7', '3', ['7'], false)).toBe('rider');
		expect(rideMark('5', '3', ['7'], false)).toBeNull();
		expect(rideMark('5', '3', ['7'], true)).toBe('rider');
		expect(rideMark('3', '3', [], true)).toBe('pivot');
		expect(rideMark('3', null, [], true)).toBeNull();
	});
});
