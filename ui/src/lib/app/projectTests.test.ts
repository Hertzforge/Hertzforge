/**
 * The project's tests over the shell's own state: the test each screen works in, Apply Setup saved
 * there, and a run that ends added once, by the window that has the station, with the analysis
 * service there or away. The mock's project answers for the service; the runs are given by hand.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { SETUP_MODULES, type SetupModule } from '$lib/acquire/setupFiles/setupFile';
import type { TestTypeId } from '$lib/acquire/testTypes.svelte';
import type { RunStores } from '$lib/app/liveRun';
import { readConfig } from '$lib/app/config';
import { AppState, LOOK_AGAIN_MS } from '$lib/app/state.svelte';
import { ANALYSIS } from '$lib/app/workspaces';
import { RequestError } from '$lib/protocol/client.svelte';
import { MOCK_RECENTS, MockProject } from '$lib/protocol/mock/project';
import { saidOf } from '$lib/project/importNotes';
import { MockError } from '$lib/protocol/mock/socket';
import type { ProjectSummary } from '$lib/protocol/types';
import { moduleOf, ProjectTests, sameFolder, screenFor } from './projectTests.svelte';

const QUAL = '/Projects/Bracket/Bracket Qual.hforge';
const DECK = MOCK_RECENTS[1].path;
const FOLDER = '/data/20260301-091400_random_r-0100';

function shelf(): Storage {
	const held = new Map<string, string>();
	return { getItem: (k: string) => held.get(k) ?? null, setItem: (k: string, v: string) => void held.set(k, v), removeItem: (k: string) => void held.delete(k) } as unknown as Storage;
}

/** The windows open now on each store: what a browser's locks tell. */
const openOn = new WeakMap<Storage, Set<string>>();

/** A window: its own state and page, over a service and a store the test may share with another window. */
function window_({ project = new MockProject(), storage = shelf(), page = 'one', controls = true } = {}) {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
	const it_ = { away: false, refuse: null as string | null, controls, confirmed: true, key: 'typed', unfinished: 0, connected: true };
	const asked: [string, Record<string, unknown>][] = [];
	const questions: string[] = [];
	(app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown> = {}) => {
		if (it_.away) throw new RequestError('offline', 'the analysis service is not connected', method);
		asked.push([method, params]);
		if (method === 'project.actions') return { table: { kinds: [], rows: [], more: [] } };
		if (method === it_.refuse) throw new RequestError('refused', 'it cannot be read.', method);
		if (method === 'runs.delete') return { complete: it_.unfinished-- <= 0 };
		try {
			return structuredClone(await project.methods[method]?.(params, {} as never)) ?? {};
		} catch (err) {
			throw err instanceof MockError ? new RequestError(err.code, err.message, method, err.reason, err.detail) : err;
		}
	};
	Object.defineProperty(app.analysis, 'isOpen', { get: () => !it_.away });
	Object.defineProperty(app.control, 'isOpen', { get: () => it_.connected });
	Object.defineProperty(app.acquire, 'isController', { get: () => it_.controls });
	app.catalog = { operations: [] } as never;
	const runs = Object.fromEntries(['random', 'sine', 'shock', 'srs', 'mimo_random'].map((id) => [id, { isLive: false, run: null as unknown }])) as Record<string, { isLive: boolean; run: unknown }>;
	vi.spyOn(app, 'runs', 'get').mockReturnValue(runs as unknown as RunStores);
	const there = openOn.get(storage) ?? new Set<string>();
	openOn.set(storage, there.add(page));
	const tests = new ProjectTests(app, {
		pages: async () => [...there],
		tell: (has) => {
			for (const each of [...there]) if (each.startsWith(`${page}/`)) there.delete(each);
			if (has && there.has(page)) there.add(`${page}/${has}`);
		},
		storage,
		locks: null,
		page,
		keyOf: () => it_.key,
		filesOf: (() => ({ host: { protocol: () => 'sds/1', table: () => ({ rows: null }), rows: () => [{ index: 0 }, { index: 1 }], title: () => 'Draft' }, origin: { recorded: { kind: 'typed' } } })) as never,
		pause: async () => {},
		confirm: async (question: string) => (questions.push(question), it_.confirmed)
	});
	(app as { projectTests: ProjectTests }).projectTests = tests;
	const open = async (path = QUAL) => {
		app.project.apply(((await project.methods['project.open']({ path }, {} as never)) as { project: ProjectSummary }).project);
		tests.see();
	};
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
	/** The window is closed, or loaded again under another name. */
	const close = () => [...there].forEach((each) => (each === page || each.startsWith(`${page}/`)) && there.delete(each));
	/** What a window does every little while, with what it asked for answered. */
	const tick = async () => {
		await tests.look();
		await new Promise((done) => setTimeout(done));
	};
	return { app, tests, project, storage, asked, questions, runs, open, live, end, count, sent, close, tick, set: it_ };
}
const filesOf = (w: ReturnType<typeof window_>) => (w.project as unknown as { files: Map<string, { project: ProjectSummary; changed_unix: number }> }).files;
/** A project request made as the page makes it, with what it answers open. */
const ask = async (w: ReturnType<typeof window_>, method: string, params: object) => {
	w.app.project.apply(((await w.project.methods[method](params as never, {} as never)) as { project: ProjectSummary }).project);
	w.tests.see();
};
const JOB2 = '/Projects/Bracket/Job2.hforge';
const COPY = '/Backup/Bracket Qual.hforge';
/** The file at `from`, copied on the disk with all it holds; or, `moved`, given another name. */
const copied = (w: ReturnType<typeof window_>, to = COPY, moved = false, from = QUAL) => {
	const files = filesOf(w);
	files.set(to, { ...structuredClone(files.get(from)!), project: { ...structuredClone(files.get(from)!.project), file: to } });
	if (moved) files.delete(from);
};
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

