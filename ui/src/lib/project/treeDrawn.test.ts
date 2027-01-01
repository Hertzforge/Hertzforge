/** The project pane as it is drawn over a project with tests: each object once, a run's end and source in words, and what can be started. */
import { render } from 'svelte/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import { setRunInProject, type RunInProject } from '$lib/acquire/runInProject.svelte';
import TestLine from '$lib/acquire/TestLine.svelte';
import { MockProject } from '$lib/protocol/mock/project';
import type { ProjectSummary } from '$lib/protocol/types';
import SIMULATE from '$lib/workspaces/Simulate.svelte?raw';
import HeldRuns from './HeldRuns.svelte';
import ProjectPanel from './ProjectPanel.svelte';
import { runKey, testKey } from './testTree';
import { treeOpen } from './treeOpen.svelte';

async function qual(control = 'ws://127.0.0.1:1') {
	const app = new AppState(readConfig(`?analysis=ws://127.0.0.1:1&control=${control}`));
	const { project } = (await new MockProject().methods['project.open']({ path: '/Projects/Bracket/Bracket Qual.hforge' }, {} as never)) as { project: ProjectSummary };
	Object.defineProperty(app.analysis, 'isOpen', { get: () => true, configurable: true });
	app.project.summary = project;
	return app;
}
const html = (component: unknown, props: object) => render(component as never, { props: props as never }).body.replace(/<!--[^]*?-->/g, '');
const drawn = (app: AppState) => html(ProjectPanel, { app });
const said = (html: string) => html.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ');
const rows = (body: string) => [...body.matchAll(/data-testid="object-([^"]*)"/g)].map((m) => m[1]);

afterEach(() => {
	for (const key of open.splice(0)) treeOpen.toggle(key);
	setRunInProject(null);
});
const open: string[] = [];
const toggle = (key: string) => (treeOpen.toggle(key), open.push(key));

