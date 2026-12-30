/**
 * The project's tests over the shell's own state: the test each screen works in, Apply Setup saved
 * there, and a run that ends added once, by the window that has the station, with the analysis
 * service there or away. The mock's project answers for the service; the runs are given by hand.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SETUP_MODULES, type SetupModule } from '$lib/acquire/setupFiles/setupFile';
import type { TestTypeId } from '$lib/acquire/testTypes.svelte';
import type { RunStores } from '$lib/app/liveRun';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import { ANALYSIS } from '$lib/app/workspaces';
import { RequestError } from '$lib/protocol/client.svelte';
import { MockProject } from '$lib/protocol/mock/project';
import type { ProjectSummary } from '$lib/protocol/types';
import { moduleOf, ProjectTests, sameFolder, screenFor } from './projectTests.svelte';

const QUAL = '/Projects/Bracket/Bracket Qual.hforge';
const FOLDER = '/data/20260301-091400_random_r-0100';

function shelf(): Storage {
	const held = new Map<string, string>();
	return { getItem: (k: string) => held.get(k) ?? null, setItem: (k: string, v: string) => void held.set(k, v), removeItem: (k: string) => void held.delete(k) } as unknown as Storage;
}

/** A window: its own state and page, over a service and a store the test may share with another window. */
function window_({ project = new MockProject(), storage = shelf(), page = 'one', controls = true } = {}) {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
	const it_ = { away: false, refuse: null as string | null, controls, confirmed: true, key: 'typed', unfinished: 0 };
	const asked: [string, Record<string, unknown>][] = [];
	const questions: string[] = [];
	(app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown> = {}) => {
		if (it_.away) throw new RequestError('offline', 'the analysis service is not connected', method);
		asked.push([method, params]);
		if (method === 'project.actions') return { table: { kinds: [], rows: [], more: [] } };
		if (method === it_.refuse) throw new RequestError('refused', 'it cannot be read.', method);
		if (method === 'runs.delete') return { complete: it_.unfinished-- <= 0 };
		return structuredClone(await project.methods[method]?.(params, {} as never)) ?? {};
	};
	Object.defineProperty(app.analysis, 'isOpen', { get: () => !it_.away });
	Object.defineProperty(app.acquire, 'isController', { get: () => it_.controls });
	app.catalog = { operations: [] } as never;
	const runs = Object.fromEntries(['random', 'sine', 'shock', 'srs', 'mimo_random'].map((id) => [id, { isLive: false, run: null as unknown }])) as Record<string, { isLive: boolean; run: unknown }>;
	vi.spyOn(app, 'runs', 'get').mockReturnValue(runs as unknown as RunStores);
	const tests = new ProjectTests(app, {
		storage,
		page,
		keyOf: () => it_.key,
		filesOf: (() => ({ host: { protocol: () => 'sds/1', table: () => ({ rows: null }), rows: () => [{ index: 0 }, { index: 1 }], title: () => 'Draft' }, origin: { recorded: { kind: 'typed' } } })) as never,
		pause: async () => {},
		confirm: async (question: string) => (questions.push(question), it_.confirmed)
	});
	(app as { projectTests: ProjectTests }).projectTests = tests;
	const open = async (path = QUAL) => app.project.apply(((await project.methods['project.open']({ path }, {} as never)) as { project: ProjectSummary }).project);
	/** A run is live on `screen`, then has ended. */
	const live = (folder = FOLDER, screen = 'random') => {
		runs[screen] = { isLive: true, run: { state: 'running', record: { folder } } };
		tests.see();
	};
	const end = async (screen = 'random') => {
		runs[screen] = { ...runs[screen], isLive: false };
		tests.see();
		await tests.settle();
	};
	const count = (method: string) => asked.filter(([m]) => m === method).length;
	const sent = (method: string) => asked.filter(([m]) => m === method).at(-1)?.[1];
	return { app, tests, project, storage, asked, questions, runs, open, live, end, count, sent, set: it_ };
}
const runsOf = (app: AppState, id: string) => app.project.summary!.tests!.find((t) => t.id === id)!.runs;

beforeEach(() => vi.restoreAllMocks());

