import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ProjectState, type AppState } from '$lib/app/state.svelte';
import { askToReplace, openingOrder, opensOnDrop } from './files';

const g = globalThis as Record<string, unknown>;

function summary(modified: boolean, objects: { name: string }[] = []) {
	return { title: 'Survey', file: null, modified, objects, groups: [] };
}

function state(modified: boolean | null, objects: { name: string }[] = []) {
	const request = vi.fn(async (_method: string, _params: Record<string, unknown>) => ({ project: summary(false) }));
	const app = { analysis: { request, on: vi.fn() }, analyze: { selectProject: vi.fn() }, report: { leave: vi.fn() }, tests: { live: null as string | null }, workspace: 'signals' };
	const project = new ProjectState(app as unknown as AppState);
	project.apply = vi.fn();
	if (modified !== null) project.summary = summary(modified, objects) as unknown as ProjectState['summary'];
	return { app, project, sent: () => request.mock.calls.map(([method, params]) => [method, params.path]) };
}

afterEach(() => {
	delete g.__TAURI__;
	vi.unstubAllGlobals();
});

describe('which of several paths opens', () => {
	it('opens the first project file, whatever came before it, and imports the rest', () => {
		expect(openingOrder(['/a/x.unv', '/a/one.hforge', '/a/two.hforge'])).toEqual({
			opens: '/a/one.hforge',
			imports: ['/a/x.unv', '/a/two.hforge']
		});
		expect(openingOrder(['/a/x.unv'])).toEqual({ opens: null, imports: ['/a/x.unv'] });
	});
});

describe('asking before a project is replaced', () => {
	it('asks in the native dialog in the desktop app', async () => {
		const ask = vi.fn().mockResolvedValue(true);
		g.__TAURI__ = { dialog: { ask, open: vi.fn(), save: vi.fn() } };
		expect(await askToReplace('Survey', 'other.hforge')).toBe(true);
		expect(ask.mock.calls[0][0]).toContain('Survey has unsaved changes');
	});

	it('asks with the browser\'s own confirm otherwise', async () => {
		const confirm = vi.fn().mockReturnValue(false);
		vi.stubGlobal('confirm', confirm);
		expect(await askToReplace('Survey', 'other.hforge')).toBe(false);
		expect(confirm).toHaveBeenCalledOnce();
	});
});

describe('opening over the open project', () => {
	beforeEach(() => {
		vi.stubGlobal('confirm', vi.fn().mockReturnValue(false));
	});

	it('asks nothing over a live run: a project with unsaved changes stays, with why, and a saved one gives way', async () => {
		const { app, project, sent } = state(true);
		app.tests.live = 'random';
		expect(await project.open('/a/other.hforge')).toBe(false);
		await project.dropFiles([new File(['data'], 'other.hforge')]);
		expect([sent(), vi.mocked(confirm).mock.calls]).toEqual([[], []]);
		expect(project.error).toBe('A run is live, and nothing is asked over it. Another project can be opened in its place once it has ended.');
		project.recovery = [{ id: 'kept', title: 'Survey', file: '', at: '', said: '' }];
		expect([await project.restore('kept'), await project.newProject()]).toEqual([false, false]);
		await project.discardRecovery('kept');
		expect([sent(), vi.mocked(confirm).mock.calls, project.recovery.length]).toEqual([[], [], 1]);
		project.summary = summary(false) as unknown as ProjectState['summary'];
		expect(await project.open('/a/other.hforge')).toBe(true);
	});

	it('goes to Analysis from another package, and stays where the run was made for a run that waits for it', async () => {
		const { app, project } = state(false);
		app.workspace = 'acquire';
		await project.open('/a/other.hforge', true);
		expect(app.workspace).toBe('acquire');
		await project.open('/a/other.hforge');
		expect(app.workspace).toBe('signals');
	});

	it('keeps a modified project when the person says so, and sends nothing', async () => {
		const { project, sent } = state(true);
		expect(await project.open('/a/other.hforge')).toBe(false);
		expect(sent()).toEqual([]);
	});

	it('replaces a modified project when the person says to', async () => {
		vi.stubGlobal('confirm', vi.fn().mockReturnValue(true));
		const { project, sent } = state(true);
		expect(await project.open('/a/other.hforge')).toBe(true);
		expect(sent()).toEqual([['project.open', '/a/other.hforge']]);
	});

	it('does not ask when nothing would be lost', async () => {
		for (const modified of [false, null]) {
			const { project, sent } = state(modified);
			await project.open('/a/other.hforge');
			expect(sent()).toEqual([['project.open', '/a/other.hforge']]);
		}
		expect(globalThis.confirm).not.toHaveBeenCalled();
	});

	it('imports the files dropped beside a project into it, after it opens', async () => {
		const { project, sent } = state(false);
		await project.openPaths(['/a/x.unv', '/a/one.hforge', '/a/two.hforge']);
		expect(sent()).toEqual([
			['project.open', '/a/one.hforge'],
			['project.import', '/a/x.unv'],
			['project.import', '/a/two.hforge']
		]);
	});

	it('imports nothing when the person keeps working', async () => {
		const { project, sent } = state(true);
		await project.openPaths(['/a/one.hforge', '/a/x.unv']);
		expect(sent()).toEqual([]);
	});
});

