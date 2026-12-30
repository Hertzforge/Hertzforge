import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import { ANALYSIS } from '$lib/app/workspaces';
import TREE from '$lib/project/ProjectTree.svelte?raw';
import type { ProjectSummary } from '$lib/protocol/types';

/** The project tree is beside every package: what a click and a double-click in it do outside Analysis. */
const summary = {
	title: 't', file: null, modified: false, active_geometry: null, links: [], unresolved: [],
	objects: [{ name: 'H', kind: 'time_history', records: 1, groups: [] }, { name: 'G', kind: 'geometry', records: 0, groups: [] }, { name: 'R', kind: 'report', records: 0, groups: [] }]
} as unknown as ProjectSummary;

function make() {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
	const asked: string[] = [];
	const request = async (method: string) => {
		asked.push(method);
		if (method === 'project.actions') return { table: { kinds: [], rows: [], more: [] } };
		return { title: 'shown', views: [], note: '' };
	};
	(app.analysis as unknown as { request: unknown }).request = request;
	Object.defineProperty(app.analysis, 'isOpen', { get: () => true });
	app.catalog = { operations: [] } as never;
	app.project.summary = summary;
	return { app, asked, settle: () => vi.advanceTimersByTimeAsync(400) };
}
const pick = (app: AppState, name: string) => app.project.clickObject(name, ['H', 'G', 'R']);

beforeEach(() => void vi.useFakeTimers());

describe('one click in the tree', () => {
	it.each(['acquire', 'simulate'] as const)('selects in %s, goes nowhere, and asks for nothing nobody sees', async (workspace) => {
		const { app, asked, settle } = make();
		app.go(workspace);
		await settle();
		asked.length = 0;
		pick(app, 'H');
		await settle();
		expect([app.workspace, app.project.selection.objects, asked, app.analyze.showError]).toEqual([workspace, ['H'], [], null]);
		// Analysis reads it when it is on show
		app.go(ANALYSIS);
		app.analyze.catchUp();
		await settle();
		expect(asked).toContain('project.show');
		expect(app.analyze.shown?.title).toBe('shown');
	});

	it('asks in Report only what the selection can do there', async () => {
		const { app, asked, settle } = make();
		app.go('report');
		await settle();
		asked.length = 0;
		pick(app, 'H');
		await settle();
		expect(asked).toEqual(['project.actions']);
	});

	it('is not read again on the way back when nothing was picked meanwhile', async () => {
		const { app, asked, settle } = make();
		app.go(ANALYSIS);
		pick(app, 'H');
		await settle();
		asked.length = 0;
		app.analyze.catchUp();
		await settle();
		expect(asked).toEqual([]);
	});
});

describe('a double-click in the tree', () => {
	it('opens data in Analysis and a report in Report', () => {
		const { app } = make();
		app.go('acquire');
		app.openFromTree('H');
		expect(app.workspace).toBe(ANALYSIS);
		app.openFromTree('R');
		expect(app.workspace).toBe('report');
	});

	it('shows data in Analysis from Analysis too, and never starts a rename', () => {
		const { app } = make();
		app.go(ANALYSIS);
		app.openFromTree('H');
		expect([app.workspace, app.project.renaming]).toEqual([ANALYSIS, null]);
		app.openFromTree('R');
		expect(app.workspace).toBe('report');
	});

	it('is what every object row does, with its menu on a right click', () => {
		// a double-click cannot be made on a page drawn on the server, so the row's own words are read
		const row = TREE.match(/<div class="row"[^\n]*data-testid="object-[^\n]*/)?.[0] ?? '';
		expect(row).toContain('ondblclick={() => app.openFromTree(o.name)}');
		expect(row).toContain('oncontextmenu=');
	});

	it('leaves the screen of a live run where it is, and says so', () => {
		const { app } = make();
		app.go('acquire');
		vi.spyOn(app, 'runOnScreen', 'get').mockReturnValue(true);
		app.openFromTree('H');
		expect(app.workspace).toBe('acquire');
		expect(app.project.notOpened).toMatch(/^H is selected\. It opens once the run has ended/);
		pick(app, 'G');
		expect(app.project.notOpened).toBeNull();
	});
});

describe('a run on show, for which the project folds itself', () => {
	it('is the Run step of a test, or its live screen, in Acquire and nowhere else', () => {
		const { app } = make();
		app.go('acquire');
		const screen = vi.spyOn(app.tests, 'screen', 'get').mockReturnValue('random');
		expect(app.runShowing).toBe(false);
		app.acquire.tab = 'live';
		expect(app.runShowing).toBe(true);
		app.go(ANALYSIS);
		expect(app.runShowing).toBe(false);
		app.go('acquire');
		screen.mockReturnValue('sine');
		expect(app.runShowing).toBe(false);
		app.sine.step = 'run';
		expect(app.runShowing).toBe(true);
		app.sine.step = 'setup';
		vi.spyOn(app, 'runOnScreen', 'get').mockReturnValue(true);
		expect(app.runShowing).toBe(true);
	});
});