describe('Apply Setup', () => {
	it('saves the setup and the table in the test on screen, in a new one where there is none, and the project is not saved by it', async () => {
		const w = window_();
		await w.open();
		w.tests.applied('random', { sample_rate_hz: 4096 }, 'typed');
		await w.tests.settle();
		const made = w.tests.at('random')!;
		expect([made.name, made.setup !== null, made.table !== null]).toEqual(['Random', true, true]);
		expect(w.sent('project.apply_setup')).not.toHaveProperty('test');
		w.tests.place('random', 'mock-x');
		w.tests.applied('random', { sample_rate_hz: 8192 }, 'typed');
		await w.tests.settle();
		expect(w.sent('project.apply_setup')).toMatchObject({ test: 'mock-x', setup: { module: 'random', config: { sample_rate_hz: 8192 } }, channels: [{ index: 0 }, { index: 1 }] });
		expect(w.app.project.summary!.modified).toBe(true);
		expect(w.count('project.save')).toBe(0);
	});

	it('says whether what is typed is what the test holds', async () => {
		const w = window_();
		await w.open();
		expect(w.tests.line('random')).toBe('In no test of the project yet. Apply Setup makes one.');
		w.tests.place('random', 'mock-x');
		expect(w.tests.line('random')).toBe('Random, X Axis, in Bracket Qual');
		w.tests.applied('random', {}, 'typed');
		await w.tests.settle();
		expect(w.tests.line('random')).toBe('Random, X Axis, saved in Bracket Qual');
		w.set.key = 'typed over';
		expect(w.tests.line('random')).toBe('Random, X Axis, in Bracket Qual. The setup has changes that Apply Setup saves.');
	});

	it('says a save that was refused, and that the setup is applied all the same', async () => {
		const w = window_();
		await w.open();
		w.set.refuse = 'project.apply_setup';
		expect(() => w.tests.applied('random', {}, 'typed')).not.toThrow();
		await w.tests.settle();
		expect(w.tests.setupTold.random).toEqual({ tone: 'warn', text: 'The setup is applied. It was not saved in the project: it cannot be read.' });
		w.set.refuse = null;
		w.tests.applied('random', {}, 'typed');
		await w.tests.settle();
		expect(w.tests.setupTold.random).toBeUndefined();
	});

	it('keeps the last setup applied while the analysis service is away, and saves it once', async () => {
		const w = window_();
		await w.open();
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		w.tests.applied('random', { n: 2 }, 'b');
		await w.tests.settle();
		expect(w.tests.setupTold.random?.text).toMatch(/^The setup is applied\. It is not in the project yet: the analysis service is not answering/);
		w.set.away = false;
		expect(w.tests.due).toBe(true);
		await w.tests.settle();
		await w.tests.settle();
		expect([w.count('project.apply_setup'), (w.sent('project.apply_setup')!.setup as { config: unknown }).config, w.tests.due]).toEqual([1, { n: 2 }, false]);
	});

	/** Each store's own Apply Setup, with the control service's answer given: the project hears of it after, and never instead. */
	it.each([...SETUP_MODULES])('of %s is told to the project once the control service has taken it, and not when it refused', async (module: SetupModule) => {
		const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
		const store = app.runs[screenFor(module) as keyof RunStores] as unknown as Record<string, unknown>;
		const heard: string[] = [];
		app.acquire.applied = (m) => void heard.push(m);
		app.acquire.standNow = undefined as never;
		Object.defineProperty(app.acquire, 'tableDirty', { get: () => false });
		Object.defineProperty(store, 'actions', { get: () => ({ apply: { enabled: true } }) });
		for (const name of ['wire', 'config']) if (name in store) Object.defineProperty(store, name, { get: () => ({ module }) });
		// a Model Finder's reference is read from its file as it is applied
		if ('references' in store) Object.assign(store, { references: async () => ({ list: [], errors: [] }), onStatus: () => {} });
		let answer: unknown = null;
		store.act = async () => answer;
		const apply = () => (store.apply as () => Promise<boolean>)();
		expect([await apply(), heard]).toEqual([false, []]);
		answer = { state: { run_id: 'r-1', state: 'configured' }, validation: { errors: [], warnings: [] }, derived: {}, check: {} };
		expect([await apply(), heard]).toEqual([true, [module]]);
	});

	it('is what the window listens for, and a series that was loaded has a test of its own', async () => {
		const w = window_();
		await w.open();
		const applied = vi.spyOn(w.tests, 'applied').mockImplementation(() => {});
		w.app.acquire.applied!('sine', {}, 'k');
		expect(applied).toHaveBeenCalledWith('sine', {}, 'k');
		await w.tests.seriesLoaded('Qual Series');
		await w.tests.seriesLoaded('Qual Series');
		expect(w.app.project.summary!.tests!.filter((t) => t.module === 'series').map((t) => t.name)).toEqual(['Qual Series']);
		expect(w.tests.at('series')?.name).toBe('Qual Series');
	});
});