describe('a run belongs to the project that was open in the window that started it', () => {
	const ran = (app: AppState) => [...(app.project.summary?.tests ?? []).flatMap((t) => t.runs), ...(app.project.summary?.runs ?? [])].filter((r) => sameFolder(r.run_folder ?? '', FOLDER)).length;
	const heldBy = (w: ReturnType<typeof window_>) => w.tests.held.map((r) => [r.folder, r.home?.title ?? null]);

	it('and goes to no other that is opened as it runs, which says where it waits', async () => {
		const w = window_();
		await w.open();
		w.live();
		await w.open(DECK);
		w.tests.see();
		await w.end();
		expect([w.count('project.add_run'), ran(w.app), heldBy(w)]).toEqual([0, 0, [[FOLDER, 'Bracket Qual']]]);
		await w.open();
		await w.tests.settle();
		expect([w.count('project.add_run'), ran(w.app), w.tests.waiting]).toEqual([1, 1, []]);
	});

	it.each(['ended first', 'opened first'])('through a service that is started again as it runs, whose empty project does not get it (%s)', async (order) => {
		const w = window_();
		await w.open();
		w.live();
		// what the page has on a service that was started again: a project of its own, with no name
		w.app.project.apply(((await w.project.methods['project.new']({}, {} as never)) as { project: ProjectSummary }).project);
		w.tests.see();
		if (order === 'opened first') await w.open();
		await w.end();
		if (order === 'ended first') {
			expect([w.count('project.add_run'), heldBy(w)]).toEqual([0, [[FOLDER, 'Bracket Qual']]]);
			await w.open();
			await w.tests.settle();
		}
		expect([w.count('project.add_run'), ran(w.app), w.app.project.summary?.title]).toEqual([1, 1, 'Bracket Qual']);
	});

	it('when that window is closed and another, with another project, takes control', async () => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		await first.open();
		first.live();
		first.close();
		const next = window_({ storage, page: 'two', controls: false });
		await next.open(DECK);
		next.live();
		// said before control is taken, and while it is live
		expect(heldBy(next)).toEqual([[FOLDER, 'Bracket Qual']]);
		next.set.controls = true;
		next.live();
		await next.end();
		await next.tick();
		expect([next.count('project.add_run'), heldBy(next)]).toEqual([0, [[FOLDER, 'Bracket Qual']]]);
		await next.open();
		await next.tick();
		expect([next.count('project.add_run'), ran(next.app), next.tests.waiting]).toEqual([1, 1, []]);
	});

	it.each(['another window', 'a script'])('when %s takes control and ends it: the window that started it adds it', async (who) => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const then = window_({ storage, page: 'two', controls: false });
		await first.open();
		await then.open(DECK);
		for (const w of [first, then]) w.live();
		first.set.controls = false;
		vi.spyOn(first.app.acquire, 'session', 'get').mockReturnValue({ controller: { present: true } } as never);
		then.set.controls = who === 'another window';
		for (const w of [then, first]) w.live();
		for (const w of [then, first]) await w.end();
		await then.tick();
		expect([first.count('project.add_run'), then.count('project.add_run'), ran(first.app), ran(then.app)]).toEqual([1, 0, 1, 0]);
		expect(window_({ storage, page: 'three' }).tests.waiting).toEqual([]);
	});

	/** The files of the service, as a person or another program changes them behind it. */
	const newAt = async (w: ReturnType<typeof window_>, title: string, path: string) => w.app.project.apply(((await w.project.methods['project.new']({ title, path }, {} as never)) as { project: ProjectSummary }).project);

	it('and not to a new project made where its file was, which was given another name', async () => {
		const w = window_();
		await w.open();
		w.live();
		w.tests.applied('random', {}, 'typed');
		await w.tests.settle();
		await w.open(DECK);
		await w.end();
		w.tests.applied('random', {}, 'typed');
		await w.tests.settle();
		copied(w, '/Projects/Moved.hforge', true);
		await newAt(w, 'Bracket Qual', QUAL);
		await w.tick();
		expect([w.count('project.add_run'), ran(w.app), w.tests.due]).toEqual([0, 0, false]);
		expect(w.tests.whyWaits(w.tests.held[0])).toBe('It was made in Bracket Qual, and the file of that name holds another project now. The run is safe in its folder.');
		expect(w.tests.isOpenFile(w.tests.held[0].home!)).toBe(true);
		// a file with its id is no more than a copy while there is one at its path: a person says so
		await w.open('/Projects/Moved.hforge');
		await w.tick();
		expect([w.count('project.add_run'), w.tests.runLine(w.runs.random)?.again?.label]).toEqual([0, 'Add to This Project']);
		await w.tests.again(FOLDER);
		expect([w.count('project.add_run'), ran(w.app), w.tests.waiting]).toEqual([1, 1, []]);
	});

	it('and not to another project saved over its file', async () => {
		const w = window_();
		await w.open();
		w.live();
		await w.open(DECK);
		await w.end();
		w.app.project.apply(((await w.project.methods['project.save']({ path: QUAL }, {} as never)) as { project: ProjectSummary }).project);
		await w.tick();
		expect([w.app.project.summary!.file, w.count('project.add_run'), ran(w.app)]).toEqual([QUAL, 0, 0]);
	});

	it.each([true, false])('of a file from before ids goes to it by its name only where the project holds the test it ran in (%s)', async (holds) => {
		const w = window_();
		const files = filesOf(w);
		const { id: _, ...old } = files.get(QUAL)!.project;
		files.set(QUAL, { project: old as ProjectSummary, changed_unix: 0 });
		await w.open();
		if (holds) w.tests.place('random', 'mock-x');
		w.live();
		await w.open(DECK);
		await w.end();
		await w.open();
		await w.tick();
		if (holds) {
			expect([w.count('project.add_run'), runsOf(w.app, 'mock-x').length]).toEqual([1, 4]);
			return;
		}
		expect([w.count('project.add_run'), w.tests.held.length]).toEqual([0, 1]);
		expect(w.tests.runLine(w.runs.random)).toMatchObject({ text: 'It was made in Bracket Qual, whose file is from before projects could be told apart, so it is not known whether this is the one. The run is safe in its folder.', again: { label: 'Add to This Project' } });
		await w.tests.again(FOLDER);
		expect([w.count('project.add_run'), ran(w.app), w.tests.waiting]).toEqual([1, 1, []]);
	});

	it('and not to one opened while its folder is being finished', async () => {
		const w = window_();
		await w.open();
		const real = w.app.analysis.request.bind(w.app.analysis);
		(w.app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown>) => {
			const res = await real(method, params);
			if (method === 'runs.delete') await w.open(DECK);
			return res;
		};
		w.live();
		await w.end();
		expect([w.count('project.add_run'), ran(w.app), heldBy(w)]).toEqual([0, 0, [[FOLDER, 'Bracket Qual']]]);
	});

	it('and a run it refused is not tried again on another by the words Try Again', async () => {
		const w = window_();
		await w.open();
		w.set.refuse = 'project.add_run';
		w.live();
		await w.end();
		w.set.refuse = null;
		await w.open(DECK);
		expect(w.tests.runLine(w.runs.random)?.again?.label).toBe('Add to This Project');
		// pressed, the run is this project's from then on
		await w.tests.again(FOLDER);
		expect([w.count('project.add_run'), ran(w.app), w.app.project.summary?.title]).toEqual([2, 1, 'Deck Survey']);
	});

	it('by whatever name it is saved and called meanwhile, and the file that stayed behind is another project', async () => {
		const w = window_();
		await w.open();
		w.live();
		await ask(w, 'project.save', { path: JOB2 });
		await ask(w, 'project.retitle', { title: 'Bracket B' });
		await ask(w, 'project.save', {});
		await w.open();
		await w.end();
		await w.tick();
		expect([w.count('project.add_run'), ran(w.app), heldBy(w)]).toEqual([0, 0, [[FOLDER, 'Bracket B']]]);
		expect(w.tests.runLine(w.runs.random)?.again?.label).toBe('Add to This Project');
		await w.open(JOB2);
		await w.tests.settle();
		expect([w.count('project.add_run'), ran(w.app), w.tests.waiting]).toEqual([1, 1, []]);
	});

	it('and one that waited for the first file stays with it when another opening is saved under another name', async () => {
		const w = window_();
		await w.open();
		w.live();
		await w.open(DECK);
		await w.end();
		await w.project.methods['project.open']({ path: QUAL }, {} as never);
		w.app.project.apply(((await w.project.methods['project.save']({ path: JOB2 }, {} as never)) as { project: ProjectSummary }).project);
		await w.tick();
		expect([w.count('project.add_run'), w.tests.waiting[0].home?.file]).toEqual([0, QUAL]);
	});

	it('and a copy of its file made on the disk waits for a person to say so, in its window or another', async () => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const second = window_({ storage, page: 'two' });
		copied(first);
		copied(second);
		await first.open();
		first.live();
		await second.open(COPY);
		await first.open(DECK);
		await first.end();
		await second.tick();
		expect([second.count('project.add_run'), heldBy(second)]).toEqual([0, [[FOLDER, 'Bracket Qual']]]);
		await first.open(COPY);
		await first.tick();
		expect([first.count('project.add_run'), first.tests.due]).toEqual([0, false]);
		// two of one name, in files of one name: the folder tells them apart
		expect(first.tests.runLine(first.runs.random)).toMatchObject({ text: 'It was made in Bracket Qual (Bracket/Bracket Qual.hforge). This file may be Bracket Qual (Bracket/Bracket Qual.hforge) under another name, or a copy of it. The run is safe in its folder.', again: { label: 'Add to This Project' } });
		// the window with the copy does not stand in the way of the one with the file
		await first.open(DECK);
		const third = window_({ storage, page: 'zwei' });
		await third.open();
		await third.tick();
		expect([second.count('project.add_run'), third.count('project.add_run'), ran(third.app)]).toEqual([0, 1, 1]);
	});

	it.each(['renamed', 'copied'])('and never goes by its id alone into its file under another name, which may be a copy (%s): a person puts it in its own test there', async (how) => {
		const storage = shelf();
		const [w, other] = ['one', 'two'].map((page) => window_({ storage, page }));
		await w.open();
		w.tests.place('random', 'mock-x');
		w.live();
		await w.open(DECK);
		await w.end();
		for (const each of [w, other]) {
			copied(each, JOB2, how === 'renamed');
			await each.open(JOB2);
		}
		for (const each of [other, w, other, w]) await each.tick();
		expect([w.count('project.add_run'), other.count('project.add_run'), w.tests.due]).toEqual([0, 0, false]);
		const [run] = w.tests.waiting;
		const line = 'This file may be Bracket Qual (Bracket Qual.hforge) under another name, or a copy of it.';
		expect([w.tests.whyAway(run), w.tests.mayOpen(run), w.tests.addSaid([], [run])]).toEqual([line, how === 'copied', 'Add to Random, X Axis']);
		const card = w.tests.runLine(w.runs.random)!;
		expect(card).toMatchObject({ tone: 'warn', text: `It was made in Bracket Qual (Bracket Qual.hforge). ${line} The run is safe in its folder.`, again: { label: 'Add to Random, X Axis' } });
		// whichever test the screen is in by now
		w.tests.place('random', 'none');
		card.again!.act();
		await w.tests.settle();
		expect([w.count('project.add_run'), w.sent('project.add_run')!.test, ran(w.app), w.tests.waiting]).toEqual([1, 'mock-x', 1, []]);
	});

	it('and a setup neither, which replaces that of its own test where a person says so, and gets a new test where that is not there', async () => {
		const w = window_();
		await w.open();
		w.tests.place('random', 'mock-x');
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		w.set.away = false;
		copied(w, JOB2, true);
		await w.open(JOB2);
		await w.tick();
		const [setup] = w.tests.setups;
		expect([w.count('project.apply_setup'), w.tests.setupTold.random?.text]).toEqual([0, 'The setup is applied. It was applied in Bracket Qual (Bracket Qual.hforge). This file may be Bracket Qual (Bracket Qual.hforge) under another name, or a copy of it.']);
		expect([w.tests.addSaid([setup], []), w.tests.addSaid([setup], [{ test: null, home: null } as never])]).toEqual(['Replace the Setup of Random, X Axis', 'Replace the Setup of Random, X Axis and Add the Run']);
		const tests = w.app.project.summary!.tests!.length;
		await w.tests.saveHere(setup.id);
		expect([w.sent('project.apply_setup')!.test, w.app.project.summary!.tests!.length, w.tests.setups]).toEqual(['mock-x', tests, []]);
		// a test the file does not have
		w.set.away = true;
		w.tests.applied('random', { n: 2 }, 'b');
		w.set.away = false;
		copied(w, COPY, true, JOB2);
		filesOf(w).get(COPY)!.project.tests = [];
		await w.open(COPY);
		expect(w.tests.addSaid(w.tests.setups, [])).toBe('Add to This Project');
	});

	it.each([['a file in other letter case', QUAL.toUpperCase()], ['a link', '/link/Qual.hforge']])('and has its file under another spelling: %s', async (_, spelled) => {
		const w = window_();
		await w.open();
		w.live();
		await w.open(DECK);
		await w.end();
		copied(w, spelled);
		await w.open(spelled);
		w.app.project.apply({ ...w.app.project.summary!, key: QUAL.toLowerCase() });
		w.tests.see();
		expect(w.tests.waitsAt({ path: spelled, key: QUAL.toLowerCase() })).toBeNull();
		await w.tests.settle();
		if (spelled.startsWith('/link')) expect(w.sent('project.add_run')).toMatchObject({ home: { file: spelled } });
		else expect([w.count('project.add_run'), ran(w.app), w.tests.waiting]).toEqual([1, 1, []]);
	});

	it('and is named where a file of another spelling is to be saved over', async () => {
		const w = window_();
		await w.open();
		w.live();
		await w.open(DECK);
		await w.end();
		const path = QUAL.toUpperCase();
		expect([w.tests.waitsAt({ path }), w.tests.waitsAt({ path, key: QUAL.toLowerCase() })]).toEqual([null, expect.stringMatching(/^1 run waits for the project in that file\./)]);
	});

	it('and does not wait for the file of another project to be looked at, on a drive that does not answer, which is asked for once', async () => {
		const w = window_();
		await w.open();
		w.live();
		await w.open(DECK);
		await w.end();
		const real = w.app.analysis.request.bind(w.app.analysis);
		let looks = 0;
		(w.app.analysis as unknown as { request: unknown }).request = (method: string, params: Record<string, unknown>) => (method === 'project.describe' ? (looks++, new Promise(() => {})) : real(method, params));
		w.tests.asked.clear();
		const other = '/data/other';
		w.live(other, 'sine');
		await w.end('sine');
		expect([w.count('project.add_run'), w.sent('project.add_run')!.path]).toEqual([1, other]);
		w.live(`${other}-2`, 'sine');
		await w.end('sine');
		await w.tick();
		w.tests.asked.clear();
		await w.tick();
		expect([w.count('project.add_run'), looks]).toEqual([2, 1]);
		// a question that failed is not asked again at once either
		(w.app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown>) => {
			if (method !== 'project.describe') return real(method, params);
			looks++;
			throw new RequestError('refused', 'no', method);
		};
		const again = window_({ storage: w.storage, page: 'two' });
		Object.assign(again.app.analysis, { request: w.app.analysis.request });
		await again.open(DECK);
		looks = 0;
		await again.tick();
		await again.tick();
		expect(looks).toBe(1);
	});

	it('and says where another window put it, in the window that ran it', async () => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const second = window_({ storage, page: 'two' });
		await first.open();
		first.live();
		await second.open();
		await first.open(DECK);
		await first.end();
		await second.tick();
		await first.tick();
		expect([second.count('project.add_run'), first.tests.waiting]).toEqual([1, []]);
		const said = 'Added to Random, X Axis as Run 4, in Bracket Qual, by another window.';
		expect(first.tests.runLine(first.runs.random)).toEqual({ tone: 'pass', text: `${said} The project there is not saved yet.` });
		await ask(second, 'project.save', {});
		await first.tick();
		expect(first.tests.runLine(first.runs.random)?.text).toBe(said);
	});

	it('though it was never saved: the copy the service kept of it is that project', async () => {
		const w = window_();
		w.app.project.apply(((await w.project.methods['project.new']({ title: 'Rig' }, {} as never)) as { project: ProjectSummary }).project);
		w.live();
		const opened = w.app.project.summary!.opened!;
		// the service was started again, and offers what it kept
		w.app.project.apply(((await w.project.methods['project.new']({}, {} as never)) as { project: ProjectSummary }).project);
		await w.end();
		expect([w.count('project.add_run'), heldBy(w)]).toEqual([0, [[FOLDER, 'Rig']]]);
		w.app.project.recovery = [{ id: 'kept-1', title: 'Rig', file: '', at: '', said: '', opened } as never];
		(w.app.project as unknown as { mayDiscard: () => Promise<boolean> }).mayDiscard = async () => true;
		expect(await w.app.project.restore('kept-1')).toBe(true);
		await w.tests.settle();
		expect([w.count('project.add_run'), ran(w.app)]).toEqual([1, 1]);
	});
});