describe('a file dropped on the window', () => {
	const work = [{ name: 'Survey FRFs' }];

	it('adds a data file to a project with unsaved work, asking nothing', async () => {
		const confirm = vi.fn().mockReturnValue(false);
		vi.stubGlobal('confirm', confirm);
		const { project, sent } = state(true, work);
		await project.dropPaths(['/a/run3.mat']);
		expect(sent()).toEqual([['project.import', '/a/run3.mat']]);
		expect(confirm).not.toHaveBeenCalled();
	});

	it('adds HDF5 and other data files the same way, whatever their case', async () => {
		const { project, sent } = state(false, work);
		await project.dropPaths(['/a/RUN.MAT', '/a/data.h5', '/a/data.hdf5', '/a/data.escdf', '/a/x.unv']);
		expect(sent().map(([method]) => method)).toEqual(Array(5).fill('project.import'));
	});

	it('still opens a Hertzforge project, asking first when that loses work', async () => {
		const confirm = vi.fn().mockReturnValue(true);
		vi.stubGlobal('confirm', confirm);
		const { project, sent } = state(true, work);
		await project.dropPaths(['/a/run3.mat', '/a/other.hforge']);
		expect(confirm).toHaveBeenCalledOnce();
		expect(sent()).toEqual([
			['project.open', '/a/other.hforge'],
			['project.import', '/a/run3.mat']
		]);
	});

	it('opens a .mat file in place of a project that holds nothing yet', async () => {
		const { project, sent } = state(false);
		await project.dropPaths(['/a/run3.mat']);
		expect(sent()).toEqual([['project.open', '/a/run3.mat']]);
	});

	it('imports a pasted data file into the open project', async () => {
		g.__TAURI__ = { core: { invoke: vi.fn().mockResolvedValue(['/a/run3.mat']) }, dialog: { open: vi.fn(), save: vi.fn() } };
		const { project, sent } = state(true, work);
		await project.paste();
		expect(sent()).toEqual([['project.import', '/a/run3.mat']]);
	});

	it('sends a file a browser dropped and imports its upload into the open project', async () => {
		const request = vi.fn(async (method: string, params: Record<string, unknown>) =>
			method === 'project.upload' ? { upload: 'u1', received: (params.data as Uint8Array).length } : { added: ['x'], project: summary(true, work) }
		);
		const app = { analysis: { request, on: vi.fn() }, analyze: { selectProject: vi.fn() }, report: { leave: vi.fn() }, tests: { live: null as string | null }, workspace: 'signals' };
		const project = new ProjectState(app as unknown as AppState);
		project.apply = vi.fn();
		project.summary = summary(true, work) as unknown as ProjectState['summary'];
		await project.dropFiles([new File(['data'], 'run3.mat')]);
		expect(request.mock.calls.map(([method]) => method)).toEqual(['project.upload', 'project.import']);
		expect(request.mock.calls[1][1]).toEqual({ upload: 'u1' });
	});

	it('opens only what a drop names: a project, a run, or a shared format into an empty project', () => {
		expect(opensOnDrop('/a/x.hforge', false)).toBe(true);
		expect(opensOnDrop('/a/old.vdyn', false)).toBe(true);
		expect(opensOnDrop('/data/run/run.json', false)).toBe(true);
		expect(opensOnDrop('/a/run3.mat', false)).toBe(false);
		expect(opensOnDrop('/a/run3.mat', true)).toBe(true);
		expect(opensOnDrop('/a/x.unv', true)).toBe(false);
	});
});