describe('a run that ends while the connection to the analysis service is broken', () => {
	/** A window whose service gives each connection a blank project of its own, and keeps the one of a connection that broke until the page claims it. */
	async function broken() {
		const w = window_();
		const { app, project } = w;
		const claim = { gate: Promise.resolve(), gone: false };
		const real = project.methods['project.claim'];
		project.methods['project.claim'] = async (params, conn) => {
			await claim.gate;
			return claim.gone ? { project: null } : real(params, conn);
		};
		const drop = () => {
			w.set.away = true;
			(project as unknown as { open: ProjectSummary | null }).open = null;
		};
		const back = () => {
			w.set.away = false;
			app.analysis.opens += 1;
		};
		back();
		await app.project.connected();
		await w.open();
		const inTree = () => (app.project.summary?.tests ?? []).flatMap((t) => t.runs).filter((r) => sameFolder(r.run_folder ?? '', FOLDER)).length;
		return { ...w, claim, drop, back, inTree };
	}

	it('is not added before the page has its project back, and then is, to that project and once', async () => {
		const w = await broken();
		w.live();
		w.drop();
		await w.end();
		expect(w.tests.waiting.map((r) => r.state)).toEqual(['waiting']);
		let answer = () => {};
		w.claim.gate = new Promise((resolve) => (answer = resolve));
		w.back();
		// the page still shows the project of the connection before, and this one has not named itself
		expect([w.app.project.summary?.title, w.tests.due]).toEqual(['Bracket Qual', false]);
		await w.tests.settle();
		const claimed = w.app.project.connected();
		expect(w.tests.due).toBe(false);
		await w.tests.settle();
		expect(w.count('project.add_run')).toBe(0);
		expect(w.tests.waiting).toHaveLength(1);
		answer();
		await claimed;
		expect(w.tests.due).toBe(true);
		await w.tests.settle();
		await w.tests.settle();
		expect([w.count('project.add_run'), w.inTree(), w.tests.waiting.length, w.app.project.summary?.title]).toEqual([1, 1, 0, 'Bracket Qual']);
	});

	it('holds a setup applied meanwhile for that project too', async () => {
		const w = await broken();
		w.drop();
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		w.back();
		await w.tests.settle();
		expect(w.count('project.apply_setup')).toBe(0);
		await w.app.project.connected();
		await w.tests.settle();
		expect([w.count('project.apply_setup'), w.app.project.summary?.title]).toEqual([1, 'Bracket Qual']);
	});

	it('waits too when the connection breaks and comes back while its folder is being finished', async () => {
		const w = await broken();
		w.live();
		const real = w.app.analysis.request.bind(w.app.analysis);
		let claimed: Promise<void> | null = null;
		(w.app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown>) => {
			const res = await real(method, params);
			if (method === 'runs.delete' && !claimed) {
				w.drop();
				w.back();
				let answer = () => {};
				w.claim.gate = new Promise((resolve) => (answer = resolve));
				claimed = w.app.project.connected();
				setTimeout(answer, 5);
			}
			return res;
		};
		await w.end();
		await claimed;
		expect([w.count('project.add_run'), w.tests.waiting.length]).toEqual([0, 1]);
		await w.tests.settle();
		expect([w.count('project.add_run'), w.inTree(), w.tests.waiting.length]).toEqual([1, 1, 0]);
	});

	it('stays in the list, and out of a blank project, where the service no longer holds the one it was made in', async () => {
		const w = await broken();
		w.live();
		w.drop();
		await w.end();
		w.claim.gone = true;
		w.back();
		await w.app.project.connected();
		await w.tests.settle();
		expect([w.count('project.add_run'), w.tests.held.length]).toEqual([0, 1]);
		await w.open();
		await w.tests.settle();
		expect([w.count('project.add_run'), w.inTree(), w.tests.waiting.length]).toEqual([1, 1, 0]);
	});
});

