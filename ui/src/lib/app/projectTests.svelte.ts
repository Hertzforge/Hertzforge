/**
 * The project's tests, as the shell works in them.
 *
 * - Each test screen works in one test of the project: the one its setup was opened from, the one it
 *   was started for, or the one its first Apply Setup made. That is the test on screen.
 * - Apply Setup saves the setup and the channel table there (`project.apply_setup`), once the control
 *   service has taken them. Nothing here is waited for: a save that failed is said, and the setup is
 *   applied all the same.
 * - A run belongs to the project that was open in the window that started it, for good: by which
 *   opening of a project that is (`ProjectSummary.opened`), and by the project's own id and its file
 *   together. A path alone says nothing, since another file may be there now, and neither does an id,
 *   since a copy made on the disk has the same. The id in another file is that project under another
 *   name or a copy of it, and which of them only a person knows: it is said, with a button that puts
 *   what waits into its own test there (`mayBe`).
 *   Saved under another name the project is another one, and what is done from then on is that one's.
 *   The service refuses by the same rule. A run is noted from its
 *   start, in a list every window of this browser reads, and added when it has ended
 *   (`project.add_run`): by the window that started it while that one has the project open, and else
 *   by another that has. No other project gets it unless a person says so there (`again`), and
 *   until then it is said where it waits (`held`). A run an agent started is of the window that handed
 *   it the station, and so of the project open there then. Where no window here did, or none had a
 *   project open, it waits in the list for a person, whoever is in control. The project is not saved by any of this, so what
 *   was added stays noted until it is (`added`): where the project goes away unsaved, it waits again.
 * - A setup that was applied, and a series that was loaded, belong to the project open then in the
 *   same way, and wait for it in a list of their own (`heldSetups`).
 */
import type { TestTypeId } from '$lib/acquire/testTypes.svelte';
import { workspaceForRun } from '$lib/acquire/runOpen.svelte';
import { MODULE_TITLES, SETUP_MODULES, type SavedSetupEntry, type SetupModule, type TestSetupObject } from '$lib/acquire/setupFiles/setupFile';
import { hostFor } from '$lib/acquire/setupFiles/setupHosts';
import { setupFilesOf } from '$lib/acquire/setupFiles/setupFilesOf';
import { screenOf } from '$lib/acquire/setupFiles/testFrom.svelte';
import { baseName, confirmFirst } from '$lib/project/files';
import { projectName } from '$lib/project/names';
import { runLabel } from '$lib/project/testTree';
import { RequestError } from '$lib/protocol/client.svelte';
import { PROTOCOL, type AddedRun, type DescribedFile, type ProjectRun, type ProjectSummary, type ProjectTest } from '$lib/protocol/types';
import { setRunInProject, type RunInProject, type RunTold as Told } from '$lib/acquire/runInProject.svelte';
import { SharedList } from './sharedList.svelte';
import type { AppState } from './state.svelte';

/** What a test of the project is run with: a setup's module, or a series. */
export type TestModule = SetupModule | 'series';

export const isTestModule = (module: string): module is TestModule => module === 'series' || (SETUP_MODULES as readonly string[]).includes(module);
export const moduleOf = (screen: TestTypeId): TestModule => (screen === 'shock' ? 'classical_shock' : screen);
export const screenFor = (module: TestModule): TestTypeId => (module === 'series' ? 'series' : screenOf(module));
export const moduleTitle = (module: string): string => (module === 'series' ? 'Test Series' : (MODULE_TITLES[module as SetupModule] ?? module));

const SETUPS = 'hertzforge.setups.waiting.v1';
const PLACES = 'hertzforge.tests.places.v1';
const WAITING = 'hertzforge.runs.waiting.v1';
const SAVED = 'hertzforge.tests.saved.v1';
const WENT = 'hertzforge.runs.went.v2';
/** As many runs as it is kept of where they went. */
const WENT_KEPT = 30;
/** How long what the files of other projects hold is taken as it was last told. */
const FILES_MS = 15_000;
/** As many questions about them at once: one of a drive that does not answer stays open. */
const FILES_ASKED = 4;
/** As many tests as are remembered by what was last saved in them. */
const REMEMBERED = 60;
/** How long a run's folder is given to be finished before the run is added as it is, and how often it is asked for. */
const FINISH_MS = 20_000;
const ASK_MS = 250;
/** How long a run that was added before its folder was finished is watched for that. */
const WATCHED_MS = 24 * 3600_000;
/** How often the runs that wait are looked over: whether the window that started one is gone, and whether a folder is finished by now. */
const LOOK_MS = 3_000;
const LOCK = 'hertzforge.page.';

/** The project a run was started in, or a setup applied in. A save under another name, and a rename, change what it is called. */
interface Home {
	/** Which opening of it (`ProjectSummary.opened`); blank where the service does not say. */
	opened: string;
	/** Which project it is (`ProjectSummary.id`); absent where the service does not say. */
	id?: string;
	/** Its file did not have the id yet: another opening of it had another. */
	idNew?: boolean;
	file: string | null;
	/** The one name of its file, however that is written (`ProjectSummary.key`). */
	key?: string | null;
	title: string;
	/** Another project was saved over its file here. */
	lost?: boolean;
}
type Homed = Pick<WaitingRun, 'home' | 'test'>;
/** Which opening of a project has something and was not saved since, and the page that added it. */
interface Added {
	opened: string;
	page: string;
}

/** A run from its start until its project has it. */
export interface WaitingRun {
	folder: string;
	screen: TestTypeId;
	module: TestModule;
	/** The test on screen as it ran; null leaves the place to the service. */
	test: string | null;
	/** Null where its project is not known: this window had none yet, or did not start the run. */
	home: Home | null;
	/** The page that started it, or handed the station to the agent that did; blank where that was none of this browser's. */
	page: string;
	/** The agent that started it, by the name it gave. */
	agent?: string;
	/** The control service it ran on: another one's screens say nothing of it. */
	at: string;
	/** `live` until it ends; `waiting` for the service, or for its own project; `refused` until it is tried again. */
	state: 'live' | 'waiting' | 'refused';
	why?: string;
	/** It is in its home, where it was added before its folder was finished: it is added again once it is, and waits for nothing else. */
	early?: boolean;
	/** When it was. */
	since?: number;
	added?: Added;
}

/** Where a run went that was added, for every window that shows it. */
interface Went {
	folder: string;
	agent?: string;
	/** Its record there, and the test it is in with its name in that; blank where it is in none. */
	record: string;
	test: string;
	/** The project it is in, as that is called now. */
	title: string;
	file: string | null;
	key?: string | null;
	/** What of it stayed in its folder. */
	left: string;
	page: string;
	opened: string;
	/** The project it is in was not saved since. */
	unsaved: boolean;
}

/** What a page tells of the project it has open, for the others to know it by: a copy of its file is not it. */
export const keyOfHome = (home: Home): string => `${(!home.idNew && home.id) || ''}|${keyOfFile(home) ?? home.opened}`;
type OfFile = { file: string | null; key?: string | null };
/** The one name of a file, whatever its spelling. */
const keyOfFile = ({ file, key }: OfFile): string | null => key ?? file;
const isSameFile = (a: OfFile, b: OfFile): boolean => a.file !== null && (a.file === b.file || (!!a.key && a.key === b.key));
const counted = (setups: number, runs: number): string => [[setups, 'setup'], [runs, 'run']].flatMap(([n, what]) => (n ? [`${n} ${what}${n === 1 ? '' : 's'}`] : [])).join(' and ');
/** The last `n` parts of a path. */
const endOf = (path: string, n: number): string => path.split(/[\\/]/).slice(-n).join('/');

