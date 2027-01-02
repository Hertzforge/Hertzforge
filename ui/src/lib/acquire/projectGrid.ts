import type { TableView } from '$lib/protocol/types';
import { flagOn } from '$lib/viz/table';
import type { ChannelTab } from './ChannelTabs.svelte';

/** Which of a channel table's columns the grid shows. */
export type ColumnSet = 'test' | 'sensors' | 'all';

export const COLUMN_SETS: { id: ColumnSet; label: string }[] = [
	{ id: 'test', label: 'Test' },
	{ id: 'sensors', label: 'Sensors' },
	{ id: 'all', label: 'All' }
];

/** The columns a test is set up in, and the ones that say what each sensor is, by key and in order. */
const SETS: Record<Exclude<ColumnSet, 'all'>, string[]> = {
	test: [
		'channel', 'enabled', 'comment', 'node', 'direction', 'role', 'control', 'drive', 'limit', 'physical', 'iepe', 'unit', 'sensitivity',
		'daq_range', 'sensor_range', 'range_max', 'polarity', 'control_group', 'abort_accel_g', 'abort_velocity_ips', 'abort_displacement_mil'
	],
	sensors: ['channel', 'node', 'direction', 'channel_type', 'unit', 'sensitivity', 'sensor_range', 'make', 'model', 'serial_number', 'triax_dof', 'expiration', 'comment']
};

/**
 * `view` with the columns of `set` alone, in the set's order. The rows keep their places, so an
 * edit still names its row and its column's key; only what is drawn changes.
 */
export function shownColumns(view: TableView, set: ColumnSet): TableView {
	const keys = view.edit?.columns;
	if (set === 'all' || !keys) return view;
	const at = SETS[set].map((key) => keys.indexOf(key)).filter((i) => i >= 0);
	const remove = view.edit?.remove;
	const removeAt = remove ? at.indexOf(remove.column) : -1;
	return {
		...view,
		columns: at.map((i) => view.columns[i]),
		rows: view.rows.map((row) => at.map((i) => row[i])),
		edit: view.edit && {
			...view.edit,
			columns: at.map((i) => keys[i]),
			remove: remove && removeAt >= 0 ? { ...remove, column: removeAt } : undefined
		}
	};
}

/** Each row's tab by its Drive flag, in the table's order; a table with no Drive column holds inputs only. */
export function rowTabs(view: TableView): ChannelTab[] {
	const drive = view.edit?.columns?.indexOf('drive') ?? -1;
	return view.rows.map((row) => (drive >= 0 && flagOn(row[drive] ?? '') ? 'outputs' : 'inputs'));
}

/**
 * `view` with the rows at positions `at` alone. An edit names a row by its place in what is drawn,
 * so the caller turns it back with `at`; Delete names rows by their cells and needs nothing.
 */
export function shownRows(view: TableView, at: number[]): TableView {
	return { ...view, rows: at.map((i) => view.rows[i]), edit: view.edit && { ...view.edit, rows: at.map((i) => view.edit?.rows?.[i] ?? i + 1) } };
}