describe('a run that ends', () => {
	it('goes to the test it ran in, once, and nothing leaves the screen', async () => {
		const w = window_();
		await w.open();
		w.tests.place('random', 'mock-x');
		w.app.go('acquire');
		w.live();
		expect(w.count('project.add_run')).toBe(0);
		// the operator turned to another test as it ran: the run is still the first one's
		w.tests.place('random', 'mock-other');
		await w.end();
		await w.end();
		w.tests.see();
		await w.tests.settle();
		expect([w.count('project.add_run'), w.sent('project.add_run')]).toEqual([1, { path: FOLDER, test: 'mock-x' }]);
		expect(runsOf(w.app, 'mock-x')).toHaveLength(4);
		expect([w.app.workspace, w.app.project.selection.objects, w.app.project.summary!.modified]).toEqual(['acquire', [], true]);
		expect(w.tests.runLine(w.runs.random)).toEqual({ tone: 'pass', text: 'Added to Random, X Axis as Run 4. The project is not saved yet.' });
	});

	it('is read once the control service has finished its folder, and not before; nothing is deleted to learn it', async () => {
		const w = window_();
		await w.open();
		w.set.unfinished = 3;
		w.live();
		await w.end();
		const order = w.asked.filter(([m]) => /^runs|add_run/.test(m));
		expect(order.map(([m]) => m)).toEqual([...Array(4).fill('runs.delete'), 'project.add_run']);
		for (const [, params] of order.slice(0, 4)) expect(params).toEqual({ folder: FOLDER, dry_run: true, not_live: true });
	});

	it('is added all the same where its folder never says that it ended', async () => {
		const w = window_();
		await w.open();
		w.set.unfinished = Infinity;
		w.live();
		await w.end();
		expect([w.count('runs.delete'), w.count('project.add_run')]).toEqual([80, 1]);
	});

	it('is added to an empty project, and never opened in place of it', async () => {
		const w = window_();
		const empty = (await w.project.methods['project.new']({}, {} as never)) as { project: ProjectSummary };
		w.app.project.apply(empty.project);
		w.live();
		await w.end();
		expect(w.asked.map(([m]) => m).filter((m) => /open|import|new$/.test(m))).toEqual([]);
		expect(w.app.project.summary!.tests!.map((t) => [t.name, t.runs.length])).toEqual([['Random', 1]]);
	});

	it('is the window\'s that holds control, and no other window adds it', async () => {
		const project = new MockProject(), storage = shelf();
		const holds = window_({ project, storage, page: 'one' });
		const looks = window_({ project, storage, page: 'two', controls: false });
		await holds.open();
		await looks.open();
		for (const w of [holds, looks]) w.live();
		for (const w of [looks, holds]) await w.end();
		await looks.tests.settle();
		expect([holds.count('project.add_run'), looks.count('project.add_run')]).toEqual([1, 0]);
	});

	it('goes with the control where another window took it as the run went on', async () => {
		const project = new MockProject(), storage = shelf();
		const first = window_({ project, storage, page: 'one' });
		const then = window_({ project, storage, page: 'two', controls: false });
		await first.open();
		await then.open();
		for (const w of [first, then]) w.live();
		first.set.controls = false;
		vi.spyOn(first.app.acquire, 'session', 'get').mockReturnValue({ controller: { present: true } } as never);
		then.set.controls = true;
		then.live();
		for (const w of [first, then]) await w.end();
		await first.tests.settle();
		expect([first.count('project.add_run'), then.count('project.add_run'), first.tests.waiting]).toEqual([0, 1, []]);
	});

	it('that nobody is told of is not added: a page that opens after it ended knows nothing of it', async () => {
		const w = window_();
		await w.open();
		w.runs.random = { isLive: false, run: { state: 'complete', record: { folder: FOLDER } } };
		w.tests.see();
		await w.tests.settle();
		expect(w.count('project.add_run')).toBe(0);
	});

	it('waits for a service that is away, through a reload, and is added when it is back', async () => {
		const project = new MockProject(), storage = shelf();
		const before = window_({ project, storage, page: 'one' });
		await before.open();
		before.tests.place('random', 'mock-x');
		before.live();
		before.set.away = true;
		await before.end();
		expect(before.tests.runLine(before.runs.random)).toEqual({ tone: 'warn', text: 'The analysis service is not answering. The run is safe in its folder, and is added once the service is back.' });
		// the page is loaded again: another page of the same window's storage
		const after = window_({ project, storage, page: 'three' });
		expect(after.tests.waiting.map((r) => [r.folder, r.state])).toEqual([[FOLDER, 'waiting']]);
		expect(after.tests.due).toBe(false);
		after.app.project.apply(before.app.project.summary!);
		expect(after.tests.due).toBe(true);
		await after.tests.settle();
		expect([after.count('project.add_run'), after.sent('project.add_run'), after.tests.waiting]).toEqual([1, { path: FOLDER, test: 'mock-x' }, []]);
		// and the next page has nothing to do
		expect(window_({ project, storage, page: 'four' }).tests.waiting).toEqual([]);
	});

	it('that was live as the page was loaded again is added all the same', async () => {
		const project = new MockProject(), storage = shelf();
		const before = window_({ project, storage, page: 'one' });
		await before.open();
		before.live();
		const after = window_({ project, storage, page: 'two' });
		await after.open();
		after.live();
		await after.end();
		expect(after.count('project.add_run')).toBe(1);
	});

	it('that the service refuses says why, and is tried again when asked', async () => {
		const w = window_();
		await w.open();
		w.set.refuse = 'project.add_run';
		w.live();
		await w.end();
		const line = w.tests.runLine(w.runs.random)!;
		expect([line.tone, line.text, line.again?.label]).toEqual(['warn', 'it cannot be read.', 'Try Again']);
		expect(w.tests.held.map((r) => r.folder)).toEqual([FOLDER]);
		await w.tests.settle();
		expect(w.count('project.add_run')).toBe(1);
		w.set.refuse = null;
		await w.tests.again(FOLDER);
		expect([w.count('project.add_run'), w.tests.held]).toEqual([2, []]);
	});

	it('goes into no other project by itself: it is offered there', async () => {
		const w = window_();
		await w.open();
		w.live();
		w.set.away = true;
		await w.end();
		w.set.away = false;
		w.app.project.apply({ ...w.app.project.summary!, file: '/Projects/Other.hforge', title: 'Other', tests: [], runs: [], objects: [] });
		await w.tests.settle();
		expect([w.count('project.add_run'), w.tests.due]).toEqual([0, false]);
		expect(w.tests.runLine(w.runs.random)).toMatchObject({ text: 'It was run in Bracket Qual, which is not the project open now. The run is safe in its folder.', again: { label: 'Add to This Project' } });
		w.tests.letGo(FOLDER);
		expect(w.tests.held).toEqual([]);
	});

	it('is found again whatever way its folder is written', () => {
		expect([sameFolder('C:\\data\\run\\', 'C:/data/run'), sameFolder('/data/a', '/data/b')]).toEqual([true, false]);
	});

	it('asks an unnamed project for its name once it is in it, and not before', async () => {
		const w = window_();
		const empty = (await w.project.methods['project.new']({}, {} as never)) as { project: ProjectSummary };
		w.app.project.apply(empty.project);
		const asks = vi.spyOn(w.app.project, 'runEnded').mockImplementation(() => void expect(w.count('project.add_run')).toBe(1));
		w.live();
		expect(asks).not.toHaveBeenCalled();
		await w.end();
		await vi.waitFor(() => expect(asks).toHaveBeenCalledTimes(1));
	});
});