describe('File > Import', () => {
	it('adds a project file to the open project instead of replacing it', async () => {
		const open = vi.fn().mockResolvedValue(['/a/other.hforge']);
		g.__TAURI__ = { dialog: { open, save: vi.fn() } };
		const { project, sent } = state(true);
		await project.fileAct('import');
		expect(sent()).toEqual([['project.import', '/a/other.hforge']]);
	});
});

describe('a question an import asks first', () => {
	const ask = { param: 'reference_node', title: 'Reference node', question: 'traces.unv pairs each response with a reference trace at 1Z+.', label: 'Reference node', value: 1, answer: 'Import' };

	/** A service that asks about `asking` until it is sent `reference_node`, and imports everything else. */
	function asked(asking: string) {
		const request = vi.fn(async (_method: string, params: Record<string, unknown>) =>
			params.path === asking && !('reference_node' in params) ? { added: [], ask, project: summary(false) } : { added: ['x'], project: summary(true) }
		);
		const app = { analysis: { request, on: vi.fn() }, analyze: { selectProject: vi.fn() }, report: { leave: vi.fn() }, tests: { live: null as string | null }, workspace: 'signals' };
		const project = new ProjectState(app as unknown as AppState);
		project.apply = vi.fn();
		return { project, sent: () => request.mock.calls.map(([, params]) => params) };
	}

	it('shows the question and sends the import again with the node typed', async () => {
		const { project, sent } = asked('/a/traces.unv');
		const done = project.importPaths(['/a/traces.unv', '/a/next.unv']);
		await vi.waitFor(() => expect(project.question).not.toBeNull());
		expect(project.question).toEqual({ ask, file: 'traces.unv' });
		project.answer(1013);
		await done;
		expect(project.question).toBeNull();
		expect(sent()).toEqual([{ path: '/a/traces.unv' }, { path: '/a/traces.unv', reference_node: 1013 }, { path: '/a/next.unv' }]);
	});

	it('goes on with the next after one is refused, and says at the end which was refused and why', async () => {
		const { project, sent } = asked('');
		const answer = project['app'].analysis.request as ReturnType<typeof vi.fn>;
		answer.mockImplementationOnce(async () => { throw new Error('the header has no time column'); });
		expect(await project.importPaths(['/a/bad.csv', '/a/next.csv'])).toEqual(['/a/bad.csv']);
		expect(sent().map((each) => each.path)).toEqual(['/a/bad.csv', '/a/next.csv']);
		expect(project.error).toBe('bad.csv: the header has no time column');
		expect(await project.importPaths(['/a/next.csv'])).toEqual([]);
		expect(project.error).toBeNull();
	});

	it('sends the words typed for a question that takes words, a blank among them', async () => {
		for (const typed of ['50 g', '']) {
			const { project, sent } = asked('');
			const answer = project['app'].analysis.request as ReturnType<typeof vi.fn>;
			answer.mockImplementationOnce(async () => ({ added: [], ask: { ...ask, param: 'full_scale', kind: 'text' }, project: summary(false) }));
			const done = project.importPaths(['/a/recorder.wav']);
			await vi.waitFor(() => expect(project.question).not.toBeNull());
			project.answer(typed);
			await done;
			expect(sent()[1]).toEqual({ path: '/a/recorder.wav', full_scale: typed });
		}
	});

	it('skips the file when cancelled and goes on with the next', async () => {
		const { project, sent } = asked('/a/traces.unv');
		const done = project.importPaths(['/a/traces.unv', '/a/next.unv']);
		await vi.waitFor(() => expect(project.question).not.toBeNull());
		project.answer(null);
		await done;
		expect(sent()).toEqual([{ path: '/a/traces.unv' }, { path: '/a/next.unv' }]);
		expect(project.error).toBeNull();
	});

	it('asks nothing for a file the service does not ask about', async () => {
		const { project, sent } = asked('/a/other.unv');
		await project.importPaths(['/a/plain.unv']);
		expect(project.question).toBeNull();
		expect(sent()).toEqual([{ path: '/a/plain.unv' }]);
	});
});