describe('a setup applied while the analysis service is away belongs to the project it was applied in', () => {
	const heldBy = (w: ReturnType<typeof window_>) => w.tests.heldSetups.map((s) => [s.module, s.home?.title ?? null]);
	const blank = async (w: ReturnType<typeof window_>) => w.app.project.apply(((await w.project.methods['project.new']({}, {} as never)) as { project: ProjectSummary }).project);

	it('and is not saved in the empty one of a service that was started again, nor in another that is opened', async () => {
		const w = window_();
		await w.open();
		w.tests.place('random', 'mock-x');
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		w.set.away = false;
		await blank(w);
		await w.tests.settle();
		expect([w.count('project.apply_setup'), w.app.project.summary?.modified, heldBy(w), w.tests.due]).toEqual([0, false, [['random', 'Bracket Qual']], false]);
		expect(w.tests.setupTold.random?.text).toBe('The setup is applied. It was applied in Bracket Qual, which is not the project open now, and waits for it.');
		await w.open(DECK);
		await w.tests.settle();
		expect(w.count('project.apply_setup')).toBe(0);
		await w.open();
		await w.tests.settle();
		expect([w.count('project.apply_setup'), w.sent('project.apply_setup')?.test, heldBy(w), w.tests.setupTold.random]).toEqual([1, 'mock-x', [], undefined]);
		expect(w.sent('project.apply_setup')?.opened).toBe(w.app.project.summary!.opened);
	});

	it('through a reload, and from another window once its own is gone', async () => {
		const storage = shelf();
		const before = window_({ storage, page: 'one' });
		await before.open();
		before.set.away = true;
		before.tests.applied('random', { n: 1 }, 'a');
		await before.tests.settle();
		const other = window_({ storage, page: 'two' });
		await other.open();
		await other.tick();
		expect(other.count('project.apply_setup')).toBe(0);
		before.close();
		await other.tick();
		expect([other.count('project.apply_setup'), (other.sent('project.apply_setup')!.setup as { config: unknown }).config, other.tests.heldSetups.length]).toEqual([1, { n: 1 }, 0]);
		// the other window's screen stays in the test it was in
		expect(other.tests.at('random')).toBeNull();
	});

	it('with the test made for a series, which no other project gets', async () => {
		const w = window_();
		await w.open();
		w.set.away = true;
		await w.tests.seriesLoaded('Qual Series');
		w.set.away = false;
		await w.open(DECK);
		await w.tests.settle();
		expect([w.count('project.new_test'), heldBy(w)]).toEqual([0, [['series', 'Bracket Qual']]]);
		await w.open();
		await w.tests.settle();
		expect([w.count('project.new_test'), w.tests.at('series')?.name, w.sent('project.new_test')?.opened]).toEqual([1, 'Qual Series', w.app.project.summary!.opened]);
	});

	it('until a person says that the project open now is its own, where it is a new test over none that is there', async () => {
		const w = window_();
		await w.open(DECK);
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		w.set.away = false;
		await w.open();
		w.tests.place('random', 'mock-x');
		const before = w.app.project.summary!.tests!.length;
		await w.tests.saveHere(w.tests.heldSetups[0].id);
		expect([w.count('project.apply_setup'), w.sent('project.apply_setup')?.test, w.app.project.summary!.tests!.length - before, heldBy(w)]).toEqual([1, undefined, 1, []]);
	});

	it('and one applied since in the same project takes its place, whichever window applied it', async () => {
		const storage = shelf();
		const old = window_({ storage, page: 'one' });
		await old.open();
		old.tests.place('random', 'mock-x');
		old.set.away = true;
		old.tests.applied('random', { n: 1 }, 'a');
		await old.tests.settle();
		const next = window_({ storage, page: 'two' });
		await next.open();
		next.tests.place('random', 'mock-x');
		next.tests.applied('random', { n: 2 }, 'b');
		await next.tests.settle();
		old.set.away = false;
		await old.open();
		await old.tests.settle();
		expect([next.count('project.apply_setup'), old.count('project.apply_setup')]).toEqual([1, 0]);
	});

	it('by whatever name it is called since, or as the copy the service kept of it, and the first one where none was open', async () => {
		const w = window_();
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		await w.open();
		await ask(w, 'project.save', { path: JOB2 });
		await ask(w, 'project.retitle', { title: 'Bracket B' });
		w.set.away = false;
		await w.open(DECK);
		await w.tests.settle();
		expect([w.count('project.apply_setup'), heldBy(w)]).toEqual([0, [['random', 'Bracket B']]]);
		await ask(w, 'project.new', { title: 'Rig' });
		w.tests.restored(w.tests.setups[0].home!.opened);
		await w.tests.settle();
		expect([w.count('project.apply_setup'), w.sent('project.apply_setup')?.opened === w.app.project.summary!.opened, heldBy(w)]).toEqual([1, true, []]);
	});

	it('and one applied after a save under another name leaves the project of the first file as it is', async () => {
		const w = window_();
		await w.open();
		await ask(w, 'project.save', { path: JOB2 });
		w.tests.place('random', 'mock-x');
		expect(w.tests.line('random')).toBe('Random, X Axis, in Bracket Qual (Job2.hforge)');
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		w.set.away = false;
		await w.open();
		await w.tick();
		expect([w.count('project.apply_setup'), w.app.project.summary!.modified, w.tests.due]).toEqual([0, false, false]);
		// both say Bracket Qual, so each is told by its file
		expect(w.tests.homeSaid(w.tests.heldSetups[0])).toBe('Bracket Qual (Job2.hforge)');
		expect(w.tests.line('random')).toMatch(/, in Bracket Qual \(Bracket Qual\.hforge\)/);
		await w.open(JOB2);
		await w.tests.settle();
		expect([w.count('project.apply_setup'), w.sent('project.apply_setup')?.test, heldBy(w)]).toEqual([1, 'mock-x', []]);
	});

	it('and is saved by the window that has that project open where its own has another', async () => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const then = window_({ storage, page: 'two' });
		await first.open();
		first.tests.see();
		first.set.away = true;
		first.tests.applied('random', { n: 1 }, 'a');
		await first.tests.settle();
		await then.open();
		then.tests.see();
		await then.tick();
		expect([then.count('project.apply_setup'), then.tests.heldSetups.map((s) => then.tests.whySetupWaits(s))]).toEqual([0, ['The window it was applied in has Bracket Qual open too, and saves it.']]);
		await first.open(DECK);
		first.tests.see();
		await then.tick();
		expect([then.count('project.apply_setup'), heldBy(then), first.count('project.apply_setup')]).toEqual([1, [], 0]);
	});

	it('in the test it was applied in: none that its screen went to since is written over', async () => {
		const w = window_();
		await w.open();
		w.tests.place('random', 'mock-x');
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		w.set.away = false;
		expect(await w.tests.start('random')).toBe(true);
		const since = w.tests.at('random')!.id;
		await w.tests.settle();
		expect([w.sent('project.apply_setup')?.test, w.tests.at('random')?.id === since, since === 'mock-x']).toEqual(['mock-x', true, false]);
	});

	it('and one applied while the first is being saved goes to the test that one made', async () => {
		const w = window_();
		await w.open();
		const real = w.project.methods['project.apply_setup'];
		let go = () => {};
		const gate = new Promise<void>((resolve) => (go = resolve));
		w.project.methods['project.apply_setup'] = async (params, conn) => (await gate, real(params, conn));
		const before = w.app.project.summary!.tests!.length;
		w.tests.applied('random', { n: 1 }, 'a');
		await vi.waitFor(() => expect(w.count('project.apply_setup')).toBe(1));
		w.tests.applied('random', { n: 2 }, 'b');
		go();
		await w.tests.settle();
		expect([w.count('project.apply_setup'), w.app.project.summary!.tests!.length - before, w.tests.setups.length]).toEqual([2, 1, 0]);
	});

	it('and what the service has open by then is asked of the service: one it refuses for that waits', async () => {
		const w = window_();
		await w.open();
		const here = w.app.project.summary!;
		await w.project.methods['project.open']({ path: DECK }, {} as never);
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		expect([w.count('project.apply_setup'), w.app.project.summary, w.tests.due]).toEqual([1, here, false]);
		expect(w.tests.setupTold.random?.text).toBe('The setup is applied. It is not saved in Bracket Qual yet: the analysis service has another project open.');
		expect(await w.tests.start('random')).toBe(false);
		expect(w.app.project.error).toMatch(/for another project than the one open/);
		await w.open();
		await w.tests.settle();
		expect([w.count('project.apply_setup'), heldBy(w)]).toEqual([2, []]);
	});
});