describe('the tree of a project with tests', () => {
	it('draws every object once with all of it open, and a closed run or test without what is in it', async () => {
		const app = await qual();
		const all = app.project.summary!.objects.map((o) => o.name).sort();
		const runs = [...app.project.summary!.tests!.flatMap((t) => t.runs), ...app.project.summary!.runs!];
		expect(rows(drawn(app)).length).toBe(all.length - runs.reduce((n, r) => n + r.objects.length - 1, 0));
		for (const r of runs) toggle(runKey(r.record));
		expect(rows(drawn(app)).sort()).toEqual(all);
		toggle(testKey('mock-x'));
		expect(rows(drawn(app))).not.toContain('Random Setup');
	});

	it('shows a result under its run without the number the project gave it, which the tooltip, a screen reader and the rename box have', async () => {
		const app = await qual();
		const mine = (body: string) => body.slice(body.indexOf('data-testid="object-control_psd (2)"')).split('role="treeitem"')[0];
		for (const r of app.project.summary!.tests!.flatMap((t) => t.runs)) toggle(runKey(r.record));
		app.project.pick(['control_psd (2)']);
		const row = mine(drawn(app));
		expect(row).toMatch(/^[^>]*title="control_psd \(2\)"/);
		expect(row).toMatch(/<span class="name[^>]*>Control PSD<\/span>\s*<span class="visually-hidden">\s*\(2\)<\/span>/);
		expect(row).toContain('aria-label="Control PSD (2) menu"');
		app.project.renaming = 'control_psd (2)';
		expect(mine(drawn(app))).toContain('aria-label="New name for Control PSD (2)"');
	});

	it('says of a run how it ended, and SIM or HARDWARE, in words', async () => {
		const words = said(drawn(await qual()));
		for (const each of [/Run 1 Aborted SIM/, /Run 2 Stopped SIM/, /Run 3 Complete SIM/, /Run 1 Complete HARDWARE/, /Shipping Survey Complete HARDWARE/]) expect(words).toMatch(each);
	});

	it('lists a long recording left in the run folder with its length and size, under its run', async () => {
		const app = await qual();
		expect(drawn(app)).not.toContain('bring-in-');
		toggle(runKey(app.project.summary!.tests![0].runs[2].record));
		expect(said(drawn(app))).toMatch(/Inputs, left in the run folder 1 h, 4 channels, 2\.95 GB Bring In/);
	});

	it('starts a test from the pane, but where there is no control service', async () => {
		expect(drawn(await qual())).toMatch(/data-testid="new-test"[^>]*aria-disabled="false"/);
		expect(drawn(await qual('none'))).not.toContain('new-test');
		const live = await qual();
		vi.spyOn(live.tests, 'live', 'get').mockReturnValue('random');
		expect(drawn(live)).toMatch(/data-testid="new-test"[^>]*aria-disabled="true"[^>]*title="A run is live\./);
	});

	it('offers a run that is not in the project, with why', async () => {
		const app = await qual();
		const run = { folder: '/data/a run', screen: 'random' as const, module: 'random' as const, test: null, home: { opened: 'x', file: '/Projects/Other.hforge', title: 'Other' }, page: '', at: '', state: 'waiting' as const };
		app.projectTests.waiting = [run];
		expect(said(drawn(app))).toMatch(/1 run made in Other waits for it\. a run Open Other Add to This Project Leave Out/);
		app.projectTests.waiting = [run, { ...run, folder: '/data/b run' }];
		expect(said(drawn(app))).toMatch(/2 runs made in Other wait for it\. a run b run Open Other Add to This Project Leave Out/);
		// one that is live says where it goes, and one of this project's own why it is not in it
		app.projectTests.waiting = [{ ...run, state: 'live' }];
		expect(said(drawn(app))).toMatch(/The run that is live was started in Other\. It is added there once it has ended\. a run Open Other (?!Add|Leave)/);
		app.projectTests.waiting = [{ ...run, home: { ...app.project.summary!, opened: app.project.summary!.opened! }, state: 'refused', why: 'It cannot be read.' }];
		expect(said(drawn(app))).toMatch(/A Random run is not in the project\. It cannot be read\. a run Try Again Leave Out/);
	});

	it('does not offer to open the file that is open: it says why the run is not in it', async () => {
		const app = await qual();
		const { file, title } = app.project.summary!;
		const run = { folder: '/data/a run', screen: 'random' as const, module: 'random' as const, test: null, home: { opened: 'x', id: 'x', file, title }, page: '', at: '', state: 'waiting' as const };
		app.projectTests.waiting = [run];
		expect(said(drawn(app))).toMatch(/1 run made in Bracket Qual waits for it\. a run Bracket Qual\.hforge holds another project now\. If Bracket Qual has another name, open it under that and add what waits there\. It can be added to any other project too, or left out\. Add to This Project Leave Out/);
		app.projectTests.waiting = [{ ...run, home: { ...run.home, idNew: true } }];
		expect(said(drawn(app))).toMatch(/Bracket Qual is from before projects could be told apart\. Add to This Project if this is the one\. Add to This Project Leave Out/);
	});

	it('says that the file may be the project something waits for, or a copy of it, with one button for its own test', async () => {
		const app = await qual();
		const { id } = app.project.summary!;
		const home = { opened: 'x', id, file: '/Projects/Old Name.hforge', title: 'Old Name' };
		const run = { folder: '/data/a run', screen: 'random' as const, module: 'random' as const, test: 'mock-x', home, page: '', at: '', state: 'waiting' as const };
		app.projectTests.waiting = [run];
		expect(said(drawn(app))).toMatch(/1 run made in Old Name waits for it\. a run This file may be Old Name under another name, or a copy of it\. Add to Random, X Axis Leave Out/);
		app.projectTests.setups = [{ id: '1', module: 'random' as const, test: 'mock-x', home, page: '', setup: {} as never }];
		expect(said(drawn(app))).toMatch(/or a copy of it\. Replace the Setup of Random, X Axis and Add the Run Leave Out/);
		app.projectTests.setups = [];
		app.projectTests.waiting = [{ ...run, test: 'gone' }];
		expect(said(drawn(app))).toMatch(/or a copy of it\. Add to This Project Leave Out/);
	});

	it('says that the setup of a test changed since one was applied, with a button that puts that over it', async () => {
		const app = await qual();
		const { opened = '' } = app.project.summary!;
		const s = { id: '1', module: 'random' as const, test: 'mock-x', home: { ...app.project.summary!, opened }, page: '', setup: {} as never, over: 'then' };
		app.projectTests.setups = [{ ...s, clash: { opened, mark: 'now' } }];
		expect(said(drawn(app))).toMatch(/Random setup: The setup of Random, X Axis in Bracket Qual has changed since this one was applied, so this one was not saved over it\. Replace the Setup of Random, X Axis Leave Out/);
		// said of another opening, it is asked of this one again
		app.projectTests.setups = [{ ...s, clash: { opened: 'before', mark: 'now' } }];
		expect(said(drawn(app))).not.toContain('Replace the Setup');
	});

	it('lists a few of what waits and folds the rest, on the landing page too', async () => {
		const app = await qual();
		const home = { opened: 'x', id: 'x', file: '/Projects/Other.hforge', title: 'Other' };
		const of = (n: number, over: object = {}) => ({ folder: `/data/run-${n}`, screen: 'random' as const, module: 'random' as const, test: null, home, page: '', at: '', state: 'waiting' as const, ...over });
		app.projectTests.waiting = Array.from({ length: 30 }, (_, n) => of(n));
		const landing = () => said(html(HeldRuns, { app, landing: true }));
		expect(said(drawn(app))).toMatch(/30 runs made in Other wait for it\. run-0 run-1 run-2 27 More Runs Open Other/);
		expect(landing()).toMatch(/run-2 27 More Runs Open Other Leave Out/);
		app.projectTests.waiting = Array.from({ length: 5 }, (_, n) => of(n, { home: null }));
		expect(landing()).toMatch(/run-0 Leave Out .*run-1 Leave Out .*run-2 Leave Out 2 More Waiting\s*$/);
		app.projectTests.waiting = Array.from({ length: 3 }, (_, n) => of(n));
		expect(landing()).not.toContain('More');
	});

	it('says that the list of what waits cannot be kept, or was damaged', async () => {
		const app = await qual();
		const runs = (app.projectTests as unknown as { runsOwed: { trouble: string | null } }).runsOwed;
		runs.trouble = 'full';
		expect(said(drawn(app))).toMatch(/This browser has no room to keep the list .* Every run is safe in its folder\./);
		runs.trouble = 'damaged';
		expect(said(drawn(app))).toMatch(/was damaged and was made again\. Some may be missing from it\./);
		app.projectTests.trouble!.heard!();
		expect(drawn(app)).not.toContain('held-trouble');
	});

	it('offers a setup that waits for its project beside the runs that do, and one that waits for the service', async () => {
		const app = await qual();
		const home = { opened: 'x', file: '/Projects/Other.hforge', title: 'Other' };
		const setup = { id: '1', module: 'random' as const, test: null, home, page: '', setup: {} as never };
		const run = { folder: '/data/a run', screen: 'random' as const, module: 'random' as const, test: null, home, page: '', at: '', state: 'waiting' as const };
		app.projectTests.setups = [setup];
		expect(said(drawn(app))).toMatch(/1 setup applied in Other waits for it\. Random setup Open Other Add to This Project Leave Out/);
		app.projectTests.setups = [setup, { ...setup, id: '2', module: 'series', setup: undefined, series: 'Qual Series' }];
		app.projectTests.waiting = [run];
		expect(said(drawn(app))).toMatch(/2 setups applied in Other wait for it\. Random setup Test series Qual Series 1 run made in Other waits for it\. a run Open Other Add to This Project Leave Out/);
		app.projectTests.waiting = [];
		app.projectTests.setups = [{ ...setup, home: { ...app.project.summary!, opened: app.project.summary!.opened! } }];
		vi.spyOn(app.analysis, 'isOpen', 'get').mockReturnValue(false);
		expect(said(drawn(app))).toMatch(/Random setup: It is not in the project yet: the analysis service is not answering\. It is saved in Bracket Qual once the service is back\. Leave Out/);
	});

	it('gives every row its level, and nothing stands in the tree that is no row of it', async () => {
		const app = await qual();
		app.project.summary = { ...app.project.summary!, tests: [...app.project.summary!.tests!, { ...app.project.summary!.tests![0], id: 'empty', name: 'Empty', setup: null, table: null, runs: [] }, { ...app.project.summary!.tests![0], id: 'alike', name: 'Alike', runs: [] }] };
		const run = app.project.summary!.tests![0].runs[2];
		toggle(runKey(run.record));
		const body = drawn(app);
		const items = body.match(/<[a-z]+[^>]*role="treeitem"[^>]*>/g)!;
		expect(items.filter((t) => !/aria-level="[1-9]"/.test(t))).toEqual([]);
		const level = (id: string) => Number(/aria-level="(\d)"/.exec(items.find((t) => t.includes(`data-testid="${id}"`))!)?.[1]);
		expect([level('tree-section'), level('test-mock-x'), level('object-Random Setup'), level(`object-${run.record}`), level(`object-${run.objects[0]}`), level(`left:${run.record}:${run.left[0].name}`)]).toEqual([1, 2, 3, 3, 4, 4]);
		// each line of the tree is a row, a group of rows, or is passed over
		const lines = body.match(/<(?:h\d|p|div)[^>]*class="[^"]*(?:tree-section|aside-row|left|group-words)[ "][^>]*>/g)!;
		expect(lines.length).toBeGreaterThan(5);
		expect(lines.filter((t) => !/role="(treeitem|none)"/.test(t))).toEqual([]);
	});

	it('does not flash that the project is looked for, and holds what opens one from the start', async () => {
		const app = await qual();
		app.project.summary = null;
		const at = (waited: number) => ((app.project as unknown as { claim: unknown }).claim = { title: '', doing: '', unsaved: false, waited });
		at(0);
		expect(drawn(app)).not.toContain('Looking for the project');
		expect(drawn(app)).toMatch(/data-testid="panel-open"[^>]* disabled/);
		at(0.5);
		expect(drawn(app)).toContain('Looking for the project of this page');
	});

	it('says of a setup which run it was changed after', async () => {
		const app = await qual();
		const [test, ...rest] = app.project.summary!.tests!;
		expect(drawn(app)).not.toContain('setup-changed');
		app.project.summary = { ...app.project.summary!, tests: [{ ...test, changed_since: test.runs[1].record }, ...rest] };
		expect(said(drawn(app))).toMatch(/Setup changed since Run 2/);
	});

	it('holds what opens a box while a run is live, with the reason', async () => {
		const app = await qual();
		expect(drawn(app)).toMatch(/data-testid="tree-import"[^>]*aria-disabled="false"/);
		vi.spyOn(app.tests, 'live', 'get').mockReturnValue('random');
		expect(drawn(app)).toMatch(/data-testid="tree-import"[^>]*aria-disabled="true"[^>]*title="A run is live, and nothing is asked over it\. Files can be imported once it has ended\."/);
	});

	it('keeps the room of the line that says why nothing opened, so that no row moves as it comes and goes', async () => {
		const app = await qual();
		const line = () => /<div class="told[^>]*role="status"[^>]*>/.exec(drawn(app));
		expect(line()).not.toBeNull();
		app.project.notOpened = 'It opens once the run has ended.';
		const body = drawn(app);
		expect(body.indexOf('data-testid="tree-said"')).toBeGreaterThan(body.lastIndexOf('data-testid="object-'));
	});
});

describe('the run controls', () => {
	it('say the test the run is in, and what became of the run', () => {
		const line = (over: Partial<RunInProject>) => {
			setRunInProject({ testLine: () => 'Random, X Axis, saved in Bracket Qual', runLine: () => null, ...over });
			return html(TestLine, { host: {} }).replace(/<[^>]*>/g, '');
		};
		expect(line({})).toContain('Random, X Axis, saved in Bracket Qual');
		expect(line({ runLine: () => ({ tone: 'warn', text: 'It cannot be read.', again: { label: 'Try Again', act: () => {} } }) })).toMatch(/Not Added\. It cannot be read\. Try Again/);
		// a store of no project's says nothing
		expect(line({ testLine: () => null }).trim()).toBe('');
		// with no project from the service yet, the run still says that it waits
		expect(line({ testLine: () => null, runLine: () => ({ tone: 'warn', text: 'The analysis service is not answering.' }) })).toMatch(/Not Added\. The analysis service is not answering\./);
	});
});

it('takes the project as the Simulate frame left it, from that frame only', () => {
	const hears = SIMULATE.slice(SIMULATE.indexOf('const hear ='), SIMULATE.indexOf("addEventListener('message'"));
	expect(hears.indexOf('e.source !== frame?.contentWindow')).toBeGreaterThan(0);
	expect(hears.indexOf("'project-changed'")).toBeGreaterThan(hears.indexOf('e.source !== frame?.contentWindow'));
	expect(hears).toContain('app.project.apply(e.data.project');
});
