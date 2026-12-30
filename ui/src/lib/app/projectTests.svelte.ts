/**
 * The project's tests, as the shell works in them.
 *
 * - Each test screen works in one test of the project: the one its setup was opened from, the one it
 *   was started for, or the one its first Apply Setup made. That is the test on screen.
 * - Apply Setup saves the setup and the channel table there (`project.apply_setup`), once the control
 *   service has taken them. Nothing here is waited for: a save that failed is said, and the setup is
 *   applied all the same.
 * - A run this window started or steered is noted from arm on, and added to the project when it has
 *   ended (`project.add_run`), once, in the test it ran in. While the analysis service is away it
 *   waits in a list the page keeps through a reload. The project is not saved by any of this.
 */
import type { TestTypeId } from '$lib/acquire/testTypes.svelte';
import { workspaceForRun } from '$lib/acquire/runOpen.svelte';
import { MODULE_TITLES, SETUP_MODULES, type SavedSetupEntry, type SetupModule, type TestSetupObject } from '$lib/acquire/setupFiles/setupFile';
import { hostFor } from '$lib/acquire/setupFiles/setupHosts';
import { setupFilesOf } from '$lib/acquire/setupFiles/setupFilesOf';
import { screenOf } from '$lib/acquire/setupFiles/testFrom.svelte';
import { confirmFirst } from '$lib/project/files';
import { projectName } from '$lib/project/names';
import { runLabel } from '$lib/project/testTree';
import { RequestError } from '$lib/protocol/client.svelte';
import { PROTOCOL, type AddedRun, type ProjectRun, type ProjectSummary, type ProjectTest } from '$lib/protocol/types';
import { setRunInProject, type RunInProject, type RunTold as Told } from '$lib/acquire/runInProject.svelte';
import type { AppState } from './state.svelte';

/** What a test of the project is run with: a setup's module, or a series. */
export type TestModule = SetupModule | 'series';

export const isTestModule = (module: string): module is TestModule => module === 'series' || (SETUP_MODULES as readonly string[]).includes(module);
export const moduleOf = (screen: TestTypeId): TestModule => (screen === 'shock' ? 'classical_shock' : screen);
export const screenFor = (module: TestModule): TestTypeId => (module === 'series' ? 'series' : screenOf(module));
export const moduleTitle = (module: string): string => (module === 'series' ? 'Test Series' : (MODULE_TITLES[module as SetupModule] ?? module));

const PLACES = 'hertzforge.tests.places.v1';
const WAITING = 'hertzforge.runs.waiting.v1';
const SAVED = 'hertzforge.tests.saved.v1';
/** As many tests as are remembered by what was last saved in them. */
const REMEMBERED = 60;
/** How long a run's folder is given to be finished once its run has ended, and how often it is asked for. */
const FINISH_MS = 20_000;
const ASK_MS = 250;

/** The project a run was made in, for a run that waits: it goes into no other by itself. */
interface Home {
	file: string | null;
	title: string;
}

/** A run this window saw live, until the project has it. */
export interface WaitingRun {
	folder: string;
	screen: TestTypeId;
	module: TestModule;
	/** The test on screen as it ran; null leaves the place to the service. */
	test: string | null;
	home: Home;
	/** The page that saw it. */
	page: string;
	/** `live` until it ends; `waiting` for the service, or for its own project; `refused` until it is tried again. */
	state: 'live' | 'waiting' | 'refused';
	why?: string;
}

/** What of a test's store is read to see a run come and go. */
interface RunSeen {
	isLive?: boolean;
	run?: { state: string; record?: { folder: string } | null } | null;
}

interface Owed {
	module: SetupModule;
	setup: TestSetupObject;
	channels: unknown[] | null;
	environments: Record<string, unknown>;
	key: string;
}

/** A draft's key made short, to tell by it later whether the draft is the same. */
function shortened(key: string): string {
	let h = 0x811c9dc5;
	for (let i = 0; i < key.length; i++) h = Math.imul(h ^ key.charCodeAt(i), 0x01000193);
	return `${key.length}:${(h >>> 0).toString(16)}`;
}

/** Where a run's folder is, however it was written: a trailing separator, or the other kind of one. */
const plain = (folder: string): string => folder.replace(/\\/g, '/').replace(/\/+$/, '');
export const sameFolder = (a: string, b: string): boolean => plain(a) === plain(b);