describe('what was added by itself, until its project is saved', () => {
	const inTree = (w: ReturnType<typeof window_>) => (w.app.project.summary?.tests ?? []).flatMap((t) => t.runs).filter((r) => sameFolder(r.run_folder ?? '', FOLDER)).length;
	const line = (w: ReturnType<typeof window_>) => w.tests.runLine(w.runs.random)?.text;
	const kept = (w: ReturnType<typeof window_>) => ['hertzforge.runs.waiting.v1', 'hertzforge.setups.waiting.v1'].map((key) => (JSON.parse(w.storage.getItem(key) ?? '[]') as unknown[]).length);
	async function added() {
		const w = window_();
		await w.open();
		w.tests.place('random', 'mock-x');
		w.tests.applied('random', { n: 1 }, 'a');
		w.live();
		await w.end();
		return w;
	}

	it('is listed nowhere, named in the question before another project takes the place, and waits again once one has', async () => {
		const w = await added();
		expect([w.tests.waiting, w.tests.setups, w.tests.stopped, kept(w), inTree(w)]).toEqual([[], [], 0, [1, 1], 1]);
		const asks = vi.fn((_: string) => false);
		vi.stubGlobal('confirm', asks);
		expect(await w.app.project.open(DECK)).toBe(false);
		vi.unstubAllGlobals();
		expect(asks.mock.calls[0][0]).toMatch(/replaces it\. 1 setup and 1 run added and not saved wait for it again, and go back in when it is opened\. Open it anyway\?$/);
		await w.open(DECK);
		expect([w.tests.waiting.map((r) => r.home?.title), w.tests.setups.length, w.tests.unsavedSaid]).toEqual([['Bracket Qual'], 1, '']);
		expect(line(w)).toBe('It was made in Bracket Qual, which is not the project open now, and waits for it. The run is safe in its folder.');
		await w.open();
		await w.tests.settle();
		expect([w.sent('project.add_run')!.test, inTree(w), w.tests.waiting, w.tests.setups]).toEqual(['mock-x', 1, [], []]);
		expect(line(w)).toBe('Added to Random, X Axis as Run 4, in Bracket Qual. The project is not saved yet.');
	});

	it('is done with once the project is saved, under another name too', async () => {
		const w = await added();
		await ask(w, 'project.save', { path: JOB2 });
		expect([kept(w), w.tests.unsavedSaid, line(w)]).toEqual([[0, 0], '', 'Added to Random, X Axis as Run 4, in Bracket Qual (Job2.hforge).']);
		await w.open(DECK);
		expect([w.tests.waiting, line(w)]).toEqual([[], 'Added to Random, X Axis as Run 4, in Bracket Qual (Job2.hforge).']);
	});

	it('stays noted when the page is loaded again, and is not added twice to the copy the service kept, whichever page takes that', async () => {
		const w = await added();
		w.close();
		const later = window_({ storage: w.storage, page: 'two', project: w.project });
		later.app.project.apply({ ...w.app.project.summary! });
		later.tests.see();
		expect([later.tests.waiting, kept(later)]).toEqual([[], [1, 1]]);
		const was = w.app.project.summary!;
		// the copy the service kept is another opening of it, with the run in it
		const restored = { ...was, opened: 'restored' };
		(w.project as unknown as { open: ProjectSummary }).open = restored;
		later.app.project.apply(restored);
		later.tests.restored(was.opened);
		later.tests.see();
		expect(later.tests.waiting).toHaveLength(1);
		await later.tests.settle();
		expect([later.tests.waiting, inTree(later)]).toEqual([[], 1]);
	});

	it('is left alone while another window has the project, and waits once that window is gone', async () => {
		const w = await added();
		const other = window_({ storage: w.storage, page: 'two' });
		await other.open(DECK);
		for (let n = 0; n < 3; n++) await other.tick();
		expect([other.tests.waiting, other.tests.waitsAt({ path: QUAL })]).toEqual([[], null]);
		w.close();
		await other.tick();
		// a page that is loaded again is away for a moment
		expect(other.tests.waiting).toEqual([]);
		await other.tick();
		expect([other.tests.waiting.length, other.tests.setups.length]).toEqual([1, 1]);
		await other.open();
		await other.tick();
		expect([inTree(other), other.tests.waiting]).toEqual([1, []]);
	});

	it('goes to the test its setup makes again, where the project went away with the first', async () => {
		const w = window_();
		await w.open();
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		const first = w.tests.at('random')!.id;
		w.live();
		await w.end();
		await w.open(DECK);
		await w.open();
		expect(w.app.project.summary!.tests!.some((t) => t.id === first)).toBe(false);
		await w.tests.settle();
		const made = w.app.project.summary!.tests!.filter((t) => t.kept && t.setup && t.runs.some((r) => sameFolder(r.run_folder ?? '', FOLDER)));
		expect([made.length, w.tests.waiting]).toEqual([1, []]);
	});

	it('is told by the name the project has now, and not at all once it was taken out', async () => {
		const w = await added();
		await ask(w, 'project.retitle', { title: 'Second' });
		expect(line(w)).toMatch(/, in Second \(Bracket Qual\.hforge\)\. The project is not saved yet\.$/);
		const run = w.app.project.summary!.tests![0].runs.at(-1)!;
		w.app.project.apply({ ...w.app.project.summary!, tests: w.app.project.summary!.tests!.map((t) => ({ ...t, runs: t.runs.filter((r) => r !== run) })) });
		w.tests.see();
		expect(line(w)).toBeUndefined();
	});

	it('has no line of where it was once it is left out of that', async () => {
		const w = await added();
		await w.open(DECK);
		w.tests.letGo(FOLDER);
		expect([w.tests.waiting, line(w)]).toEqual([[], undefined]);
	});

	it('stays unsaved, and noted, where the project was only exported to another format', async () => {
		const w = await added();
		expect(await w.app.project.save('/Projects/Bracket/Out.mat')).toBe(true);
		w.tests.see();
		expect([w.app.project.summary?.modified, w.app.project.summary?.file, kept(w)]).toEqual([true, QUAL, [1, 1]]);
		expect(line(w)).toMatch(/The project is not saved yet\.$/);
		await w.open(DECK);
		expect([w.tests.waiting.length, w.tests.setups.length]).toEqual([1, 1]);
	});

	it('says of an export what stays true, and that the project is not saved only while it is not', async () => {
		const w = await added();
		w.app.project.importNotes = ['a.csv: read'];
		const said = () => saidOf(w.app.project);
		const wrote = (name: string) => expect.stringMatching(new RegExp(`^${name}\\.mat was written at \\d\\d:\\d\\d with the project as it was then\\. The project itself is still not saved in Bracket Qual\\.hforge\\.$`));
		await w.app.project.save('/Projects/Bracket/Out.mat');
		expect(said()).toEqual([wrote('Out'), 'a.csv: read']);
		// another export takes the place of what was said of the one before
		await w.app.project.save('/Projects/Bracket/Out2.mat');
		expect(said()).toEqual([wrote('Out2'), 'a.csv: read']);
		w.app.project.apply({ ...w.app.project.summary!, modified: false });
		expect(said()).toEqual([expect.stringMatching(/ with the project as it was then\.$/), 'a.csv: read']);
		w.app.project.apply({ ...w.app.project.summary!, modified: true });
		// a save that was refused changes nothing of it
		w.set.refuse = 'project.save';
		await w.app.project.save();
		expect(said()).toEqual([wrote('Out2'), 'a.csv: read']);
		w.set.refuse = null;
		await w.app.project.save();
		expect(said()).toEqual(['a.csv: read']);
		await ask(w, 'project.retitle', { title: 'Second' });
		expect(said()).toEqual(['a.csv: read']);
		await w.app.project.save('/Projects/Bracket/Out.mat');
		// with nothing to ask first
		w.app.project.apply({ ...w.app.project.summary!, modified: false });
		expect(await w.app.project.open(DECK)).toBe(true);
		expect(said()).toEqual([]);
	});

	it('is the setup applied last that was taken: one refused after it does not take its place', async () => {
		const w = await added();
		w.set.refuse = 'project.apply_setup';
		w.tests.applied('random', { n: 2 }, 'b');
		await w.tests.settle();
		w.set.refuse = null;
		await w.open(DECK);
		expect(w.tests.setups.map((s) => s.setup!.config)).toEqual([{ n: 1 }]);
		await w.open();
		await w.tests.settle();
		w.tests.applied('random', { n: 3 }, 'c');
		await w.tests.settle();
		await w.open(DECK);
		expect(w.tests.setups.map((s) => s.setup!.config)).toEqual([{ n: 3 }]);
	});
});

