import { describe, expect, it } from 'vitest';
import type { TableView } from '$lib/protocol/types';
import { rowTabs, shownColumns, shownRows } from './projectGrid';

const view: TableView = {
	view: 'table',
	title: 'Channels',
	columns: ['Channel', 'Make', 'Node', 'Sensitivity', 'Role'],
	rows: [
		['1', 'A', '101', '100', 'response'],
		['2', 'B', '102', '50', 'reference']
	],
	edit: {
		op: 'project.set_channel',
		params: {},
		columns: ['channel', 'make', 'node', 'sensitivity', 'role'],
		remove: { op: 'project.remove_channels', params: {}, column: 2 }
	}
};

describe('the columns a channel grid shows', () => {
	it("draws a set's columns in the set's order, and an edit still names each column's key", () => {
		const test = shownColumns(view, 'test');
		expect(test.columns).toEqual(['Channel', 'Node', 'Role', 'Sensitivity']);
		expect(test.rows).toEqual([
			['1', '101', 'response', '100'],
			['2', '102', 'reference', '50']
		]);
		expect(test.edit?.columns).toEqual(['channel', 'node', 'role', 'sensitivity']);
		// Delete reads the same cells, at the column's new place
		expect(test.edit?.remove?.column).toBe(1);
		const sensors = shownColumns(view, 'sensors');
		expect(sensors.edit?.columns).toEqual(['channel', 'node', 'sensitivity', 'make']);
		expect(sensors.edit?.remove?.column).toBe(1);
	});

	it('shows every column for All, and a view with no edit as it came', () => {
		expect(shownColumns(view, 'all')).toBe(view);
		const plain = { ...view, edit: undefined };
		expect(shownColumns(plain, 'test')).toBe(plain);
	});

	it('drops the Delete column when the set does not show it', () => {
		const onMake = { ...view, edit: { ...view.edit!, remove: { ...view.edit!.remove!, column: 1 } } };
		expect(shownColumns(onMake, 'test').edit?.remove).toBeUndefined();
	});
});

describe("the project grid's Inputs and Outputs tabs", () => {
	const driven: TableView = {
		...view,
		columns: ['Channel', 'Node', 'Drive'],
		rows: [
			['1', '101', 'True'],
			['2', '102', 'False'],
			['3', '103', '']
		],
		edit: { op: 'project.set_channel', params: {}, columns: ['channel', 'node', 'drive'] }
	};

	it('put a row that drives on Outputs, whatever its place, and every other on Inputs', () => {
		expect(rowTabs(driven)).toEqual(['outputs', 'inputs', 'inputs']);
		expect(rowTabs(view)).toEqual(['inputs', 'inputs']);
	});

	it('draw the rows of one, and an edit still names the row of the whole table', () => {
		const inputs = shownRows(driven, [1, 2]);
		expect(inputs.rows.map((r) => r[0])).toEqual(['2', '3']);
		expect(inputs.edit?.rows).toEqual([2, 3]);
		const renumbered = shownRows({ ...driven, edit: { ...driven.edit!, rows: [10, 20, 30] } }, [1, 2]);
		expect(renumbered.edit?.rows).toEqual([20, 30]);
	});
});