const isAway = (err: unknown): boolean => err instanceof RequestError && (err.code === 'offline' || err.code === 'disconnected');
const said = (err: unknown): string => (err instanceof Error ? err.message : String(err));

function storageNow(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

export interface ProjectTestsOptions {
	storage?: Storage | null;
	page?: string;
	/** The setup files of a module's screen; a test gives its own. */
	filesOf?: typeof setupFilesOf;
	keyOf?: (app: AppState, module: SetupModule) => string;
	confirm?: typeof confirmFirst;
	pause?: (ms: number) => Promise<void>;
}

export class ProjectTests implements RunInProject {
	/** The test each screen works in, by its module. */
	private places = $state.raw<Partial<Record<TestModule, string>>>({});
	/** The draft as it was last saved in, or opened from, each test: its key made short, by the test's id. */
	private saved = $state.raw<Record<string, string>>({});
	/** Runs on their way to the project, oldest first. */
	waiting = $state.raw<WaitingRun[]>([]);
	/** What became of the last save of each module's setup, where that is worth a line. */
	setupTold = $state.raw<Partial<Record<TestModule, Told>>>({});
	/** Where a run went, by its folder. */
	private added = $state.raw<Record<string, string>>({});
	/** The folder being added now. */
	adding = $state<string | null>(null);
	/** A setup of the project a screen was opened for, until its setup bar has taken it up. */
	wanted = $state.raw<{ module: SetupModule; name: string; test: string | null } | null>(null);

	private readonly storage: Storage | null;
	private readonly page: string;
	private readonly filesOf: typeof setupFilesOf;
	private readonly keyOf: (app: AppState, module: SetupModule) => string;
	private readonly confirm: typeof confirmFirst;
	private readonly pause: (ms: number) => Promise<void>;
	/** One change of the project at a time, in the order they were asked for. */
	private last: Promise<unknown> = Promise.resolve();
	private owed = new Map<SetupModule, Owed>();

	constructor(
		private readonly app: AppState,
		options: ProjectTestsOptions = {}
	) {
		this.storage = options.storage === undefined ? storageNow() : options.storage;
		this.page = options.page ?? '';
		this.filesOf = options.filesOf ?? setupFilesOf;
		this.keyOf = options.keyOf ?? ((of, module) => hostFor(of, module).key());
		this.confirm = options.confirm ?? confirmFirst;
		this.pause = options.pause ?? ((ms) => new Promise((done) => setTimeout(done, ms)));
		this.places = this.read<Partial<Record<TestModule, string>>>(PLACES, {});
		this.saved = this.read<Record<string, string>>(SAVED, {});
		this.waiting = this.stored();
		setRunInProject(this);
	}

	private read<T>(key: string, none: T): T {
		try {
			return (JSON.parse(this.storage?.getItem(key) ?? 'null') as T | null) ?? none;
		} catch {
			return none;
		}
	}
	private write(key: string, value: unknown): void {
		try {
			this.storage?.setItem(key, JSON.stringify(value));
		} catch {
			/* storage refused: it lasts as long as the page */
		}
	}
	/** The list is every window's, and each writes only what it saw: another's runs stay as they are, but for one this window took over or was done with. */
	private setWaiting(next: WaitingRun[]): void {
		const gone = this.waiting.filter((was) => !next.some((r) => r.folder === was.folder)).map((r) => r.folder);
		const mine = next.filter((r) => r.page === this.page);
		const others = this.stored().filter((r) => r.page !== this.page && !gone.includes(r.folder) && !mine.some((m) => m.folder === r.folder));
		this.waiting = next;
		this.write(WAITING, [...others, ...mine]);
	}
	private stored(): WaitingRun[] {
		const kept = this.read<WaitingRun[]>(WAITING, []);
		return Array.isArray(kept) ? kept.filter((r) => r && typeof r.folder === 'string' && !!r.home) : [];
	}

	private get summary(): ProjectSummary | null {
		return this.app.project.summary;
	}
	get all(): ProjectTest[] {
		return this.summary?.tests ?? [];
	}

	// ---- the test on screen -------------------------------------------------------------------

	/** The test `module`'s screen works in, while the project holds it. */
	at(module: TestModule): ProjectTest | null {
		const id = this.places[module];
		return this.all.find((t) => t.id === id && t.module === module) ?? null;
	}

	/** `module`'s screen works in this test from now on. */
	place(module: TestModule, test: string): void {
		if (this.places[module] === test) return;
		this.places = { ...this.places, [module]: test };
		this.write(PLACES, this.places);
	}

	/** Which test a screen works in, and whether what it shows is saved there: a line of its setup bar and its Run card. */
	line(module: TestModule): string {
		const test = this.at(module);
		const project = this.summary ? projectName(this.summary.title, this.summary.file) : null;
		if (!test) return module === 'series' ? 'In no test of the project yet. Loading a series makes one.' : 'In no test of the project yet. Apply Setup makes one.';
		const where = !project || project === 'Project' ? 'the project' : project;
		if (module === 'series') return `${test.name}, in ${where}`;
		if (!test.setup) return `${test.name}, in ${where}. Apply Setup saves the setup in it.`;
		const key = this.saved[test.id];
		if (key === undefined) return `${test.name}, in ${where}`;
		return key === shortened(this.keyOf(this.app, module)) ? `${test.name}, saved in ${where}` : `${test.name}, in ${where}. The setup has changes that Apply Setup saves.`;
	}

	private keep(test: string, key: string): void {
		const { [test]: _, ...others } = this.saved;
		this.saved = Object.fromEntries([...Object.entries(others), [test, shortened(key)]].slice(-REMEMBERED));
		this.write(SAVED, this.saved);
	}

	/** The screen now holds this test's setup as it is saved. */
	opened(module: SetupModule, test: string | null): void {
		if (!test) return;
		this.place(module, test);
		this.keep(test, this.keyOf(this.app, module));
		this.tellSetup(module, null);
	}

	private tellSetup(module: TestModule, told: Told | null): void {
		const next = { ...this.setupTold };
		if (told) next[module] = told;
		else delete next[module];
		this.setupTold = next;
	}

	// ---- Apply Setup --------------------------------------------------------------------------

	/**
	 * The control service took `config`: it and the channel table are saved in the test on screen, or
	 * in a new one. Read here and now, sent after: what is typed next is not what was applied.
	 */
	applied(module: SetupModule, config: object, key: string): void {
		try {
			const { host, origin } = this.filesOf(this.app, module);
			const plainly = <T>(v: T): T => JSON.parse(JSON.stringify(v)) as T;
			const setup = plainly({
				module,
				protocol: host.protocol() ?? PROTOCOL,
				config,
				table: host.table(),
				title: host.title(),
				notes: '',
				origin: origin.recorded,
				...(host.referenceName?.() ? { reference_name: host.referenceName() } : {})
			}) as unknown as TestSetupObject;
			this.owed.set(module, { module, setup, channels: plainly(host.rows()), environments: plainly(this.app.acquire.tableEnvironments ?? {}), key });
		} catch (err) {
			this.tellSetup(module, { tone: 'warn', text: `The setup is applied. It was not saved in the project: ${said(err)}` });
			return;
		}
		void this.settle();
	}

	private async saveSetup(owed: Owed): Promise<void> {
		const { module, setup, channels, environments, key } = owed;
		const test = this.at(module)?.id;
		try {
			const res = await this.app.analysis.request<{ test: string; setup: string; table: string | null; project: ProjectSummary }>('project.apply_setup', { ...(test ? { test } : {}), setup, ...(channels?.length ? { channels, environments } : {}) });
			this.done(owed);
			this.app.project.apply(res.project, false);
			this.place(module, res.test);
			this.keep(res.test, key);
			this.tellSetup(module, null);
			this.told();
		} catch (err) {
			if (isAway(err)) {
				this.tellAway(module);
				return;
			}
			this.done(owed);
			this.tellSetup(module, { tone: 'warn', text: `The setup is applied. It was not saved in the project: ${said(err)}` });
		}
	}
	/** Taken, unless a later setup of the same screen is waiting by now. */
	private done(owed: Owed): void {
		if (this.owed.get(owed.module) === owed) this.owed.delete(owed.module);
	}
	private tellAway(module: SetupModule): void {
		this.tellSetup(module, { tone: 'warn', text: 'The setup is applied. It is not in the project yet: the analysis service is not answering. It is saved there once the service is back, while this page stays up.' });
	}

	/** A series was loaded: the test of its own that its runs go to, made where the project has none of its name. */
	async seriesLoaded(name: string | null): Promise<void> {
		if (!name) return;
		await this.inTurn(async () => {
			const here = this.all.find((t) => t.module === 'series' && t.name === name);
			if (here) return this.place('series', here.id);
			try {
				await this.make('series', name);
				this.tellSetup('series', null);
			} catch (err) {
				this.tellSetup('series', { tone: 'warn', text: `The series is loaded. The project has no test for it yet: ${said(err)}` });
			}
		});
	}

	// ---- runs that end ------------------------------------------------------------------------

	/** A run is this window's to add while it holds the station's control, or where nobody does and the window saw it. */
	private isMine(run: WaitingRun): boolean {
		const { acquire } = this.app;
		return acquire.isController || (run.page === this.page && !acquire.session?.controller?.present);
	}

	/**
	 * Look over every test's run: one that is live is noted by the window that holds control, and one
	 * that has ended goes to the project. Called whenever a run, the control or the project changes.
	 */
	see(): void {
		const inControl = this.app.acquire.isController;
		const home = this.summary ? this.home : null;
		let next = this.waiting;
		for (const [screen, store] of Object.entries(this.app.runs) as [TestTypeId, RunSeen][]) {
			const run = store.run;
			// a store that has not heard from the control service says nothing of its run
			if (!run) continue;
			const live = store.isLive ? (run.record?.folder ?? null) : null;
			next = next.flatMap((r) => {
				if (r.state !== 'live' || r.screen !== screen) return [r];
				if (store.isLive && (!live || sameFolder(live, r.folder))) {
					// the project it ends in is the one it goes to, by whatever name that was saved meanwhile
					const test = r.test ?? this.at(r.module)?.id ?? null;
					return [home && (home.file !== r.home.file || home.title !== r.home.title || test !== r.test) ? { ...r, home, test } : r];
				}
				// another window has the station by now, and adds it
				if (!this.isMine(r)) return r.page === this.page ? [] : [r];
				return [{ ...r, page: this.page, home: home ?? r.home, state: 'waiting' as const }];
			});
			if (!live || !inControl || next.some((r) => sameFolder(r.folder, live))) continue;
			const module = screen === 'mimo_random' && this.app.series.underWay ? 'series' : moduleOf(screen);
			next = [...next, { folder: live, screen, module, test: this.at(module)?.id ?? null, home: this.home, page: this.page, state: 'live' }];
		}
		if (next.length === this.waiting.length && next.every((r, i) => r === this.waiting[i])) return;
		const ended = next.some((r) => r.state === 'waiting' && this.waiting.some((was) => was.folder === r.folder && was.state === 'live'));
		this.setWaiting(next);
		// the project is named once its first run is in it: the run is what it would be named for
		if (ended) void this.settle().then(() => this.app.project.runEnded());
	}

	private get home(): Home {
		return { file: this.summary?.file ?? null, title: this.summary?.title ?? '' };
	}
	/** The project open now is the one the run was made in: its file, or while it had none, one that has none or its name. */
	private inHome(run: WaitingRun): boolean {
		const now = this.home;
		return run.home.file ? run.home.file === now.file : !now.file || now.title === run.home.title;
	}
	/** The runs that wait here to be asked about: refused, or made in a project that is not the one open. */
	get held(): WaitingRun[] {
		return this.waiting.filter((r) => r.state !== 'live' && this.adding !== r.folder && this.whyWaits(r) !== null);
	}
	/** Why a run that ended is not in the project, or null where it is on its way. */
	whyWaits(run: WaitingRun): string | null {
		if (run.state === 'refused') return run.why ?? 'The analysis service refused it.';
		if (!this.app.analysis.isOpen) return 'The analysis service is not answering. The run is safe in its folder, and is added once the service is back.';
		if (this.summary && !this.inHome(run)) return `It was run in ${projectName(run.home.title, run.home.file)}, which is not the project open now. The run is safe in its folder.`;
		return null;
	}
	private get ready(): boolean {
		// a connection has a blank project of its own until this page has its project back on it: what is sent before that goes with the blank one
		return this.app.analysis.isOpen && this.app.project.bringing === null && this.summary !== null;
	}

	private inTurn<T>(act: () => Promise<T> | T): Promise<T> {
		const turn = this.last.then(act);
		this.last = turn.catch(() => undefined);
		return turn;
	}

	/** What waits is sent, in order: setups before runs, so that a run finds its test. */
	settle(): Promise<void> {
		return this.inTurn(async () => {
			for (const owed of [...this.owed.values()]) {
				if (!this.ready) this.tellAway(owed.module);
				else await this.saveSetup(owed);
			}
			// what another window has done with meanwhile is not this one's any more
			const stored = this.stored();
			if (this.storage) this.waiting = this.waiting.filter((r) => r.page === this.page || stored.some((each) => each.folder === r.folder));
			for (const run of this.waiting) {
				if (run.state !== 'waiting') continue;
				if (!this.ready || this.app.project.busy !== null) continue;
				// one another page saw is that page's to add, unless this one has the station
				if (run.page !== this.page && !this.app.acquire.isController) continue;
				if (this.inHome(run)) await this.add(run);
			}
		});
	}

	/** Whether anything waits that can go now: what the shell calls `settle` by when the service is back. */
	get due(): boolean {
		return this.ready && this.app.project.busy === null && this.adding === null && (this.owed.size > 0 || this.waiting.some((r) => r.state === 'waiting' && this.inHome(r) && (r.page === this.page || this.app.acquire.isController)));
	}

	/**
	 * Return once the folder of a run that ended says so. The control service tells of the end first and
	 * then finishes the files, and a run read in between is one that did not end. The dry run of a
	 * deletion is how the services tell it: it deletes nothing. A folder that never says it, or that
	 * cannot be asked about, is added as it is, and says so itself.
	 */
	private async finished(folder: string): Promise<void> {
		for (let waited = 0; waited < FINISH_MS; waited += ASK_MS) {
			try {
				const { complete } = await this.app.analysis.request<{ complete?: boolean }>('runs.delete', { folder, dry_run: true, not_live: true });
				if (complete !== false) return;
			} catch (err) {
				if (isAway(err)) throw err;
				return;
			}
			await this.pause(ASK_MS);
		}
	}

	private async add(run: WaitingRun): Promise<void> {
		const { folder } = run;
		this.adding = folder;
		const id = run.test ?? this.at(run.module)?.id;
		const test = this.all.find((t) => t.id === id);
		try {
			await this.finished(folder);
			// the connection may have broken meanwhile, and be back with a project of its own: `due` calls again
			if (!this.ready || !this.inHome(run)) return;
			const res = await this.app.project.addRun(folder, test ? { test: test.id } : {});
			this.dropped(folder);
			const module = this.all.find((t) => t.id === res.test)?.module;
			if (module && isTestModule(module) && !this.at(module)) this.place(module, res.test);
			this.added = { ...this.added, [folder]: this.addedSaid(res) };
			this.told();
		} catch (err) {
			// a service that went away meanwhile: the run waits for it
			if (!isAway(err)) this.setWaiting(this.waiting.map((r) => (r.folder === folder ? { ...r, state: 'refused' as const, why: said(err) } : r)));
		} finally {
			this.adding = null;
		}
	}

	private addedSaid(res: AddedRun): string {
		const test = this.all.find((t) => t.id === res.test);
		const at = test?.runs.findIndex((r) => r.record === res.record) ?? -1;
		const where = test ? `${test.name}${at >= 0 ? ` as ${runLabel(test.runs[at], at + 1)}` : ''}` : 'the project';
		const left = res.left.length ? ' Its long time histories stay in the run folder; the project tree lists them, with Bring In.' : '';
		return `Added to ${where}.${left}${this.summary?.modified ? ' The project is not saved yet.' : ''}`;
	}

	private dropped(folder: string): void {
		this.setWaiting(this.waiting.filter((r) => !sameFolder(r.folder, folder)));
	}

	private screenOfStore(store: object): TestTypeId | null {
		return ((Object.entries(this.app.runs) as [TestTypeId, object][]).find(([, each]) => each === store)?.[0]) ?? null;
	}

	testLine(store: object): string | null {
		const screen = this.screenOfStore(store);
		return screen && this.summary ? this.line(screen === 'mimo_random' && this.app.series.underWay ? 'series' : moduleOf(screen)) : null;
	}

	runLine(store: object): Told | null {
		const folder = (store as RunSeen).run?.record?.folder;
		if (!folder || (store as RunSeen).isLive) return null;
		if (this.adding && sameFolder(this.adding, folder)) return { tone: 'pass', text: 'Adding the run to the project.' };
		const run = this.waiting.find((r) => sameFolder(r.folder, folder));
		const why = run && this.whyWaits(run);
		if (why) return { tone: 'warn', text: why, ...(this.ready ? { again: { label: run.state === 'refused' ? 'Try Again' : 'Add to This Project', act: () => void this.again(run.folder) } } : {}) };
		const text = Object.entries(this.added).find(([each]) => sameFolder(each, folder))?.[1];
		return text ? { tone: 'pass', text } : null;
	}

	/** Try a run again, or put one into the project that is open now. */
	async again(folder: string): Promise<void> {
		await this.inTurn(async () => {
			const run = this.waiting.find((r) => r.folder === folder);
			if (run && this.ready) await this.add({ ...run, state: 'waiting' });
		});
	}
	/** The run is not wanted in the project: its folder stays. */
	letGo(folder: string): void {
		this.dropped(folder);
	}
	/** A run folder was deleted: nothing of it waits. */
	forget(folder: string): void {
		this.dropped(folder);
		const added = { ...this.added };
		delete added[folder];
		this.added = added;
	}

	/** The project's own record of the run in `folder`. */
	runIn(folder: string): ProjectRun | null {
		return this.runs.find((r) => r.run_folder !== undefined && sameFolder(r.run_folder, folder)) ?? null;
	}

	/**
	 * A run's objects, selected: from the project where it has the run, else the run is added now.
	 * `more` says its folder has more than when it was added, which the service then brings in.
	 */
	async bring(folder: string, more = false): Promise<string[]> {
		return this.inTurn(async () => {
			if (this.app.analysis.isOpen) await this.app.project.back();
			let run = more ? null : this.runIn(folder);
			if (!run) {
				const waits = this.waiting.find((r) => sameFolder(r.folder, folder));
				if (waits) await this.finished(folder);
				const test = waits?.test ?? null;
				const res = await this.app.project.addRun(folder, test && this.all.some((t) => t.id === test) ? { test } : {});
				this.dropped(folder);
				this.told();
				run = this.runs.find((r) => r.record === res.record) ?? null;
			}
			const names = run?.objects ?? [];
			this.app.project.pick(names);
			return names;
		});
	}
	private get runs(): ProjectRun[] {
		return [...this.all.flatMap((t) => t.runs), ...(this.summary?.runs ?? [])];
	}

	// ---- what a person does with a test ---------------------------------------------------------

	private async make(module: TestModule, name?: string): Promise<string> {
		await this.app.project.here('project.new_test');
		const res = await this.app.analysis.request<{ test: string; project: ProjectSummary }>('project.new_test', { module, ...(name ? { name } : {}) });
		this.app.project.apply(res.project, false);
		this.place(module, res.test);
		this.told();
		return res.test;
	}

	/** Why no test is started now, or null. */
	get newBlocked(): string | null {
		if (!this.ready) return 'The analysis service is not connected.';
		if (this.app.tests.live) return 'A run is live. A new test can be started once it has ended.';
		return this.app.project.busy !== null ? 'The project is busy.' : null;
	}

	/** A new test of `module`, on its screen. */
	async start(module: TestModule): Promise<boolean> {
		if (this.newBlocked) return false;
		try {
			await this.inTurn(() => this.make(module));
		} catch (err) {
			this.app.project.error = `The test was not made: ${said(err)}`;
			return false;
		}
		this.toScreen(module);
		return true;
	}

	private toScreen(module: TestModule): boolean {
		if (!this.app.config.control) return false;
		if (module !== 'series') this.app.toSetup(module);
		return this.app.openTest(screenFor(module));
	}

	async rename(test: ProjectTest, name: string): Promise<boolean> {
		const to = name.trim();
		if (!to || to === test.name) return true;
		return this.app.project.changeTest('Renaming the test', 'project.rename_test', { test: test.id, name: to });
	}

	/** Remove a test, asked with what the service says goes and what stays. */
	async remove(test: ProjectTest): Promise<boolean> {
		let holds: { said: string };
		try {
			holds = await this.app.analysis.request<{ said: string }>('project.test_holds', { test: test.id });
		} catch (err) {
			this.app.project.error = `${test.name} was not removed: ${said(err)}`;
			return false;
		}
		if (!(await this.confirm(holds.said, 'Remove Test', `Remove ${test.name}?`))) return false;
		return this.app.project.changeTest('Removing the test', 'project.remove_test', { test: test.id });
	}

	/** Bring in the long time histories left in a run's folder. */
	async bringIn(run: ProjectRun): Promise<boolean> {
		const folder = run.left_in ?? run.run_folder;
		if (!folder) return false;
		try {
			await this.inTurn(() => this.app.project.addRun(folder, { histories: 'all' }));
			this.told();
			return true;
		} catch (err) {
			this.app.project.error = `The time histories were not brought in: ${said(err)}`;
			return false;
		}
	}

	// ---- opening from the tree ------------------------------------------------------------------

	/** Why nothing of the tree opens a test's screen now, or null. */
	whyNotOpen(module: string): string | null {
		if (!this.app.config.control) return 'This window has no control service, so it has no test screens.';
		if (!isTestModule(module)) return 'This version has no screen for that test.';
		if (this.app.tests.live) return 'A run is live, and nothing opens over its setup. It opens once the run has ended.';
		return this.app.tests.whyNot(screenFor(module));
	}

	/** A test on its screen, with its setup ready to be taken into the draft. Nothing is applied. */
	openTest(test: ProjectTest): string | null {
		const why = this.whyNotOpen(test.module);
		if (why) return why;
		const module = test.module as TestModule;
		// the test this screen works in already: what was typed there stays, and Open Setup brings the saved one back
		if (module === 'series' || !test.setup || this.at(module)?.id === test.id) {
			this.place(module, test.id);
			return this.toScreen(module) ? null : 'Its screen could not be opened.';
		}
		return this.openSetup(module, test.setup, test.id);
	}

	/** A saved setup on its test's screen, whose setup bar opens it as Open Setup there does. */
	openSetup(module: SetupModule, name: string, test: string | null = null): string | null {
		const why = this.whyNotOpen(module);
		if (why) return why;
		this.wanted = { module, name, test };
		if (this.toScreen(module)) return null;
		this.wanted = null;
		return 'Its screen could not be opened.';
	}

	/** A setup picked in the tree: its test's where a test has it, else on the screen of the test it says it is for. Why not, or null. */
	async openSetupNamed(name: string): Promise<string | null> {
		const test = this.all.find((t) => t.setup === name);
		if (test) return this.openTest(test);
		try {
			const { setups } = await this.app.analysis.request<{ setups: SavedSetupEntry[] }>('project.setups');
			const entry = setups.find((s) => s.name === name);
			return entry ? this.openSetup(entry.module, name) : `${name} cannot be opened as a setup.`;
		} catch (err) {
			return `${name} was not opened: ${said(err)}`;
		}
	}

	/** The run a record in the tree stands for. */
	runOf(record: string): ProjectRun | null {
		return this.runs.find((r) => r.record === record) ?? null;
	}

	/** `module`'s setup bar takes up what it was opened for. */
	take(module: SetupModule): { name: string; test: string | null } | null {
		const w = this.wanted;
		if (w?.module !== module) return null;
		this.wanted = null;
		return w;
	}

	/** A run's objects, in the workspace its data is read in. */
	showRun(run: ProjectRun): void {
		this.app.project.pick(run.objects);
		this.app.go(workspaceForRun(run.module));
		this.app.analyze.selectProject();
	}

	/** The Simulate frame works on the window's project: the window is given it as it is now. */
	private told(): void {
		if (this.app.config.embed && this.app.config.projectOf && typeof window !== 'undefined') window.parent?.postMessage({ hertzforge: 'project-changed', project: JSON.parse(JSON.stringify(this.summary)) }, location.origin);
	}
}