describe('a setup that waits goes only over what it was applied over', () => {
	const X = 'mock-x';
	const inX = (w: ReturnType<typeof window_>) => (w.app.project.summary!.objects.find((o) => o.name === w.app.project.summary!.tests!.find((t) => t.id === X)!.setup) as unknown as { mock?: { setup: { config: unknown } } }).mock?.setup.config;
	const applies = (w: ReturnType<typeof window_>) => w.count('project.apply_setup');
	/** `n` is applied to the test and the file saved, by another program. */
	const elsewhere = async (w: ReturnType<typeof window_>, n: number) => {
		for (const [method, params] of [['project.open', { path: QUAL }], ['project.apply_setup', { test: X, setup: { module: 'random', config: { n } } }], ['project.save', {}], ['project.new', { title: 'Between' }]] as const) await w.project.methods[method](params as never, {} as never);
	};
	/** 1 is applied over what the file has, and the project left without a save. */
	async function left(n = [1]) {
		const w = window_();
		await w.open();
		w.tests.place('random', X);
		for (const each of n) {
			w.tests.applied('random', { n: each }, `${each}`);
			await w.tests.settle();
		}
		expect([inX(w), w.tests.setups]).toEqual([{ n: n.at(-1) }, []]);
		await w.open(DECK);
		return w;
	}

	it('waits where the test has another setup since, says so, and goes over it by a person only', async () => {
		const w = await left();
		await elsewhere(w, 8);
		await w.open();
		for (let k = 0; k < 3; k++) await w.tests.settle();
		// asked once, and the service said no
		expect([applies(w), inX(w), w.app.project.summary!.modified, w.tests.due]).toEqual([2, { n: 8 }, false, false]);
		const [s] = w.tests.heldSetups;
		expect(w.tests.setupSaid(s)).toBe('The setup of Random, X Axis in Bracket Qual has changed since this one was applied, so this one was not saved over it.');
		expect(w.tests.setupTold.random?.text).toBe('The setup is applied. The setup of Random, X Axis in Bracket Qual has changed since this one was applied, so this one was not saved over it.');
		expect([w.tests.stopped, w.tests.addSaid([s], [])]).toEqual([1, 'Replace the Setup of Random, X Axis']);
		const tests = w.app.project.summary!.tests!.length;
		await w.tests.saveHere(s.id);
		expect([inX(w), w.app.project.summary!.tests!.length, w.tests.setups]).toEqual([{ n: 1 }, tests, []]);
	});

	it('goes in by itself where the file is as it was, whatever was applied one after the other', async () => {
		const w = await left([1, 2, 3]);
		await w.open();
		await w.tests.settle();
		expect([inX(w), w.tests.setups]).toEqual([{ n: 3 }, []]);
	});

	it('is judged against the last file it was in: applied over a saved one, it is over that', async () => {
		const w = window_();
		await w.open();
		w.tests.place('random', X);
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		await ask(w, 'project.save', {});
		w.tests.applied('random', { n: 2 }, 'b');
		await w.tests.settle();
		await w.open(DECK);
		await w.open();
		await w.tests.settle();
		expect([inX(w), w.tests.setups]).toEqual([{ n: 2 }, []]);
	});

	it('is not stopped by the one applied just before it, still on its way as this one was', async () => {
		const w = window_();
		await w.open();
		w.tests.place('random', X);
		const real = w.project.methods['project.apply_setup'];
		let go = () => {};
		const gate = new Promise<void>((done) => (go = done));
		w.project.methods['project.apply_setup'] = async (params, conn) => (await gate, real(params, conn));
		w.tests.applied('random', { n: 1 }, 'a');
		await vi.waitFor(() => expect(applies(w)).toBe(1));
		w.tests.applied('random', { n: 2 }, 'b');
		go();
		await w.tests.settle();
		expect([applies(w), inX(w), w.tests.setups]).toEqual([2, { n: 2 }, []]);
	});

	it('waits where it is not known what it was applied over, as one stored before that was noted', async () => {
		const w = await left();
		w.tests.setups = w.tests.setups.map(({ over: _, ...s }) => s);
		await w.open();
		await w.tests.settle();
		const [s] = w.tests.heldSetups;
		expect([applies(w), w.tests.setupSaid(s)]).toEqual([1, 'It is not known whether the setup of Random, X Axis in Bracket Qual has changed since this one was applied, so this one was not saved over it.']);
		await w.tests.saveHere(s.id);
		expect([inX(w), w.tests.setups]).toEqual([{ n: 1 }, []]);
	});

	it('names in its button what else that does', async () => {
		const w = await left();
		await ask(w, 'project.open', { path: QUAL });
		copied(w);
		await w.open(COPY);
		const [s] = w.tests.setups;
		const run = { folder: '/r/1', test: X, home: s.home } as never;
		const fresh = { ...s, id: 'new', test: 'gone' };
		expect(w.tests.addSaid([s, fresh], [])).toBe('Replace the Setup of Random, X Axis and Make a New Test');
		expect(w.tests.addSaid([s, fresh, { ...fresh, id: 'newer' }], [run])).toBe('Replace the Setup of Random, X Axis, Make 2 New Tests and Add the Run');
		expect(w.tests.addSaid([fresh], [run])).toBe('Make a New Test and Add the Run');
		expect(w.tests.addSaid([fresh], [])).toBe('Add to This Project');
	});
});