/** The pages of this browser that are open, by the locks each holds, `page` and `page/opening/project`; null where the browser does not say. */
async function pagesOpen(): Promise<string[] | null> {
	try {
		const { held } = await navigator.locks.query();
		return (held ?? []).flatMap(({ name }) => (name?.startsWith(LOCK) ? [name.slice(LOCK.length)] : []));
	} catch {
		return null;
	}
}

/** Hold a lock that says which project `page` has open, in place of the one before. */
function teller(page: string): (key: string | null) => void {
	let letGo = () => {};
	return (key) => {
		letGo();
		if (key === null) return;
		const until = new Promise<void>((done) => (letGo = done));
		void globalThis.navigator?.locks?.request(`${LOCK}${page}/${key}`, { mode: 'shared' }, () => until).catch(() => {});
	};
}

/** What of a test's store is read to see a run come and go. */
interface RunSeen {
	isLive?: boolean;
	run?: { state: string; record?: { folder: string } | null } | null;
}

/** A setup that was applied, or a series that was loaded, until the project it was done in has it. */
export interface WaitingSetup {
	id: string;
	module: TestModule;
	/** The test on screen as it was applied; null where there was none. */
	test: string | null;
	/** Null where the page had no project yet. */
	home: Home | null;
	page: string;
	/** What `project.apply_setup` is sent; a series has its name only. */
	setup?: TestSetupObject;
	channels?: unknown[] | null;
	environments?: Record<string, unknown>;
	key?: string;
	series?: string;
	/** A person put it in the project it is in: it gets a test of its own there. */
	apart?: boolean;
	/** Its screen has another setup since. */
	past?: boolean;
	/** The `mark` of the test it was applied over, null where there was none; absent where it was noted before that was. */
	over?: string | null;
	/** The test had another setup by then: which opening of the project the service said so of, and the mark it has. */
	clash?: { opened: string; mark: string };
	added?: Added;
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
/** The service has another project open than the page meant. */
const isOther = (err: unknown): boolean => err instanceof RequestError && err.reason === 'other_project';
/** What the test of a setup has by now, where the service would not put that over it. */
const changedTo = (err: unknown): string | null => (err instanceof RequestError && err.reason === 'setup_changed' ? String(err.detail?.mark ?? '') : null);
const said = (err: unknown): string => (err instanceof Error ? err.message : String(err));

function storageNow(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

const NOT_FINISHED = 'Its folder is not finished yet. How it ended is put right here once it is.';
const NEVER_FINISHED = 'Its folder is not finished.';

export interface ProjectTestsOptions {
	storage?: Storage | null;
	page?: string;
	/** The setup files of a module's screen; a test gives its own. */
	filesOf?: typeof setupFilesOf;
	keyOf?: (app: AppState, module: SetupModule) => string;
	confirm?: typeof confirmFirst;
	pause?: (ms: number) => Promise<void>;
	pages?: () => Promise<string[] | null>;
	/** What the lists of what waits are written under; null writes them there and then. */
	locks?: LockManager | null;
	/** Tell the other pages which project this one has open. */
	tell?: (key: string | null) => void;
}

export class ProjectTests implements RunInProject {
	/** The test each screen works in, by its module. */
	private places = $state.raw<Partial<Record<TestModule, string>>>({});
	/** The draft as it was last saved in, or opened from, each test: its key made short, by the test's id. */
	private saved = $state.raw<Record<string, string>>({});
	/** Why the last save of each module's setup was refused. */
	private refused = $state.raw<Partial<Record<TestModule, Told>>>({});
	/** What the files that something waits for are now, by path, and when each was last asked for. */
	private files = $state.raw<Record<string, DescribedFile>>({});
	readonly asked = new Map<string, number>();
	/** The questions about them that have no answer yet, each by its paths. */
	private readonly asking = new Set<string[]>();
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
	private readonly pages: () => Promise<string[] | null>;
	private readonly tell: (key: string | null) => void;
	private toldKey: string | null = null;
	/** The pages open when it was last asked; undefined until it was. A browser that does not say leaves none: a run added twice is held once. */
	private there = $state.raw<string[] | undefined>(undefined);
	/** Whether this window had control as the run on each screen began: only then did it start it. */
	private started: Partial<Record<TestTypeId, { here: boolean; agent?: string }>> = {};
	/** The project as it was when the service last would not have something in it: it is not asked again until that changes. */
	private stuck = $state.raw<ProjectSummary | null>(null);
	private looking = false;
	/** The openings that no page told of at the last look, of those that something was added to. */
	private untold: string[] = [];
	/** The setups that were here at the last look already: one that is on its way is not listed in the moment that takes. */
	private lasting = $state.raw<string[]>([]);
	/** One change of the project at a time, in the order they were asked for. */
	private last: Promise<unknown> = Promise.resolve();
	private readonly runsOwed: SharedList<WaitingRun>;
	private readonly setupsOwed: SharedList<WaitingSetup>;
	private readonly went: SharedList<Went>;
	private applies = 0;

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
		this.pages = options.pages ?? pagesOpen;
		this.tell = options.tell ?? teller(this.page);
		this.places = this.read<Partial<Record<TestModule, string>>>(PLACES, {});
		this.saved = this.read<Record<string, string>>(SAVED, {});
		this.runsOwed = new SharedList<WaitingRun>(this.storage, WAITING, (r) => r.folder, (r) => typeof r.folder === 'string' && typeof r.at === 'string', options.locks);
		this.setupsOwed = new SharedList<WaitingSetup>(this.storage, SETUPS, (s) => s.id, (s) => typeof s.id === 'string' && (typeof s.series === 'string' || !!s.setup), options.locks);
		this.went = new SharedList<Went>(this.storage, WENT, (w) => w.folder, (w) => typeof w.folder === 'string' && typeof w.title === 'string', options.locks);
		setRunInProject(this);
	}

	/** Runs on their way to the project, oldest first. */
	get waiting(): WaitingRun[] {
		return this.runsOwed.all.filter((r) => !r.added || r.early);
	}
	set waiting(runs: WaitingRun[]) {
		this.runsOwed.all = runs;
	}
	/** Setups and series on their way to the project, oldest first. */
	get setups(): WaitingSetup[] {
		return this.setupsOwed.all.filter((s) => !s.added);
	}
	set setups(setups: WaitingSetup[]) {
		this.setupsOwed.all = setups;
	}

	/** From the window's start: what another window does with the list is seen here, and this page can be seen to be open. */
	watch(): void {
		if (!this.storage || typeof window === 'undefined') return;
		window.addEventListener('storage', (e) => {
			for (const list of [this.runsOwed, this.setupsOwed, this.went]) if (e.key === list.key) list.sync();
		});
		window.addEventListener('pagehide', () => {
			for (const list of [this.runsOwed, this.setupsOwed, this.went]) list.flush();
		});
		void globalThis.navigator?.locks?.request(LOCK + this.page, () => new Promise<void>(() => {})).catch(() => {});
		void this.look();
		setInterval(() => void this.look(), LOOK_MS);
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
	/** What the project open now has of the lists and was not saved with, for the question before another takes its place; '' where that is nothing. */
	get unsavedSaid(): string {
		const now = this.summary;
		if (!now?.modified) return '';
		const its = (all: { added?: Added }[]): number => all.filter((r) => r.added?.opened === (now.opened ?? '')).length;
		const [setups, runs] = [its(this.setupsOwed.all), its(this.runsOwed.all)];
		if (!setups && !runs) return '';
		const one = setups + runs === 1;
		return `${counted(setups, runs)} added and not saved ${now.file ? (one ? 'waits for it again, and goes back in when it is opened' : 'wait for it again, and go back in when it is opened') : one ? 'goes back to the list of what waits for a project' : 'go back to the list of what waits for a project'}.`;
	}
	/** The project open now has it: noted until that is saved, and done with where it was. */
	private get addedNow(): Added | undefined {
		return this.summary?.modified ? { opened: this.summary.opened ?? '', page: this.page } : undefined;
	}
	/** What waits again: the project that had it went away unsaved. */
	private waitsAgain<T extends { added?: Added }>(r: T): T {
		const { added: _, early: __, since: ___, ...rest } = r as T & Partial<WaitingRun>;
		return rest as unknown as T;
	}
	/**
	 * Go over what was added: done with once the project that has it is saved, and waiting again where
	 * that went away unsaved. This page knows of its own project, and of the others by `gone`, the
	 * openings that no page has any more.
	 */
	private sinceAdded(gone: string[] = []): void {
		const now = this.summary;
		if (!now || this.app.project.bringing !== null) return;
		const opened = now.opened ?? '';
		const isSaved = ({ added }: { added?: Added }): boolean => !!added && added.opened === opened && !now.modified && (added.page === this.page || this.isGone(added));
		const isLost = ({ added }: { added?: Added }): boolean => !!added && added.opened !== opened && (gone.includes(added.opened) || (added.page === this.page && !this.isOpenIn(added.opened)));
		const lost = this.runsOwed.sync().filter(isLost).map((r) => r.folder);
		this.runsOwed.change((all) => all.flatMap((r) => (isSaved(r) ? (r.early ? [{ ...r, added: undefined }] : []) : isLost(r) ? [this.waitsAgain(r)] : [r])));
		this.setupsOwed.change((all) => all.flatMap((s) => (isSaved(s) ? [] : isLost(s) ? [this.waitsAgain(s)] : [s])));
		// it is not where the card said
		if (lost.length) this.went.change((all) => all.filter((w) => !lost.some((folder) => sameFolder(folder, w.folder))));
	}
	/** Another page has this opening of a project: the Simulate frame works on the window's. */
	private isOpenIn(opened: string): boolean {
		return !!this.there?.some((each) => each.split('/')[1] === opened && !each.startsWith(`${this.page}/`));
	}
	private set(folder: string, to: Partial<WaitingRun>): void {
		this.runsOwed.change((all) => all.map((r) => (r.folder === folder ? { ...r, ...to } : r)));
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
		const project = this.summary && this.named(this.summary);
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
		const next = { ...this.refused };
		if (told) next[module] = told;
		else delete next[module];
		this.refused = next;
	}

	/** What became of the last setup applied on each screen, or series loaded, where that is worth a line. */
	get setupTold(): Partial<Record<TestModule, Told>> {
		const out = { ...this.refused };
		for (const s of this.setups) {
			if (s.page !== this.page || s.past || out[s.module]) continue;
			const why = this.whySetupWaits(s);
			if (why) out[s.module] = { tone: 'warn', text: `${s.series === undefined ? 'The setup is applied' : 'The series is loaded'}. ${why}` };
		}
		return out;
	}
	/** Why a setup is not in its project, or a series has no test there, or null where that is on its way. */
	whySetupWaits(s: WaitingSetup): string | null {
		const homeless = this.homeless(s, 'applied');
		if (homeless) return homeless;
		const home = s.home ? this.homeSaid(s) : 'the project';
		if (!this.app.analysis.isOpen) {
			const down = 'the analysis service is not answering';
			return s.series === undefined ? `It is not in the project yet: ${down}. It is saved in ${home} once the service is back.` : `The project has no test for it yet: ${down}. It gets one in ${home} once the service is back.`;
		}
		if (this.mayBe(s)) return `It was ${s.series === undefined ? 'applied' : 'loaded'} in ${this.homeSaid(s)}. ${this.mayBeSaid(s)}`;
		if (this.isAway(s)) return `It was ${s.series === undefined ? 'applied' : 'loaded'} in ${this.elsewhere(s.home!)}.`;
		if (this.stuck && this.stuck === this.summary) return s.series === undefined ? `It is not saved in ${home} yet: the analysis service has another project open.` : `It has no test in ${home} yet.`;
		const test = this.clashOf(s);
		if (test) return `${s.clash ? 'The' : 'It is not known whether the'} setup of ${test.name} in ${home} has changed since this one was applied, so this one was not saved over it.`;
		return s.home && !this.isToAdd(s) ? `${this.holder(s, 'it was applied in')} has ${home} open too, and saves it.` : null;
	}
	/** Its test, where that has another setup than the one it was applied over, or where that is not known: it goes there by a person only. */
	clashOf(s: Homed & Partial<WaitingSetup>): ProjectTest | null {
		if (!s.setup || !this.inHome(s) || (s.over !== undefined && s.clash?.opened !== this.summary?.opened)) return null;
		return this.all.find((t) => t.id === s.test && t.module === s.module) ?? null;
	}
	/** The setups and series that wait, for a person to see: all but one that is just being saved. */
	get heldSetups(): WaitingSetup[] {
		return this.setups.filter((s) => this.whySetupWaits(s) !== null || this.lasting.includes(s.id));
	}
	/** What is said of a setup in the list of them. */
	setupSaid(s: WaitingSetup): string {
		return this.whySetupWaits(s) ?? 'It is being saved now.';
	}
	/** That what waits cannot be kept in this browser, or was lost from it, in a line. */
	get trouble(): { text: string; heard?: () => void } | null {
		const lists = [this.runsOwed, this.setupsOwed];
		if (lists.some((l) => l.trouble === 'full')) return { text: 'This browser has no room to keep the list of runs and setups that wait for a project. What is listed here is known to this window only, until there is room. Every run is safe in its folder.' };
		if (lists.some((l) => l.trouble === 'damaged')) return { text: 'The list of runs and setups that wait for a project was damaged and was made again. Some may be missing from it. Every run is safe in its folder.', heard: () => lists.forEach((l) => l.heard()) };
		return null;
	}
	/** How many of what waits stand still, for the pane's mark. */
	get stopped(): number {
		return (this.trouble ? 1 : 0) + this.held.filter((r) => r.state === 'live' || this.whyWaits(r) !== null).length + this.setups.filter((s) => this.whySetupWaits(s) !== null).length;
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
			this.owe({ module, setup, channels: plainly(host.rows()), environments: plainly(this.app.acquire.tableEnvironments ?? {}), key });
		} catch (err) {
			this.tellSetup(module, { tone: 'warn', text: `The setup is applied. It was not saved in the project: ${said(err)}` });
			return;
		}
		void this.settle();
	}

	/** Noted with the project open now, in the place of what the same screen applied to the same test there before. */
	private owe(what: Pick<WaitingSetup, 'module' | 'setup' | 'channels' | 'environments' | 'key' | 'series'>): void {
		const now = this.home;
		const { module } = what;
		const at = what.series === undefined ? this.at(module) : null;
		const test = at?.id ?? null;
		const same = (s: WaitingSetup) => s.module === module && s.test === test && s.series === what.series && (test !== null || s.page === this.page) && (s.home && now ? this.isOpenAs(s, now) : s.home === now);
		this.tellSetup(module, null);
		this.stuck = null;
		this.setupsOwed.change((all) => [
			...all.filter((s) => s.added || !same(s)).map((s) => (s.module === module && s.page === this.page && !s.past ? { ...s, past: true } : s)),
			{ ...what, id: `${this.page}:${Date.now()}:${++this.applies}`, test, home: now, page: this.page, over: at ? at.mark : null }
		]);
	}
	/** Taken off the list: a later setup of the same screen is another entry. */
	private done(owed: WaitingSetup): void {
		this.setupsOwed.change((all) => all.filter((s) => s.id !== owed.id));
	}
	/** In `test` of the project open now, in the place of what was added to it before. What else was for a test that went away with a project unsaved is for this one. */
	private isIn(owed: WaitingSetup, test: string, isNew: boolean): void {
		const added = this.addedNow;
		// the file has what the first of them since its last save was applied over
		const first = added && this.setupsOwed.all.find((s) => s.id !== owed.id && s.added?.opened === added.opened && s.test === test);
		const over = first ? first.over : isNew ? null : owed.over;
		const was = owed.test !== test && !this.all.some((t) => t.id === owed.test) ? owed.test : null;
		const follows = <T extends Homed & { added?: Added }>(r: T): T => (was !== null && r.test === was && !r.added && this.inHome(r) ? { ...r, test } : r);
		this.setupsOwed.change((all) => all.flatMap((s) => (s.id === owed.id ? (added ? [{ ...s, test, added, over, clash: undefined }] : []) : added && s.added?.opened === added.opened && s.test === test ? [] : [follows(s)])));
		this.runsOwed.change((all) => all.map(follows));
	}

	private async saveSetup(owed: WaitingSetup): Promise<void> {
		const { module, setup, channels, environments, key } = owed;
		// the test it was applied in, while the project has it, and else one of its own
		const test = this.all.find((t) => t.id === owed.test && t.module === module)?.id;
		try {
			const res = await this.app.analysis.request<{ test: string; setup: string; table: string | null; project: ProjectSummary }>('project.apply_setup', { ...(test ? { test, over: owed.over } : {}), setup, ...(channels?.length ? { channels, environments } : {}), ...this.openedNow, ...this.homeOf(owed) });
			this.app.project.apply(res.project, false);
			this.isIn(owed, res.test, !test);
			// one applied on the same screen while this was sent is in the test this made, and over this one
			const over = this.all.find((t) => t.id === res.test)?.mark;
			this.setupsOwed.change((all) => all.map((s) => (s.page === owed.page && s.module === module && s.test === (test ?? null) && s.over === (test ? owed.over : null) && !s.apart && !s.added && this.inHome(s) ? { ...s, test: res.test, over } : s)));
			// a screen that is in another test by now, and another window's, stay as they are
			if (owed.page === this.page) {
				if (!this.at(module)) this.place(module, res.test);
				this.keep(res.test, key ?? '');
			}
			this.told();
		} catch (err) {
			if (isAway(err)) return;
			if (isOther(err)) {
				this.stuck = this.summary;
				return;
			}
			const mark = changedTo(err);
			if (mark !== null) {
				const clash = { opened: this.summary?.opened ?? '', mark };
				this.setupsOwed.change((all) => all.map((s) => (s.id === owed.id ? { ...s, clash } : s)));
				return;
			}
			this.done(owed);
			this.tellSetup(module, { tone: 'warn', text: `The setup is applied. It was not saved in the project: ${said(err)}` });
		}
	}

	/** A series was loaded: the test of its own that its runs go to, made where the project has none of its name, as soon as it can be. */
	async seriesLoaded(name: string | null): Promise<void> {
		if (name) this.owe({ module: 'series', series: name });
		await this.settle();
	}
	private async makeSeries(owed: WaitingSetup): Promise<void> {
		const name = owed.series!;
		const here = this.all.find((t) => t.module === 'series' && t.name === name);
		try {
			const id = here?.id ?? (await this.make('series', name, { ...this.openedNow, ...this.homeOf(owed) }));
			if (owed.page === this.page) this.place('series', id);
			this.isIn(owed, id, !here);
			this.tellSetup('series', null);
		} catch (err) {
			if (isAway(err)) return;
			this.stuck = this.summary;
			if (!isOther(err)) this.tellSetup('series', { tone: 'warn', text: `The series is loaded. The project has no test for it yet: ${said(err)}` });
		}
	}

	/**
	 * By a person's word the project that is open now is the setup's own. It goes into its own test where this
	 * may be its project, or where that test has another setup by now, over the one it has; and else gets a
	 * new test: nothing there is written over unsaid.
	 */
	async saveHere(id: string): Promise<void> {
		const now = this.home;
		if (!now || !this.ready) return;
		this.stuck = null;
		this.setupsOwed.change((all) => all.map((s) => {
			if (s.id !== id) return s;
			const into = this.ownTest(s) ?? this.clashOf(s);
			const mark = s.clash?.opened === now.opened ? s.clash.mark : into?.mark;
			return { ...s, home: now, page: this.page, clash: undefined, ...(into ? { over: mark } : { test: null, apart: true, over: null }) };
		}));
		await this.settle();
	}
	/** The setup is not wanted in any project. */
	letSetupGo(id: string): void {
		this.setupsOwed.change((all) => all.filter((s) => s.id !== id));
	}

	// ---- runs that end ------------------------------------------------------------------------

	private get station(): string {
		return this.app.config.controlUrl;
	}

	/**
	 * Look over every test's run: one that this window started is noted with the project open now, and
	 * one that has ended is ready to be added. Called whenever a run, the control or the project changes.
	 */
	see(): void {
		const { isController, handedToAgent, agent } = this.app.acquire;
		const holder = agent.holder?.kind === 'agent' ? agent.holder.name : undefined;
		const now = this.home;
		const ended: string[] = [];
		const key = now && `${now.opened}/${keyOfHome(now)}`;
		if (this.storage && key !== this.toldKey) this.tell((this.toldKey = key));
		this.sinceAdded();
		if (now) this.setupsOwed.change((all) => all.map((s) => this.homed(s, now)));
		if (now) this.went.change((all) => all.flatMap((w) => this.followedWent(w, now)));
		this.runsOwed.change((all) => {
			let next = now ? all.map((r) => this.followed(r, now)) : all;
			for (const [screen, store] of Object.entries(this.app.runs) as [TestTypeId, RunSeen][]) {
				const run = store.run;
				// a store that has not heard from the control service says nothing of its run
				if (!run) continue;
				if (store.isLive) this.started[screen] ??= { here: isController || handedToAgent, ...(!isController && holder !== undefined ? { agent: holder } : {}) };
				else delete this.started[screen];
				const live = store.isLive ? (run.record?.folder ?? null) : null;
				next = next.map((r) => {
					// another window may not have heard yet that a run began: the one that started it says when it ended
					if (r.state !== 'live' || r.screen !== screen || r.at !== this.station || !this.isStarter(r) || (store.isLive && (!live || sameFolder(live, r.folder)))) return r;
					ended.push(r.folder);
					return { ...r, state: 'waiting' as const };
				});
				const by = this.started[screen];
				const byAgent = by?.agent !== undefined;
				// with no project open here, an agent's run is not taken for the next one's that is opened
				const mine = !!by?.here && !(byAgent && !now);
				const noted = live ? next.find((r) => sameFolder(r.folder, live)) : undefined;
				// one that is no window's here is noted once this one has it to end, or at once where an agent started it, and asked about then
				if (!live || (!mine && !isController && !byAgent)) continue;
				// another window may have noted an agent's run first: it is the one's that handed the station over
				if (noted && !(mine && byAgent && noted.page === '' && !noted.home)) continue;
				const module = screen === 'mimo_random' && this.app.series.underWay ? 'series' : moduleOf(screen);
				const own: WaitingRun = { folder: live, screen, module, test: mine ? (this.at(module)?.id ?? null) : null, home: mine ? now : null, page: mine ? this.page : '', ...(byAgent ? { agent: by.agent } : {}), at: this.station, state: 'live' };
				next = [...next.filter((r) => r !== noted), own];
			}
			return next;
		});
		// the project is named once its first run is in it: the run is what it would be named for
		if (this.waiting.some((r) => ended.includes(r.folder) && r.page === this.page && this.inHome(r))) void this.settle().then(() => this.app.project.runEnded());
		else if (ended.length) void this.settle();
	}

	/** None while the landing page is shown: the blank project behind it is nobody's, and the first one chosen there is this window's. */
	private get home(): Home | null {
		const p = this.app.landing.page ? null : this.summary;
		return p && { opened: p.opened ?? '', ...(p.id ? { id: p.id } : {}), ...(p.id_new ? { idNew: true } : {}), file: p.file, ...(p.key ? { key: p.key } : {}), title: p.title };
	}
	/** What waits, with its project as it is called now. */
	private homed<T extends Homed & { page: string }>(r: T, now: Home): T {
		const mine = r.page === this.page;
		let home = r.home;
		// the first project this window has is the one it was done in
		if (!home && mine) home = now;
		else if (home && this.isOpenAs(r, now) && (home.opened === now.opened || mine || this.isGone(r))) home = { ...now, ...(now.file ? {} : { file: home.file, key: home.key }) };
		const same = r.home === home || (r.home && home && r.home.opened === home.opened && r.home.id === home.id && r.home.idNew === home.idNew && r.home.file === home.file && r.home.key === home.key && r.home.title === home.title);
		return same ? r : { ...r, home };
	}
	/** The run with its project, and with the test it is in. */
	private followed(run: WaitingRun, now: Home): WaitingRun {
		const r = this.homed(run, now);
		const test = r.test ?? (r.page === this.page && r.state === 'live' && this.inHome(r) ? (this.at(r.module)?.id ?? null) : null);
		return test === r.test ? r : { ...r, test };
	}
	/**
	 * The project open now is the one this was done in: that opening of it, or its file with its id. The
	 * id in another file is not enough, since a copy has it too (`mayBe`).
	 * A file from before ids is it by its path only where it holds the test this was done in.
	 */
	private isOpenAs({ home, test }: Homed, now: Home): boolean {
		if (!home) return false;
		if (home.opened !== '' && home.opened === now.opened) return true;
		if (home.id !== undefined && home.id === now.id) return isSameFile(home, now);
		return this.isUntold(home, now) && test !== null && this.all.some((t) => t.id === test);
	}
	/** The file at the same path is open, and one of the two openings had no id in it to tell the projects apart by. */
	private isUntold(home: Home, now: Home): boolean {
		return isSameFile(home, now) && (!home.id || !now.id || !!home.idNew || !!now.idNew);
	}
	private inHome(run: Homed): boolean {
		const now = this.home;
		return !!now && this.isOpenAs(run, now);
	}
	/** The file it was done in is the one open now, whichever project that holds by now. */
	isOpenFile(home: Home): boolean {
		return !!this.summary && isSameFile(home, this.summary);
	}
	/** The project open now has the id of the one it was done in and another file: it is that one under another name, or a copy of it. */
	mayBe({ home, test }: Homed): boolean {
		const now = this.home;
		return !!home?.id && !!now && home.id === now.id && !this.isOpenAs({ home, test }, now);
	}
	/** Its own test in a project that may be the one it was done in. */
	ownTest(run: Homed): ProjectTest | null {
		return (this.mayBe(run) && this.all.find((t) => t.id === run.test)) || null;
	}
	private mayBeSaid(run: Homed): string {
		return `This file may be ${this.homeSaid(run)} under another name, or a copy of it.`;
	}
	/** Where it was done, and why that is not the project open now. */
	private elsewhere(home: Home): string {
		const name = this.homeSaid({ home });
		if (home.lost && !this.isOpenFile(home)) return `${name}, whose file was saved over with another project`;
		if (!this.isOpenFile(home)) return `${name}, which is not the project open now, and waits for it`;
		return this.isUntold(home, this.home!) ? `${name}, whose file is from before projects could be told apart, so it is not known whether this is the one` : `${name}, and the file of that name holds another project now`;
	}
	/** The page that started it is open no more. */
	private isGone(run: Pick<WaitingRun, 'page'>): boolean {
		return !!this.there && !this.there.includes(run.page);
	}
	/** Its window is gone, and it ran on a control service that no screen here hears: only its folder can say that it ended. */
	isUnseen(run: WaitingRun): boolean {
		return run.state === 'live' && run.at !== this.station && run.page !== this.page && this.isGone(run);
	}
	/** This page started it, whoever ended it, or stands for the one that did and is gone. */
	private isStarter(run: Pick<WaitingRun, 'page'>): boolean {
		return run.page === this.page || this.isGone(run);
	}
	/** The page that adds it: the one that started it while that has its home open, and else the first that has. */
	private adder({ page, home }: Pick<WaitingRun, 'page' | 'home'>): string | null {
		const key = home ? keyOfHome(home) : '';
		const having = (this.there ?? []).flatMap((each) => {
			const [its, , ...rest] = each.split('/');
			return rest.length && rest.join('/') === key ? [its] : [];
		}).sort();
		return having.includes(page) ? page : (having[0] ?? null);
	}
	/** This page has its home open, and no other is to add it. Until the others were asked for, only what this page started is its own. */
	private isToAdd(run: Pick<WaitingRun, 'page' | 'home'>): boolean {
		return run.page === this.page || (!!this.there && [this.page, null].includes(this.adder(run)));
	}
	/** The other window that is to add it, in words. */
	private holder(run: Pick<WaitingRun, 'page' | 'home'>, done: string): string {
		return this.adder(run) === run.page ? `The window ${done}` : 'Another window';
	}
	/** Ask which pages are open, and with which project, where any of what waits is another's. */
	private async askPages(): Promise<void> {
		if (![...this.runsOwed.all, ...this.setupsOwed.all].some((r) => (r.added ?? r).page !== this.page)) return;
		const there = (await this.pages()) ?? [];
		if (there.join() !== this.there?.join()) this.there = there;
	}
	/**
	 * Ask what the files of the other projects that something waits for are now, every little while. It is
	 * for what is said of them alone, so nothing waits for it: a drive may never answer. One folder's are
	 * asked about together, and not again until that has an answer.
	 */
	private askFiles(): void {
		if (!this.app.analysis.isOpen) return;
		const by = new Map<string, Set<string>>();
		for (const { home } of [...this.waiting, ...this.setups]) {
			const file = home?.file;
			if (!file || this.isOpenFile(home) || home.opened === this.home?.opened || Date.now() - (this.asked.get(file) ?? 0) <= FILES_MS || [...this.asking].some((paths) => paths.includes(file))) continue;
			const folder = file.slice(0, -baseName(file).length);
			by.set(folder, (by.get(folder) ?? new Set()).add(file));
		}
		for (const each of by.values()) {
			if (this.asking.size >= FILES_ASKED) return;
			const paths = [...each].slice(0, 100);
			this.asking.add(paths);
			for (const path of paths) this.asked.set(path, Date.now());
			this.app.analysis
				.request<{ files: DescribedFile[] }>('project.describe', { paths })
				.then(({ files }) => {
					const next = { ...this.files, ...Object.fromEntries((files ?? []).map((f) => [f.path, f])) };
					if (JSON.stringify(next) !== JSON.stringify(this.files)) this.files = next;
				})
				// what was last told of them stands
				.catch(() => {})
				.finally(() => this.asking.delete(paths));
		}
	}
	/** Whether the file holds the project it waits for, as far as is known; null where it is not. */
	private isKept(home: Home): boolean | null {
		const held = this.files[home.file ?? ''];
		if (!held?.exists || !home.id) return null;
		if (home.idNew) return held.id === null || null;
		return held.id === null ? null : held.id === home.id;
	}
	/** The project was saved to another file: one that was in that until then, and that something waits for, is there no more. */
	savedOver(): void {
		const lost = <T extends { home: Home | null }>(all: T[]): T[] => all.map((r) => (r.home && this.isOpenFile(r.home) && r.home.opened !== this.summary?.opened && r.home.id !== this.summary?.id && this.isKept(r.home) ? { ...r, home: { ...r.home, lost: true } } : r));
		this.runsOwed.change(lost);
		this.setupsOwed.change(lost);
		// what was told of the file is of the one before
		this.files = Object.fromEntries(Object.entries(this.files).filter(([path]) => ![...this.waiting, ...this.setups].some(({ home }) => home?.file === path && this.isOpenFile(home))));
		this.asked.clear();
	}
	/** What waits for the project in a file, for a person who is about to save over it, or null. */
	waitsAt(at: { path: string; key?: string }): string | null {
		const its = <T extends Homed>(all: T[]): number => all.filter((r) => r.home && isSameFile(r.home, { file: at.path, key: at.key }) && this.isAway(r) && !r.home.lost && this.isKept(r.home) !== false).length;
		const [setups, runs] = [its(this.setups), its(this.waiting)];
		if (!setups && !runs) return null;
		const one = setups + runs === 1;
		return `${counted(setups, runs)} ${one ? 'waits' : 'wait'} for the project in that file. Saved over, it cannot be opened for ${one ? 'it' : 'them'} any more. ${one ? 'It stays' : 'They stay'} on the list, and can be added to another project.`;
	}
	/** A project was restored from the copy kept of the opening `was`: what ran in that one ran in it. */
	restored(was: string | undefined): void {
		const now = this.home;
		if (!was || !now) return;
		const its = <T extends { home: Home | null; added?: Added }>(all: T[]): T[] => all.map((r) => (r.home?.opened === was ? this.waitsAgain({ ...r, home: { ...now, ...(now.file ? {} : { file: r.home.file, key: r.home.key }) } }) : r));
		this.runsOwed.change(its);
		this.setupsOwed.change(its);
	}

	/** What a person is told of here: every run that has ended and is not in its project, and one that is live in another's. */
	get held(): WaitingRun[] {
		return this.waiting.filter((r) => !r.early && (r.state !== 'live' || this.isUnseen(r) || (!!r.home && !this.inHome(r))));
	}
	/** The run waits for a project that is not the one open now. */
	isAway(run: Homed): boolean {
		return !!run.home && !this.inHome(run);
	}
	/** Why its project is not to be opened by the file it had, or null where it is, or where that is not known. */
	whyAway({ home, test }: Homed): string | null {
		if (!home?.file) return null;
		if (this.mayBe({ home, test })) return this.mayBeSaid({ home, test });
		const name = this.homeSaid({ home });
		const isOpen = this.isOpenFile(home);
		if (isOpen && this.isUntold(home, this.home!)) return `${name} is from before projects could be told apart. Add to This Project if this is the one.`;
		const held = this.files[home.file];
		const kept = this.isKept(home);
		if (kept && !isOpen) return null;
		const else_ = 'what waits can be added to the project that is open, or left out.';
		if (home.lost) return `The file of ${name} was saved over with another project, so it cannot be opened. W${else_.slice(1)}`;
		if (isOpen || kept === false) return `${baseName(home.file)} holds another project now. If ${projectName(home.title, home.file)} has another name, open it under that and add what waits there. It can be added to any other project too, or left out.`;
		if (held?.gone) return `${baseName(home.file)} was renamed, moved or deleted. Open it under the name it has now. If it has none, ${else_}`;
		return held && !held.exists ? `Its folder cannot be read now, as on a drive that is not connected. Open ${name} once it can be.` : null;
	}
	/** Its project can be opened by the file it had, as far as is known. */
	mayOpen({ home, test }: Homed): boolean {
		return !!home?.file && (this.mayBe({ home, test }) ? this.isKept(home) === true : this.whyAway({ home, test }) === null);
	}
	/** What a run's project is called, in a line. */
	homeSaid(run: Pick<WaitingRun, 'home'>): string {
		const name = run.home ? this.named(run.home) : '';
		return !name || name === 'Project' ? 'a project with no name' : name;
	}
	/** A project's name, with its file where that is called otherwise, or where another here has the same name. */
	private named({ title, file, key }: { title: string; file: string | null; key?: string | null }): string {
		const name = projectName(title, file);
		if (!file) return name;
		const others = [this.summary, ...this.waiting.map((r) => r.home), ...this.setups.map((s) => s.home)].flatMap((h) => (h?.file && !isSameFile(h, { file, key }) && projectName(h.title, h.file) === name ? [h.file] : []));
		if (!others.length && baseName(file).replace(/\.[^.]+$/, '') === name) return name;
		// files of one name are told apart by their folders
		let parts = 1;
		while (parts < file.length && others.some((each) => endOf(each, parts) === endOf(file, parts))) parts++;
		return `${name} (${endOf(file, parts)})`;
	}
	/** What is said of a run in the list of them. */
	runSaid(run: WaitingRun): string {
		if (this.adding === run.folder && this.inHome(run)) return 'It is being added now.';
		return this.whyWaits(run) ?? (this.app.project.busy !== null && this.adding === null ? 'The project is busy. The run is added next.' : 'It is being added now.');
	}
	/** Why no project is known for it, or null where one is, or where it is this window's own and goes to the project it has next. */
	private homeless({ home, page, agent }: Pick<WaitingRun, 'home' | 'page' | 'agent'>, done: string): string | null {
		if (home) return null;
		if (agent !== undefined && page === '') return `An agent (${agent}) started it, and no window here had handed it the station with a project open, so its project is not known.`;
		if (page === this.page) return this.app.landing.page ? `No project was open when it was ${done}. It goes to the project that is opened or made here.` : null;
		return page === '' ? 'It was not started from a window here, so its project is not known.' : `No project was open in its window when it was ${done}, so its project is not known.`;
	}
	/** Why a run that ended is not in the project, or null where it is on its way, or in its home. */
	whyWaits(run: WaitingRun): string | null {
		if (run.early || run.added) return null;
		const homeless = this.homeless(run, 'made');
		if (homeless) return `${homeless} The run is safe in its folder.`;
		if (!this.app.analysis.isOpen) return 'The analysis service is not answering. The run is safe in its folder, and is added once the service is back.';
		if (this.mayBe(run)) return `It was made in ${this.homeSaid(run)}. ${this.mayBeSaid(run)} The run is safe in its folder.`;
		if (run.home && this.summary && !this.inHome(run)) return `It was made in ${this.elsewhere(run.home)}. The run is safe in its folder.`;
		if (run.state === 'live') return 'Its folder does not say that it has ended. It is added here once it does.';
		if (run.state === 'refused') return run.why ?? 'The analysis service refused it.';
		if (this.stuck && this.stuck === this.summary) return 'The analysis service has another project open. The run is safe in its folder, and is added once the service has this one again.';
		return !run.home || this.isToAdd(run) ? null : `${this.holder(run, 'that started it')} has ${this.homeSaid(run)} open too, and adds it.`;
	}
	/** Whether a person can have it added here: not where it is in its home, on its way there, or another window's to add. */
	mayAdd(run: WaitingRun): boolean {
		return !run.early && this.adding !== run.folder && (!this.inHome(run) || run.state === 'refused' || (this.isToAdd(run) && this.whyWaits(run) !== null));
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

	/** Whether a run that ended can go into the project now. */
	private goes(run: WaitingRun): boolean {
		return run.state === 'waiting' && !run.early && !run.added && this.inHome(run) && this.isToAdd(run);
	}
	private setupGoes(s: WaitingSetup): boolean {
		return !s.added && this.inHome(s) && this.isToAdd(s) && !this.clashOf(s) && this.stuck !== this.summary;
	}
	/** Nothing else is being done with the project, and it is not the one the service would not have it in. */
	private get free(): boolean {
		return this.ready && this.app.project.busy === null && this.stuck !== this.summary;
	}

	/** What waits is sent, in order: setups before runs, so that a run finds its test. */
	settle(): Promise<void> {
		return this.inTurn(async () => {
			await this.askPages();
			for (const { id } of this.setupsOwed.sync()) {
				const owed = this.setupsOwed.sync().find((s) => s.id === id);
				if (!owed || !this.ready || !this.setupGoes(owed)) continue;
				if (owed.series === undefined) await this.saveSetup(owed);
				else if (this.free) await this.makeSeries(owed);
			}
			// what another window has done with meanwhile is not there any more
			for (const { folder } of this.runsOwed.sync()) {
				const run = this.waiting.find((r) => r.folder === folder);
				if (run && this.free && this.goes(run)) await this.add(run);
			}
		});
	}

	/** Whether anything waits that can go now: what the shell calls `settle` by when the service is back. */
	get due(): boolean {
		return this.adding === null && this.free && (this.setups.some((s) => this.setupGoes(s)) || this.waiting.some((r) => this.goes(r)));
	}

	/** Look the list over: a run whose window is gone, or has another project open, may be this one's to add, and one that was added before its folder was finished is added again once it is. */
	async look(): Promise<void> {
		for (const list of [this.runsOwed, this.setupsOwed, this.went]) list.retry();
		const lasting = this.setupsOwed.all.map((s) => s.id);
		if (lasting.join() !== this.lasting.join()) this.lasting = lasting;
		if (this.looking || (!this.runsOwed.sync().length && !lasting.length)) return;
		this.looking = true;
		const added = [...this.runsOwed.all, ...this.setupsOwed.all].flatMap((r) => (r.added ? [r.added] : []));
		try {
			await this.askPages();
			this.sinceAdded(this.notTold(added));
			this.see();
			// one whose folder is never finished is not watched for good, and one that is not in its home any more has nothing to be put right
			for (const run of this.waiting) if (run.early && (Date.now() - (run.since ?? 0) > WATCHED_MS || (this.free && this.inHome(run) && !this.runIn(run.folder)))) this.dropped(run.folder);
			for (const run of this.waiting) if (this.isUnseen(run) && this.app.analysis.isOpen && (await this.isFinished(run.folder))) this.set(run.folder, { state: 'waiting' });
			await this.settle();
			await this.inTurn(async () => {
				for (const run of this.waiting) {
					if (run.state !== 'waiting' || !run.early || !this.free || !this.inHome(run) || !this.isToAdd(run)) continue;
					if (await this.isFinished(run.folder)) await this.add(run);
				}
			});
		} catch (err) {
			if (!isAway(err)) throw err;
		} finally {
			this.askFiles();
			this.looking = false;
		}
	}

	/** The openings no page has any more, of those that something was `added` to: at two looks in a row, since a page that is loaded again is away for a moment. */
	private notTold(added: Added[]): string[] {
		// a browser that does not say which pages are open leaves none
		const now = !this.there?.length ? [] : added.filter((a) => a.page !== this.page && !this.isOpenIn(a.opened)).map((a) => a.opened);
		const gone = now.filter((opened) => this.untold.includes(opened));
		this.untold = now;
		return gone;
	}

	/**
	 * Whether the folder of a run that ended says so. The control service tells of the end first and
	 * then finishes the files, and a run read in between is one that did not end. The dry run of a
	 * deletion is how the services tell it: it deletes nothing. A folder that cannot be asked about is
	 * taken as it is, and says so itself.
	 */
	private async isFinished(folder: string): Promise<boolean> {
		try {
			return (await this.app.analysis.request<{ complete?: boolean }>('runs.delete', { folder, dry_run: true, not_live: true })).complete !== false;
		} catch (err) {
			if (isAway(err)) throw err;
			return true;
		}
	}
	/** Return once it is finished, or false after a while. */
	private async finished(folder: string): Promise<boolean> {
		for (let waited = 0; waited < FINISH_MS; waited += ASK_MS) {
			if (await this.isFinished(folder)) return true;
			await this.pause(ASK_MS);
		}
		return false;
	}

	private async add({ folder }: WaitingRun): Promise<void> {
		this.adding = folder;
		try {
			const whole = await this.finished(folder);
			await this.askPages();
			// the project may be another by now, or the run done with: `due` calls again where it still waits
			const run = this.waiting.find((r) => r.folder === folder);
			if (!run || !this.ready || this.app.project.busy !== null || !this.inHome(run) || !this.isToAdd(run)) return;
			// it was added as it is, and nothing is new
			if (run.early && !whole) return;
			const id = run.test ?? this.at(run.module)?.id;
			const test = this.all.find((t) => t.id === id);
			const res = await this.app.project.addRun(folder, { ...(test ? { test: test.id } : {}), ...this.openedNow, ...this.homeOf(run) });
			this.taken(folder, whole);
			const module = this.all.find((t) => t.id === res.test)?.module;
			if (module && isTestModule(module) && !this.at(module)) this.place(module, res.test);
			this.wentTo(folder, res);
			this.told();
		} catch (err) {
			// a service that went away meanwhile: the run waits for it
			if (isAway(err)) return;
			// the service has another project open than this page knows of
			if (isOther(err)) this.stuck = this.summary;
			else this.set(folder, { state: 'refused', why: said(err) });
		} finally {
			this.adding = null;
		}
	}
	/** The opening of a project a request is for, so that the service puts nothing into another. */
	private get openedNow(): { opened?: string } {
		const { opened } = this.summary ?? {};
		return opened ? { opened } : {};
	}
	/** The project something was done in, for the service to refuse it to another. */
	private homeOf({ home }: Homed): { home?: { opened: string; id?: string; id_new?: boolean; file: string | null } } {
		return home?.opened ? { home: { opened: home.opened, ...(home.id ? { id: home.id } : {}), ...(home.idNew ? { id_new: true } : {}), file: home.file } } : {};
	}
	/** The project has the run: the list keeps it while its folder is not finished, and until the project is saved. */
	private taken(folder: string, whole: boolean): void {
		const added = this.addedNow;
		if (whole && !added) return this.dropped(folder);
		const now = this.home;
		this.runsOwed.change((all) => all.map((r) => (sameFolder(r.folder, folder) ? { ...r, state: 'waiting', home: r.home ?? now, early: !whole || undefined, since: whole ? undefined : (r.since ?? Date.now()), page: this.page, added } : r)));
	}

	/** Note where a run went: the window that ran it says so, whichever added it. */
	private wentTo(folder: string, res: AddedRun): void {
		const agent = this.runsOwed.all.find((r) => sameFolder(r.folder, folder))?.agent;
		const { title = '', file = null, key, opened = '', modified = false } = this.summary ?? {};
		const left = res.left.length ? ' Its long time histories stay in the run folder; the project tree lists them, with Bring In.' : '';
		this.went.change((all) => [...all.filter((w) => !sameFolder(w.folder, folder)), { folder, ...(agent !== undefined ? { agent } : {}), record: res.record, test: this.placeOf(res.record) ?? '', title, file, ...(key ? { key } : {}), left, page: this.page, opened, unsaved: modified }].slice(-WENT_KEPT));
	}
	/** The test a run's record is in and what it is called there, '' where that is none, or null where the project does not have it. */
	private placeOf(record: string): string | null {
		for (const { name, runs } of this.all) {
			const at = runs.findIndex((r) => r.record === record);
			if (at >= 0) return `${name} as ${runLabel(runs[at], at + 1)}`;
		}
		return this.runOf(record) ? '' : null;
	}
	/** What is said of a run that went to the project open now, as that is called now, and saved or not; nothing where the run was taken out of it. */
	private followedWent(w: Went, now: Home): Went[] {
		if (w.opened !== now.opened) return [w];
		const test = this.placeOf(w.record);
		if (test === null) return w.page === this.page ? [] : [w];
		const next = { ...w, test, title: now.title, file: now.file, ...(now.key ? { key: now.key } : {}), unsaved: w.unsaved && !!this.summary?.modified };
		return JSON.stringify(next) === JSON.stringify(w) ? [w] : [next];
	}
	private wentSaid({ test, title, file, key, left, page, opened, unsaved, agent }: Went): string {
		const here = opened === (this.summary?.opened ?? '');
		const project = this.homeSaid({ home: { opened, title, file, key } });
		return `${agent === undefined ? '' : `An agent (${agent}) ran it. `}Added to ${test ? `${test}, in ` : ''}${project}${page === this.page ? '' : ', by another window'}.${left}${unsaved ? ` The project ${here ? '' : 'there '}is not saved yet.` : ''}`;
	}

	private dropped(folder: string): void {
		this.runsOwed.change((all) => all.filter((r) => !sameFolder(r.folder, folder)));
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
		const run = this.runsOwed.all.find((r) => sameFolder(r.folder, folder));
		if (run && this.adding === run.folder && this.inHome(run)) return { tone: 'pass', text: `Adding the run to ${this.homeSaid(run)}.` };
		const why = run ? this.whyWaits(run) : null;
		if (run && why) return { tone: 'warn', text: why, ...(this.ready && !this.app.tests.live && this.mayAdd(run) ? { again: { label: this.againSaid(run), act: () => void this.again(run.folder) } } : {}) };
		if (run && !run.early && !run.added && run.state !== 'live') return { tone: 'pass', text: this.runSaid(run) };
		const went = this.went.all.find((w) => sameFolder(w.folder, folder));
		// only the control service that made it finishes a folder, while it still has the run
		const late = run?.early ? ` ${this.app.control.isOpen && run.at === this.station ? NOT_FINISHED : NEVER_FINISHED}` : '';
		return went ? { tone: 'pass', text: `${this.wentSaid(went)}${late}` } : null;
	}

	/** What `again` does with a run, in its button. */
	againSaid(run: WaitingRun): string {
		return run.home && this.inHome(run) ? 'Try Again' : this.addSaid([], [run]);
	}
	/** What the button does that puts these into the project open now, where a person says so: into their own tests where this may be their project. */
	addSaid(setups: WaitingSetup[], runs: WaitingRun[]): string {
		const its = (r: Homed): ProjectTest | null => this.ownTest(r) ?? this.clashOf(r);
		const named = (all: Homed[]): string[] => [...new Set(all.flatMap((r) => its(r)?.name ?? []))];
		const [replaced, into] = [named(setups.filter((s) => s.series === undefined)), named(runs)];
		const made = setups.filter((s) => (s.series === undefined ? !its(s) : !this.all.some((t) => t.module === 'series' && t.name === s.series))).length;
		if (!replaced.length && !(made && into.length)) return into.length === 1 ? `Add to ${into[0]}` : into.length ? 'Add to Their Tests' : 'Add to This Project';
		const does = [
			replaced.length ? `Replace the ${replaced.length === 1 ? `Setup of ${replaced[0]}` : `Setups of ${replaced.length} Tests`}` : '',
			made ? `Make ${made === 1 ? 'a New Test' : `${made} New Tests`}` : '',
			runs.length ? `Add ${runs.length === 1 ? 'the Run' : `${runs.length} Runs`}` : ''
		].filter(Boolean);
		return does.length < 3 ? does.join(' and ') : `${does.slice(0, -1).join(', ')} and ${does.at(-1)}`;
	}
	/** Try a run again in its own project, or by a person's word make the project that is open now its own. */
	async again(folder: string): Promise<void> {
		// the project it is asked for in, and not the one open once its turn comes
		const now = this.home;
		await this.inTurn(async () => {
			const run = this.waiting.find((r) => r.folder === folder);
			if (!run || run.early || (run.state === 'live' && !this.isUnseen(run)) || !now || !this.ready) return;
			this.set(folder, { state: 'waiting', why: undefined, page: this.page, ...(this.inHome(run) ? {} : { home: now, ...(this.ownTest(run) ? {} : { test: null }) }) });
			if (this.isOpenAs({ home: now, test: run.test }, this.home!)) await this.add(run);
		});
	}
	/** The run is not wanted in the project: its folder stays. */
	letGo(folder: string): void {
		this.dropped(folder);
	}
	/** A run folder was deleted: nothing of it waits. */
	forget(folder: string): void {
		this.dropped(folder);
		this.went.change((all) => all.filter((w) => !sameFolder(w.folder, folder)));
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
				const waits = this.runsOwed.all.find((r) => sameFolder(r.folder, folder));
				if ((waits?.early || waits?.added) && !this.inHome(waits)) throw new RequestError('refused', `This run is in ${this.homeSaid(waits)} already. Open that project to see it.`, 'project.add_run');
				if (waits?.home && !this.inHome(waits)) throw new RequestError('refused', `This run was made in ${this.homeSaid(waits)}, and waits for it. Open that project, or press Add to This Project in the project pane.`, 'project.add_run');
				const whole = !waits || (await this.finished(folder));
				const test = waits?.test ?? null;
				const res = await this.app.project.addRun(folder, { ...(test && this.all.some((t) => t.id === test) ? { test } : {}), ...this.openedNow });
				this.taken(folder, whole);
				this.wentTo(folder, res);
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

	private async make(module: TestModule, name?: string, project = this.openedNow): Promise<string> {
		await this.app.project.here('project.new_test');
		const res = await this.app.analysis.request<{ test: string; project: ProjectSummary }>('project.new_test', { module, ...(name ? { name } : {}), ...project });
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
			// in the project it was asked for in, whatever is open once its turn comes
			const project = this.openedNow;
			await this.inTurn(() => this.make(module, undefined, project));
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

	/** Why no test is removed now, or null. */
	get removeBlocked(): string | null {
		if (this.app.tests.live) return this.app.project.overLive('The test can be removed');
		return this.app.project.busy !== null ? 'The project is busy.' : null;
	}

	/** Remove a test, asked with what the service says goes and what stays. */
	async remove(test: ProjectTest): Promise<boolean> {
		if (this.removeBlocked) {
			this.app.project.error = this.removeBlocked;
			return false;
		}
		let holds: { said: string };
		try {
			holds = await this.app.analysis.request<{ said: string }>('project.test_holds', { test: test.id });
		} catch (err) {
			this.app.project.error = `${test.name} was not removed: ${said(err)}`;
			return false;
		}
		if (this.removeBlocked || !(await this.confirm(holds.said, 'Remove Test', `Remove ${test.name}?`))) return false;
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