describe('Open in Analysis', () => {
	it('picks the run the project has, and adds the one it does not', async () => {
		const w = window_();
		await w.open();
		w.live();
		await w.end();
		const names = await w.tests.bring(`${FOLDER}/`);
		expect([w.count('project.add_run'), names, w.app.project.selection.objects]).toEqual([1, w.tests.runIn(FOLDER)!.objects, names]);
		const other = '/data/20260301-100000_sine_r-0101';
		expect((await w.tests.bring(other)).length).toBeGreaterThan(0);
		expect([w.count('project.add_run'), w.tests.runIn(other)!.module]).toEqual([2, 'sine']);
	});
});

describe('a test of the project', () => {
	it('is started from the tree on its own screen, under a name of its own', async () => {
		const w = window_();
		await w.open();
		expect(await w.tests.start('classical_shock')).toBe(true);
		expect([w.app.workspace, w.app.tests.screen, w.tests.at('classical_shock')?.name]).toEqual(['acquire', 'shock', 'Classical Shock']);
	});

	it('is renamed, and removed only once what goes was asked in the words of the service', async () => {
		const w = window_();
		await w.open();
		const survey = () => w.app.project.summary!.tests!.find((t) => t.id === 'mock-s');
		await w.tests.rename(survey()!, '  Fixture Survey ');
		expect(survey()!.name).toBe('Fixture Survey');
		w.set.confirmed = false;
		expect(await w.tests.remove(survey()!)).toBe(false);
		expect([w.questions, w.count('project.remove_test')]).toEqual([["Fixture Survey holds 3 runs. Removing it removes 9 objects from the project. The runs' folders on the disk stay."], 0]);
		w.set.confirmed = true;
		expect(await w.tests.remove(survey()!)).toBe(true);
		expect(survey()).toBeUndefined();
	});

	it('has the long recordings of a run brought in from its folder', async () => {
		const w = window_();
		await w.open();
		const run = runsOf(w.app, 'mock-x')[2];
		expect(await w.tests.bringIn(run)).toBe(true);
		expect(w.sent('project.add_run')).toEqual({ path: run.left_in, histories: 'all' });
		expect(runsOf(w.app, 'mock-x')[2].left).toEqual([]);
	});
});