describe('a save under a typed name that another file has', () => {
	it('asks first, writes nothing until it is answered, and is written over by Save Over It', async () => {
		const w = window_();
		await w.open();
		expect(await w.app.project.save(DECK, false, false, true)).toBe(false);
		expect(w.sent('project.save')).toEqual({ path: DECK, ask_replace: true });
		expect(w.app.project.changedFile).toEqual({ path: DECK, words: expect.stringMatching(/already has a file named .*\.hforge\. Saving over it replaces what it holds$/), there: true, ask: true, seen: expect.any(String), key: DECK.toLowerCase() });
		expect([w.app.project.error, w.app.project.summary!.file]).toEqual([null, QUAL]);
		// the file changed as the question stood
		const { seen } = w.app.project.changedFile!;
		filesOf(w).get(DECK)!.changed_unix += 1;
		expect(await w.app.project.saveOver()).toBe(false);
		expect([w.sent('project.save'), w.app.project.summary!.file]).toEqual([{ path: DECK, ask_replace: true, seen }, QUAL]);
		expect(w.app.project.changedFile).toMatchObject({ words: expect.stringMatching(/was changed after the question about it/), there: true });
		expect(await w.app.project.saveOver()).toBe(true);
		expect([w.app.project.changedFile, w.app.project.summary!.file]).toEqual([null, DECK]);
	});

	it('says that a run and a setup wait for the project in it, which is then not one to open', async () => {
		const w = window_();
		await w.open();
		w.live();
		w.set.away = true;
		w.tests.applied('random', { n: 1 }, 'a');
		await w.tests.settle();
		w.set.away = false;
		await w.open(DECK);
		await w.end();
		await w.tick();
		expect([w.tests.whyAway(w.tests.waiting[0]), w.tests.waitsAt({ path: DECK })]).toEqual([null, null]);
		expect(w.tests.waitsAt({ path: QUAL })).toBe('1 setup and 1 run wait for the project in that file. Saved over, it cannot be opened for them any more. They stay on the list, and can be added to another project.');
		await w.app.project.save(QUAL, false, false, true);
		await w.app.project.saveOver();
		for (const go of [w.tick, () => w.open(DECK)]) {
			await go();
			expect(w.tests.whyAway(w.tests.waiting[0])).toBe('The file of Bracket Qual was saved over with another project, so it cannot be opened. What waits can be added to the project that is open, or left out.');
		}
		await w.tests.again(FOLDER);
		expect(w.count('project.add_run')).toBe(1);
	});

	it('and a file that holds another project by other hands is not said to be the one to open', async () => {
		const w = window_();
		await w.open();
		w.live();
		await w.open(DECK);
		await w.end();
		filesOf(w).get(QUAL)!.project.id = 'another';
		w.tests.asked.clear();
		await w.tick();
		expect(w.tests.whyAway(w.tests.waiting[0])).toBe('Bracket Qual.hforge holds another project now. If Bracket Qual has another name, open it under that and add what waits there. It can be added to any other project too, or left out.');
		filesOf(w).delete(QUAL);
		w.tests.asked.clear();
		await w.tick();
		expect(w.tests.whyAway(w.tests.waiting[0])).toBe('Bracket Qual.hforge was renamed, moved or deleted. Open it under the name it has now. If it has none, what waits can be added to the project that is open, or left out.');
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
		expect([w.count('project.add_run'), w.sent('project.add_run')]).toEqual([1, { path: FOLDER, test: 'mock-x', opened: w.app.project.summary!.opened, home: { opened: w.app.project.summary!.opened, id: 'mock-bracket-qual', file: QUAL } }]);
		expect(runsOf(w.app, 'mock-x')).toHaveLength(4);
		expect([w.app.workspace, w.app.project.selection.objects, w.app.project.summary!.modified]).toEqual(['acquire', [], true]);
		expect(w.tests.runLine(w.runs.random)).toEqual({ tone: 'pass', text: 'Added to Random, X Axis as Run 4, in Bracket Qual. The project is not saved yet.' });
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

	it('is added as it is where its folder takes long to be finished, says so, and is added again once it is', async () => {
		const w = window_();
		await w.open();
		w.set.unfinished = Infinity;
		w.live();
		await w.end();
		expect([w.count('runs.delete'), w.count('project.add_run')]).toEqual([80, 1]);
		const late = 'Its folder is not finished yet. How it ended is put right here once it is.';
		expect(w.tests.runLine(w.runs.random)).toMatchObject({ tone: 'pass', text: expect.stringContaining(late) });
		expect(w.tests.held).toEqual([]);
		// however long that takes, each look asks once, and it is kept through a reload
		for (let n = 0; n < 3; n++) await w.tick();
		expect([w.count('runs.delete'), w.count('project.add_run'), w.tests.due]).toEqual([83, 1, false]);
		const after = window_({ project: w.project, storage: w.storage, page: 'one' });
		after.app.project.apply(w.app.project.summary!);
		await after.tick();
		expect([after.count('project.add_run'), after.tests.waiting]).toEqual([1, []]);
	});

	it('says that it waits where the analysis service has not answered since the page was loaded, and goes to the first project the page has', async () => {
		const w = window_();
		w.set.away = true;
		w.live();
		await w.end();
		expect([w.tests.testLine(w.runs.random), w.tests.runLine(w.runs.random)?.text]).toEqual([null, 'The analysis service is not answering. The run is safe in its folder, and is added once the service is back.']);
		w.set.away = false;
		await w.open();
		w.tests.see();
		await w.tests.settle();
		expect(w.count('project.add_run')).toBe(1);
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

	it('is added once where two windows have its project open: by the one that started it, whoever has the control by then', async () => {
		const project = new MockProject(), storage = shelf();
		const first = window_({ project, storage, page: 'one' });
		const then = window_({ project, storage, page: 'two', controls: false });
		await first.open();
		then.app.project.apply(first.app.project.summary!);
		for (const w of [first, then]) w.live();
		first.set.controls = false;
		then.set.controls = true;
		for (const w of [then, first]) w.live();
		await then.end();
		await then.tick();
		expect(then.count('project.add_run')).toBe(0);
		await first.end();
		await then.tick();
		expect([first.count('project.add_run'), then.count('project.add_run'), then.tests.waiting]).toEqual([1, 0, []]);
	});

	it.each(['ended first', 'opened first'])('is added by the window that has its project open where the one that started it has another (%s)', async (order) => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const then = window_({ storage, page: 'two', controls: false });
		await first.open();
		first.live();
		await first.open(DECK);
		first.tests.see();
		const home = async () => {
			await then.open();
			then.tests.see();
			await then.tick();
		};
		if (order === 'opened first') await home();
		await first.end();
		if (order === 'ended first') await home();
		await then.tick();
		expect([first.count('project.add_run'), then.count('project.add_run'), then.tests.waiting]).toEqual([0, 1, []]);
	});

	it('that another window with its project open is to add is shown until it has gone in, and each step says who has it', async () => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const then = window_({ storage, page: 'two', controls: false });
		await first.open();
		await then.open();
		first.live();
		then.tests.see();
		first.tests.see();
		first.set.away = true;
		await first.end();
		await then.tick();
		expect([then.count('project.add_run'), then.tests.held.map((r) => then.tests.whyWaits(r))]).toEqual([0, ['The window that started it has Bracket Qual open too, and adds it.']]);
		// that window turns to another project: this one adds it
		await first.open(DECK);
		first.tests.see();
		await then.tick();
		expect([then.count('project.add_run'), then.tests.held]).toEqual([1, []]);
	});

	it('is added by one window alone where several have its project open, and the one that started it before any other', async () => {
		const storage = shelf();
		const [a, b, c] = ['a', 'b', 'c'].map((page) => window_({ storage, page, controls: page === 'c' }));
		for (const w of [a, b, c]) await w.open();
		c.live();
		c.set.away = true;
		await c.end();
		for (const w of [a, b]) await w.tick();
		expect([a.count('project.add_run'), b.count('project.add_run')]).toEqual([0, 0]);
		await c.open(DECK);
		await b.tick();
		expect([b.count('project.add_run'), b.tests.held.map((r) => b.tests.whyWaits(r))]).toEqual([0, ['Another window has Bracket Qual open too, and adds it.']]);
		await a.tick();
		expect([a.count('project.add_run'), a.tests.waiting]).toEqual([1, []]);
	});

	it('is left to the window that started it where that one opens its project again while the folder is being finished', async () => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const then = window_({ storage, page: 'two', controls: false });
		await first.open();
		first.live();
		await first.open(DECK);
		await first.end();
		await then.open();
		const real = then.app.analysis.request.bind(then.app.analysis);
		(then.app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown>) => {
			if (method === 'runs.delete') await first.open();
			return real(method, params);
		};
		await then.tick();
		expect(then.count('project.add_run')).toBe(0);
		await first.tick();
		expect([first.count('project.add_run'), first.tests.waiting]).toEqual([1, []]);
	});

	it('is never out of sight while it has not gone in', async () => {
		const w = window_();
		await w.open();
		w.app.project.busy = 'Importing';
		w.live();
		await w.end();
		expect(w.tests.held.map((r) => w.tests.runSaid(r))).toEqual(['The project is busy. The run is added next.']);
		w.app.project.busy = null;
		const real = w.app.analysis.request.bind(w.app.analysis);
		let during: unknown;
		(w.app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown>) => {
			if (method === 'runs.delete') during = [w.tests.held.map((r) => w.tests.runSaid(r)), w.tests.runLine(w.runs.random)?.text];
			if (method === 'project.add_run') throw new RequestError('refused', 'another', method, 'other_project');
			return real(method, params);
		};
		await w.tests.settle();
		expect(during).toEqual([['It is being added now.'], 'Adding the run to Bracket Qual.']);
		expect(w.tests.held.map((r) => w.tests.runSaid(r))).toEqual(['The analysis service has another project open. The run is safe in its folder, and is added once the service has this one again.']);
	});

	it('that is in its home already waits for nothing: no other project is offered it, or says that it waits', async () => {
		const w = window_();
		await w.open();
		w.set.unfinished = Infinity;
		w.live();
		await w.end();
		expect([w.tests.waiting.length, w.tests.held]).toEqual([1, []]);
		await ask(w, 'project.save', {});
		await w.open(DECK);
		const line = w.tests.runLine(w.runs.random)!;
		expect([w.tests.held, line.tone, line.again]).toEqual([[], 'pass', undefined]);
		expect(line.text).toMatch(/^Added to Random, X Axis as Run 4, in Bracket Qual\./);
		await w.tests.again(FOLDER);
		await expect(w.tests.bring(FOLDER)).rejects.toThrow('This run is in Bracket Qual already. Open that project to see it.');
		expect(w.count('project.add_run')).toBe(1);
		// it is put right in its home, whenever that is open again
		await w.open();
		w.set.unfinished = 0;
		await w.tick();
		expect([w.count('project.add_run'), w.tests.waiting]).toEqual([2, []]);
	});

	it('and goes in again as a whole where its home was left without a save', async () => {
		const w = window_();
		await w.open();
		w.set.unfinished = Infinity;
		w.live();
		await w.end();
		w.set.unfinished = 0;
		await w.open();
		await w.tick();
		expect([w.count('project.add_run'), w.tests.waiting, w.app.project.summary!.tests![0].runs.length]).toEqual([2, [], 4]);
	});

	it('promises to be put right only while the control service that made it is there, and is not watched for good', async () => {
		const w = window_();
		await w.open();
		w.set.unfinished = Infinity;
		w.live();
		await w.end();
		expect(w.tests.runLine(w.runs.random)!.text).toMatch(/once it is\.$/);
		w.set.connected = false;
		expect(w.tests.runLine(w.runs.random)!.text).toMatch(/Its folder is not finished\.$/);
		w.set.connected = true;
		w.runs.random = { isLive: false, run: null };
		expect(w.tests.runLine(w.runs.random)).toBeNull();
		const real = Date.now();
		vi.spyOn(Date, 'now').mockReturnValue(real + 25 * 3600_000);
		await w.tick();
		expect(w.tests.waiting).toEqual([]);
	});

	it('made with no project open goes to the project first chosen on the landing page, and not to the blank one behind it', async () => {
		const w = window_();
		const landing = vi.spyOn(w.app.landing, 'page', 'get').mockReturnValue('landing');
		w.set.away = true;
		w.tests.applied('random', {}, 'typed');
		w.live();
		await w.end();
		w.set.away = false;
		w.app.project.apply(((await w.project.methods['project.new']({}, {} as never)) as { project: ProjectSummary }).project);
		await w.tick();
		expect([w.count('project.add_run'), w.count('project.apply_setup')]).toEqual([0, 0]);
		expect(w.tests.held.map((r) => w.tests.runSaid(r))).toEqual(['No project was open when it was made. It goes to the project that is opened or made here. The run is safe in its folder.']);
		expect(w.tests.heldSetups.map((s) => w.tests.setupSaid(s))).toEqual(['No project was open when it was applied. It goes to the project that is opened or made here.']);
		landing.mockReturnValue(null);
		await w.open();
		await w.tick();
		expect([w.count('project.add_run'), w.count('project.apply_setup'), w.tests.waiting, w.tests.setups]).toEqual([1, 1, [], []]);
	});

	it('made with no project open in a window that is closed says so in the next one, on the landing page and in a project', async () => {
		const storage = shelf();
		const before = window_({ storage, page: 'before' });
		before.set.away = true;
		before.live();
		await before.end();
		before.close();
		const w = window_({ storage, page: 'one' });
		const landing = vi.spyOn(w.app.landing, 'page', 'get').mockReturnValue('landing');
		await w.tick();
		const why = 'No project was open in its window when it was made, so its project is not known. The run is safe in its folder.';
		expect(w.tests.held.map((r) => w.tests.runSaid(r))).toEqual([why]);
		landing.mockReturnValue(null);
		await w.open();
		await w.tick();
		expect([w.tests.held.map((r) => w.tests.runSaid(r)), w.tests.held.map((r) => w.tests.mayAdd(r)), w.count('project.add_run')]).toEqual([[why], [true], 0]);
	});

	it('is noted from its start, and asked about where no window here started it', async () => {
		const w = window_({ controls: false });
		await w.open();
		w.live();
		expect(w.tests.waiting).toEqual([]);
		w.set.controls = true;
		w.live();
		await w.end();
		await w.tick();
		expect([w.count('project.add_run'), w.tests.held.length]).toEqual([0, 1]);
		expect(w.tests.runLine(w.runs.random)).toMatchObject({ text: 'It was not started from a window here, so its project is not known. The run is safe in its folder.', again: { label: 'Add to This Project' } });
		w.tests.runLine(w.runs.random)!.again!.act();
		await vi.waitFor(() => expect([w.count('project.add_run'), w.tests.waiting]).toEqual([1, []]));
	});

	describe('that an agent starts', () => {
		/** `w` handed the station to an agent, or only sees that another window did. */
		const agentHas = (w: ReturnType<typeof window_>, fromHere: boolean) => {
			w.set.controls = false;
			w.app.acquire.agent.holder = { kind: 'agent', name: 'Bench Agent', present: true, level: 3, handedLevel: 3, scope: 'until_taken_back', handedBy: 'R. Person', stopOn: [], suspended: null };
			Object.defineProperty(w.app.acquire, 'handedToAgent', { configurable: true, get: () => fromHere });
		};

		it('goes into the project of the window that handed the station over, and says who ran it', async () => {
			const w = window_();
			await w.open();
			agentHas(w, true);
			w.live();
			expect(w.tests.waiting).toMatchObject([{ folder: FOLDER, page: 'one', agent: 'Bench Agent', state: 'live' }]);
			await w.end();
			await vi.waitFor(() => expect([w.count('project.add_run'), w.tests.waiting]).toEqual([1, []]));
			expect(w.tests.runLine(w.runs.random)!.text).toMatch(/^An agent \(Bench Agent\) ran it\. Added to .*Bracket Qual/);
		});

		it('is still that window\'s where the seat comes back to the person before it ends', async () => {
			const w = window_();
			await w.open();
			agentHas(w, true);
			w.live();
			w.app.acquire.agent.holder = null;
			Object.defineProperty(w.app.acquire, 'handedToAgent', { configurable: true, get: () => false });
			w.set.controls = true;
			w.live();
			await w.end();
			await vi.waitFor(() => expect([w.count('project.add_run'), w.tests.waiting]).toEqual([1, []]));
		});

		it('waits in the list where no window here handed it over, and goes in by a person\'s word', async () => {
			const w = window_();
			await w.open();
			agentHas(w, false);
			w.live();
			await w.end();
			await w.tick();
			expect([w.count('project.add_run'), w.tests.held.length]).toEqual([0, 1]);
			const line = w.tests.runLine(w.runs.random)!;
			expect(line.text).toMatch(/^An agent \(Bench Agent\) started it, and no window here/);
			expect(line.again!.label).toBe('Add to This Project');
			line.again!.act();
			await vi.waitFor(() => expect([w.count('project.add_run'), w.tests.waiting]).toEqual([1, []]));
		});

		it('waits for a person where it ran while no project was open, and not for the next one opened', async () => {
			const w = window_();
			const landing = vi.spyOn(w.app.landing, 'page', 'get').mockReturnValue('landing');
			agentHas(w, true);
			w.live();
			await w.end();
			landing.mockReturnValue(null);
			await w.open();
			await w.tick();
			expect([w.count('project.add_run'), w.tests.held.length]).toEqual([0, 1]);
		});

		it('is added once, by the window that handed it over, whichever of two noted it first', async () => {
			for (const watcherFirst of [true, false]) {
				const storage = shelf();
				const [giver, watcher] = [window_({ storage, page: 'one' }), window_({ storage, page: 'two' })];
				await giver.open();
				await watcher.open(DECK);
				agentHas(giver, true);
				agentHas(watcher, false);
				for (const w of watcherFirst ? [watcher, giver] : [giver, watcher]) w.live();
				expect(giver.tests.waiting).toMatchObject([{ folder: FOLDER, page: 'one', agent: 'Bench Agent' }]);
				for (const w of watcherFirst ? [watcher, giver] : [giver, watcher]) await w.end();
				await watcher.tick();
				await giver.tick();
				await vi.waitFor(() => expect([giver.count('project.add_run'), watcher.count('project.add_run'), giver.tests.waiting]).toEqual([1, 0, []]));
			}
		});
	});

	it('is not over because another window has not heard of it yet', async () => {
		const storage = shelf();
		const first = window_({ storage, page: 'one' });
		const other = window_({ storage, page: 'two', controls: false });
		await first.open();
		await other.open(DECK);
		other.runs.random = { isLive: false, run: { state: 'completed', record: { folder: '/data/an earlier run' } } };
		first.live();
		await other.tick();
		first.live();
		expect([first.tests.waiting[0].state, first.count('project.add_run'), first.count('runs.delete')]).toEqual(['live', 0, 0]);
		await first.end();
		expect(first.count('project.add_run')).toBe(1);
	});

	it('of a station that is gone is not called live for good: its folder tells of its end, or a person does', async () => {
		const storage = shelf();
		const before = window_({ storage, page: 'before' });
		await before.open();
		(before.app.config as { controlUrl: string }).controlUrl = 'ws://127.0.0.1:9';
		before.live();
		before.close();
		const w = window_({ storage, page: 'one' });
		await w.open(DECK);
		w.set.unfinished = 1;
		await w.tick();
		expect(w.tests.held.map((r) => [r.state, w.tests.isUnseen(r)])).toEqual([['live', true]]);
		await w.tick();
		expect(w.tests.held.map((r) => r.state)).toEqual(['waiting']);
		expect(w.count('project.add_run')).toBe(0);
	});

	it('and never finished its folder is added where a person says so', async () => {
		const storage = shelf();
		const before = window_({ storage, page: 'before' });
		await before.open();
		(before.app.config as { controlUrl: string }).controlUrl = 'ws://127.0.0.1:9';
		before.live();
		before.close();
		const w = window_({ storage, page: 'one' });
		await w.open();
		w.set.unfinished = Infinity;
		await w.tick();
		expect(w.tests.held.map((r) => w.tests.whyWaits(r))).toEqual(['Its folder does not say that it has ended. It is added here once it does.']);
		await w.tests.again(FOLDER);
		expect([w.count('project.add_run'), w.tests.waiting[0].early]).toEqual([1, true]);
	});

	it('of a station no open window is on, as the Simulate frame\'s once it is closed, is added once its folder is finished', async () => {
		const project = new MockProject(), storage = shelf();
		const frame = window_({ project, storage, page: 'frame' });
		await frame.open();
		(frame.app.config as { controlUrl: string }).controlUrl = 'ws://127.0.0.1:9';
		frame.live();
		frame.close();
		const w = window_({ project, storage, page: 'one' });
		w.app.project.apply(frame.app.project.summary!);
		w.runs.random = { isLive: false, run: { state: 'idle' } };
		w.set.unfinished = 1;
		await w.tick();
		// its own station has nothing to do with it, and the folder is not finished
		expect([w.count('project.add_run'), w.tests.waiting[0].state]).toEqual([0, 'live']);
		await w.tick();
		expect([w.count('project.add_run'), w.tests.waiting]).toEqual([1, []]);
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
		// the page is loaded again, under the name it had
		const after = window_({ project, storage, page: 'one' });
		expect(after.tests.waiting.map((r) => [r.folder, r.state])).toEqual([[FOLDER, 'waiting']]);
		expect(after.tests.due).toBe(false);
		after.app.project.apply(before.app.project.summary!);
		expect(after.tests.due).toBe(true);
		await after.tests.settle();
		expect([after.count('project.add_run'), after.sent('project.add_run'), after.tests.waiting]).toEqual([1, { path: FOLDER, test: 'mock-x', opened: after.app.project.summary!.opened, home: { opened: after.app.project.summary!.opened, id: 'mock-bracket-qual', file: QUAL } }, []]);
		// and the next page has nothing to do
		expect(window_({ project, storage, page: 'four' }).tests.waiting).toEqual([]);
	});

	it('that was live as the page was loaded again is added all the same', async () => {
		const project = new MockProject(), storage = shelf();
		const before = window_({ project, storage, page: 'one' });
		await before.open();
		before.live();
		const after = window_({ project, storage, page: 'one' });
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
		w.app.project.apply({ ...w.app.project.summary!, opened: 'another', id: 'another', file: '/Projects/Other.hforge', key: '/projects/other.hforge', title: 'Other', tests: [], runs: [], objects: [] });
		await w.tests.settle();
		expect([w.count('project.add_run'), w.tests.due]).toEqual([0, false]);
		expect(w.tests.runLine(w.runs.random)).toMatchObject({ text: 'It was made in Bracket Qual, which is not the project open now, and waits for it. The run is safe in its folder.', again: { label: 'Add to This Project' } });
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
	it('is not removed, nor anything asked, while a run is live', async () => {
		const w = window_();
		await w.open();
		const test = w.app.project.summary!.tests![0];
		const live = vi.spyOn(w.app.tests, 'live', 'get').mockReturnValue('random');
		expect([await w.tests.remove(test), w.questions, w.app.project.error]).toEqual([false, [], 'A run is live, and nothing is asked over it. The test can be removed once it has ended.']);
		// nor over one that started as the service was asked
		live.mockReturnValue(null);
		const asked = w.tests.remove(test);
		live.mockReturnValue('random');
		expect([await asked, w.questions, w.count('project.remove_test')]).toEqual([false, [], 0]);
		live.mockReturnValue(null);
		expect(await w.tests.remove(test)).toBe(true);
	});

	it('is made for a series as soon as it can be, where it could not be as the series was loaded', async () => {
		const w = window_();
		await w.open();
		w.set.away = true;
		await w.tests.seriesLoaded('Qual Series');
		expect(w.tests.setupTold.series?.text).toMatch(/no test for it yet: the analysis service is not answering/);
		w.set.away = false;
		expect(w.tests.due).toBe(true);
		await w.tests.settle();
		expect([w.tests.at('series')?.name, w.tests.setupTold.series, w.tests.due]).toEqual(['Qual Series', undefined, false]);
		// refused, it is not asked for over and over, and is once the project is another
		w.set.refuse = 'project.new_test';
		await w.tests.seriesLoaded('Second Series');
		expect([w.count('project.new_test'), w.tests.due]).toEqual([2, false]);
		w.set.refuse = null;
		w.app.project.apply({ ...w.app.project.summary! });
		await w.tests.settle();
		expect(w.tests.at('series')?.name).toBe('Second Series');
	});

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

describe('a save whose answer never came', () => {
	beforeEach(() => void vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'], shouldAdvanceTime: true }));
	afterEach(() => void vi.useRealTimers());

	/** The connection breaks as the save is under way, `after` the file was written or before. */
	async function cut(after: boolean, path?: string, before?: (w: ReturnType<typeof window_>) => void) {
		const w = window_();
		w.app.analysis.opens += 1;
		await w.app.project.connected();
		await w.open();
		before?.(w);
		const { opens } = w.app.analysis;
		const real = w.app.analysis.request.bind(w.app.analysis);
		(w.app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown>) => {
			if (method !== 'project.save' || w.app.analysis.opens > opens) return real(method, params);
			if (after) await real(method, params);
			w.set.away = true;
			throw new RequestError('disconnected', 'project.save was cut off: the connection closed', method);
		};
		// from the box that asks for the path, which must not go on to say that it was not saved
		w.app.project.asking = 'save';
		expect(await w.app.project.save(path)).toBe(false);
		expect(w.app.project.asking).toBeNull();
		const said = w.app.project.unsure;
		expect([w.app.project.error, said?.written, said?.words]).toEqual([null, 'asking', expect.stringMatching(/^The analysis service went away before it said whether .* was written\. The file is looked at once the service is back\.$/)]);
		w.set.away = false;
		w.app.analysis.opens += 1;
		await w.app.project.connected();
		await vi.waitFor(() => expect(w.app.project.unsure?.written).not.toBe('asking'));
		return w;
	}

	it.each([JOB2, JOB2.replace('.hforge', '')])('is looked up once the service is back, and is said to have been written where it was: %s', async (path) => {
		const w = await cut(true, path);
		expect(w.app.project.unsure).toMatchObject({ path: JOB2, written: 'yes', words: 'Job2.hforge was written: it was not there before the save.' });
		await w.app.project.save();
		expect(w.app.project.unsure).toBeNull();
	});

	it('and not to have been where the file is as it was, is not there, or cannot be looked at', async () => {
		expect((await cut(false)).app.project.unsure).toMatchObject({ written: 'no', words: 'Bracket Qual.hforge had not been written when it was looked at; it may still be being written.' });
		expect((await cut(false, JOB2)).app.project.unsure).toMatchObject({ written: 'no', words: 'Job2.hforge had not been written when it was looked at; it may still be being written.' });
	});

	it('looks once more a little later, and puts right what it said where the file was written after all', async () => {
		for (const path of [undefined, JOB2]) {
			const w = await cut(false, path);
			const looks = vi.fn(w.project.methods['project.describe']);
			w.project.methods['project.describe'] = looks;
			await vi.advanceTimersByTimeAsync(LOOK_AGAIN_MS / 2);
			expect(looks).not.toHaveBeenCalled();
			// the service was only frozen, and wrote it once it went on
			await w.app.analysis.request('project.save', path ? { path } : {});
			await vi.advanceTimersByTimeAsync(LOOK_AGAIN_MS / 2);
			expect(w.app.project.unsure).toMatchObject({ written: 'yes', words: expect.stringMatching(/ was written: it (has changed since|was not there) before the save\.$/) });
			await vi.advanceTimersByTimeAsync(5 * LOOK_AGAIN_MS);
			expect(looks).toHaveBeenCalledTimes(1);
		}
	});

	it('looks once more too where the service was still silent at the first look', async () => {
		const w = await cut(true, undefined, (it_) => {
			const real = it_.project.methods['project.describe'];
			let asked = 0;
			it_.project.methods['project.describe'] = (params, ctx) => {
				// the first is what the file was before the save
				if (++asked === 2) throw new RequestError('timeout', 'The analysis service went silent.', 'project.describe');
				return real(params, ctx);
			};
		});
		expect(w.app.project.unsure).toMatchObject({ written: 'unknown', words: 'Bracket Qual.hforge cannot be looked at now: The analysis service went silent.' });
		await vi.advanceTimersByTimeAsync(2 * LOOK_AGAIN_MS);
		expect(w.app.project.unsure).toMatchObject({ written: 'yes', words: 'Bracket Qual.hforge was written: it has changed since before the save.' });
	});

	it('and leaves what it said where nothing was written, and looks at no later save for it', async () => {
		const w = await cut(false);
		const looks = vi.fn(w.project.methods['project.describe']);
		w.project.methods['project.describe'] = looks;
		await vi.advanceTimersByTimeAsync(5 * LOOK_AGAIN_MS);
		expect(looks).toHaveBeenCalledTimes(1);
		expect(w.app.project.unsure).toMatchObject({ written: 'no', words: expect.stringContaining('had not been written when it was looked at') });
		const put = await cut(false);
		// a later save has its own look, and is not looked at for the one before it
		const later = (put.app.project.unsure = { ...put.app.project.unsure!, written: 'asking' });
		await vi.advanceTimersByTimeAsync(5 * LOOK_AGAIN_MS);
		expect(put.app.project.unsure).toBe(later);
	});

	it('goes by what the file was before, and not by the time of any clock', async () => {
		const clock = (s: number) => (w: ReturnType<typeof window_>) => void (filesOf(w).get(QUAL)!.changed_unix = Date.now() / 1000 + s);
		// a file on a server whose clock is a minute ahead, and one saved a second ago
		for (const s of [60, -1]) expect((await cut(false, undefined, clock(s))).app.project.unsure).toMatchObject({ written: 'no' });
		expect((await cut(true, undefined, clock(60))).app.project.unsure).toMatchObject({ written: 'yes', words: 'Bracket Qual.hforge was written: it has changed since before the save.' });
	});

	it('says that it is not known where nothing told what the file was before', async () => {
		const mute = (w: ReturnType<typeof window_>) => {
			const real = w.project.methods['project.describe'];
			// a drive that does not answer: the save is not held up by it for long
			w.project.methods['project.describe'] = () => ((w.project.methods['project.describe'] = real), new Promise(() => {}) as never);
		};
		const done = cut(true, undefined, mute);
		await vi.advanceTimersByTimeAsync(5_000);
		expect((await done).app.project.unsure).toMatchObject({ written: 'unknown', words: 'Bracket Qual.hforge is there, but what it was before the save is not known.' });
	});

	it('says of an export that a copy was written', async () => {
		expect((await cut(true, '/Projects/Bracket/Out.mat')).app.project.unsure).toMatchObject({ written: 'yes', exported: true });
		expect((await cut(true, JOB2)).app.project.unsure).toMatchObject({ exported: false });
	});
});
