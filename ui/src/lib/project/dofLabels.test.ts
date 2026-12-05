import { afterEach, describe, expect, it, vi } from 'vitest';
import { ProjectState, type AppState } from '$lib/app/state.svelte';
import type { ProjectChildren } from '$lib/protocol/types';
import { labelsToPaste, pasteParams, pickedDofs } from './dofLabels';

/** A time history's rows as the tree lists them: one column, a record a row. */
function history(dofs: string[]): ProjectChildren {
	return {
		kind: 'grid',
		rows: dofs.map((dof) => ({ label: dof, dof, quantity: 'acceleration' })),
		columns: [''],
		cells: dofs.map((_, i) => [i]),
		icons: dofs.map(() => 'acceleration'),
		undefined: []
	};
}

describe('the DOF labels of the channels picked', () => {
	it('are copied top to bottom as the tree lists them, whatever order they were picked in', () => {
		const kids = history(['101X+', '101Y+', '101Z+', '102X+']);
		expect(pickedDofs(kids, [3, 0, 1])).toEqual(['101X+', '101Y+', '102X+']);
		const table: ProjectChildren = { kind: 'channels', channels: [{ dof: '1X+', quantity: 'force' }, { dof: '2X+', quantity: '' }] };
		expect(pickedDofs(table, [1])).toEqual(['2X+']);
	});

	it('are none when nothing is picked, the object is not open, or it holds no channels', () => {
		expect(pickedDofs(history(['1X+']), [])).toBeNull();
		expect(pickedDofs(undefined, [0])).toBeNull();
		expect(pickedDofs({ kind: 'photos', photos: ['a.jpg'] }, [0])).toBeNull();
	});
});

describe('a paste', () => {
	it('names the first object picked and the rest, each with its channels picked, one-based', () => {
		expect(pasteParams(['Run 1', 'Run 2', 'Run 3'], { 'Run 1': [0, 2], 'Run 3': [1] }, '1X+\n2X+')).toEqual({
			source: 'Run 1',
			records: '1, 3',
			more: 'Run 2\nRun 3',
			more_records: '\n2',
			dofs: '1X+\n2X+'
		});
	});

	it('takes text copied elsewhere since over the labels copied in the tree, and not what the tree wrote', () => {
		expect(labelsToPaste('201X+\n202X+', ['101X+'], [])).toBe('201X+\n202X+');
		expect(labelsToPaste('101X+\n102X+\n', ['101X+', '102X+'], [])).toBe('101X+\n102X+');
		expect(labelsToPaste('', ['101X+'], [])).toBe('101X+');
		expect(labelsToPaste('Run 1', null, ['Run 1'])).toBeNull();
	});
});

describe('copy and paste in the tree', () => {
	afterEach(() => vi.unstubAllGlobals());

	function opened() {
		const request = vi.fn(async (_method: string, _params: Record<string, unknown>) => ({}));
		const app = { analysis: { request, on: vi.fn() }, analyze: { selectProject: vi.fn() }, workspace: 'signals' };
		const project = new ProjectState(app as unknown as AppState);
		project.apply = vi.fn();
		project.loadChildren = vi.fn(async () => {});
		const objects = ['Right', 'Run 1', 'Run 2'].map((name) => ({ name }));
		project.summary = { title: 'Survey', file: null, modified: false, objects, groups: [] } as unknown as ProjectState['summary'];
		project.children = { Right: history(['101X+', '101Y+', '101Z+']), 'Run 1': history(['101Y+', '101Z+', '101X+']) };
		const writeText = vi.fn(async () => {});
		vi.stubGlobal('navigator', { clipboard: { writeText } });
		const runs = () => request.mock.calls.filter(([m]) => m === 'op.run').map(([, p]) => p as { op: string; params: Record<string, string> });
		return { project, writeText, runs };
	}

	it('copies the labels of the channels picked and pastes them onto the channels picked', async () => {
		const { project, writeText, runs } = opened();
		project.selection = { objects: ['Right'], records: { Right: [0, 1, 2] }, part: null, anchor: 'Right' };
		expect(project.copySelection()).toBe(true);
		expect(project.copiedDofs).toEqual(['101X+', '101Y+', '101Z+']);
		// a column, a label a line, for a spreadsheet
		expect(writeText).toHaveBeenCalledWith('101X+\n101Y+\n101Z+');
		project.selection = { objects: ['Run 1', 'Run 2'], records: { 'Run 1': [0, 1, 2] }, part: null, anchor: 'Run 1' };
		expect(await project.paste('101X+\n101Y+\n101Z+')).toBe(true);
		expect(runs()).toEqual([
			{ op: 'project.rename_dofs', params: { source: 'Run 1', records: '1, 2, 3', more: 'Run 2', more_records: '', dofs: '101X+\n101Y+\n101Z+' } }
		]);
	});

	it('pastes a column copied from a spreadsheet onto the channels picked', async () => {
		const { project, runs } = opened();
		project.selection = { objects: ['Run 1'], records: { 'Run 1': [1, 2] }, part: null, anchor: 'Run 1' };
		await project.paste('5X+\r\n6X+\r\n');
		expect(runs()[0].params.dofs).toBe('5X+\r\n6X+');
		expect(runs()[0].params.records).toBe('2, 3');
	});

	it('copies and pastes whole objects as before', async () => {
		const { project, runs } = opened();
		project.duplicate = vi.fn(async () => true);
		project.selection = { objects: ['Right'], records: {}, part: null, anchor: 'Right' };
		project.copySelection();
		expect(project.copied).toEqual(['Right']);
		expect(project.copiedDofs).toBeNull();
		expect(await project.paste('Right')).toBe(true);
		expect(project.duplicate).toHaveBeenCalledWith(['Right']);
		expect(runs()).toEqual([]);
	});

	it('copies the labels of one object at a time, and asks for channels to paste onto', async () => {
		const { project } = opened();
		project.selection = { objects: ['Right', 'Run 1'], records: { Right: [0], 'Run 1': [1] }, part: null, anchor: 'Right' };
		project.copySelection();
		expect(project.error).toBe('Copy the DOF labels of the channels picked under one object');
		project.copiedDofs = ['1X+'];
		project.selection = { objects: [], records: {}, part: null, anchor: null };
		expect(await project.paste('')).toBe(false);
		expect(project.error).toBe('Pick the channels to paste the DOF labels onto');
	});
});