describe('a double-click on a test, its setup and its run', () => {
	it('opens the setup on its screen to be taken up there, and applies nothing', async () => {
		const w = window_();
		await w.open();
		w.app.openFromTree('Random Setup');
		await vi.waitFor(() => expect(w.app.tests.screen).toBe('random'));
		expect([w.app.workspace, w.tests.wanted]).toEqual(['acquire', { module: 'random', name: 'Random Setup', test: 'mock-x' }]);
		expect(w.count('project.apply_setup')).toBe(0);
		expect(w.tests.take('sine')).toBeNull();
		expect(w.tests.take('random')?.name).toBe('Random Setup');
		expect(w.tests.take('random')).toBeNull();
	});

	it('leaves what is typed on the screen of the test already there', async () => {
		const w = window_();
		await w.open();
		w.tests.place('random', 'mock-x');
		w.app.openTestFromTree('mock-x');
		expect([w.app.tests.screen, w.tests.wanted]).toEqual(['random', null]);
	});

	it('shows a run in Analysis, all of it', async () => {
		const w = window_();
		await w.open();
		const run = runsOf(w.app, 'mock-x')[0];
		w.app.openFromTree(run.record);
		expect([w.app.workspace, w.app.project.selection.objects]).toEqual([ANALYSIS, run.objects]);
	});

	it('leaves the screen of a live run for none of them, and says why', async () => {
		const w = window_();
		await w.open();
		w.app.go('acquire');
		vi.spyOn(w.app, 'runOnScreen', 'get').mockReturnValue(true);
		vi.spyOn(w.app.tests, 'live', 'get').mockReturnValue('random' as TestTypeId);
		for (const name of ['Random Setup', runsOf(w.app, 'mock-x')[0].record]) {
			w.app.openFromTree(name);
			expect([w.app.workspace, w.tests.wanted]).toEqual(['acquire', null]);
			expect(w.app.project.notOpened).toMatch(/is selected\. It opens once the run has ended/);
		}
		w.app.openTestFromTree('mock-z');
		expect([w.app.workspace, w.app.project.notOpened]).toEqual(['acquire', 'A run is live, and nothing opens over its setup. It opens once the run has ended.']);
		expect([await w.tests.start('sine'), w.count('project.new_test')]).toEqual([false, 0]);
	});
});

it('names each screen by its module and back', () => {
	for (const module of [...SETUP_MODULES, 'series'] as const) expect(moduleOf(screenFor(module))).toBe(module);
	expect(SETUP_MODULES).toHaveLength(16);
});
