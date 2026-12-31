/**
 * The mock analysis service's project: what the shell needs of the open project under `?mock=1`, kept
 * in memory and answered as the real service answers it. Everything in it is made up, and nothing is
 * computed or written: the object a click shows says so.
 */

import { defaultSetup, toConfig } from '$lib/acquire/setup';
import { MODULE_TITLES, SETUP_MODULES, type SetupModule, type TestSetupObject } from '$lib/acquire/setupFiles/setupFile';
import { PROTOCOL, type AddedRun, type DescribedFile, type LeftStream, type ProjectDetails, type ProjectObject, type ProjectRun, type ProjectSummary, type ProjectTest } from '../types';
import { MockError, type MockMethod } from './socket';

const SYSTEMS = ['m-kg-N-s', 'mm-kg-N-s', 'm-kg-N-s (g)', 'in-slinch-lbf-s (g)', 'ft-slug-lbf-s (g)'];
const NO_DETAILS: ProjectDetails = { article: '', part_number: '', serial_number: '', operator: '', notes: '', article_said: '' };

/** The projects the mock's landing page lists: two that open, and one whose file is gone. */
export const MOCK_RECENTS = [
	{ path: '/Projects/Bracket/Bracket Qual.hforge', title: 'Bracket Qual' },
	{ path: '/Projects/Deck/Deck Survey.hforge', title: 'Deck Survey' },
	{ path: '/Volumes/Archive/Plate Modal.hforge', title: 'Plate Modal' }
];

export const said = (d: ProjectDetails): string => [d.article, d.part_number && `part number ${d.part_number}`, d.serial_number && `serial number ${d.serial_number}`].filter(Boolean).join(', ');

let openings = 0;
/** Another project in the place of the one open, or the same file opened again. */
const opening = (): string => `mock-opened-${++openings}`;
const identity = (): string => `mock-project-${++openings}`;
/** The one name of a file: this disk takes two letter cases for one. */
const keyOf = (path: string): string => path.toLowerCase();

export const emptyProject = (title = 'Project'): ProjectSummary => ({ title, file: null, opened: opening(), id: identity(), id_new: false, units: null, details: { ...NO_DETAILS }, modified: false, objects: [], tests: [], runs: [], links: [], unresolved: [] });

/** A project as a file of the mock's holds it. */
interface Stored {
	project: ProjectSummary;
	changed_unix: number;
}

/** An object of the mock's: what a setup or a table holds is kept with it, so that a save and an open keep it too. */
type Held = ProjectObject & { mock?: { setup?: TestSetupObject; channels?: unknown[] } };
const object = (name: string, kind: string, holds: string, more: Partial<Held> = {}): Held => ({ name, kind, holds, units_defined: true, groups: [], ...more }) as Held;

const END = { complete: 'Complete', stopped: 'Stopped', aborted: 'Aborted', other: 'Other' } as const;
type Ended = keyof typeof END;
/** How a run ended, from the outcome its own module gave it. */
const endOf = (outcome: string | null): Ended => (outcome === null ? 'other' : /abort|trip/.test(outcome) ? 'aborted' : /stop/.test(outcome) ? 'stopped' : 'complete');
const SAID: Record<Ended, string> = { complete: 'The run was carried out to its end.', stopped: 'The operator pressed Stop.', aborted: 'The operator pressed Abort.', other: 'The record does not say how the run ended.' };

/** A project's run with its objects, called apart from the ones the project has. */
function runOf(taken: (name: string) => string, module: string, run_id: string, end: Ended, over: Partial<ProjectRun> = {}): { run: ProjectRun; objects: Held[] } {
	const source = over.source === undefined ? 'SIM' : over.source;
	const results = [['control_psd', 'psd', '1 PSD'], ['drive_psd', 'psd', '1 PSD']].map(([name, kind, holds]) => object(taken(name), kind, holds, { source } as Partial<Held>));
	const record = object(taken('Run Record'), 'run_record', `${module} run, ${END[end].toLowerCase()}`, { source } as Partial<Held>);
	const objects = [...results, record];
	return {
		objects,
		run: { record: record.name, run_uid: `mock-${run_id}`, run_id, title: '', module, state: end, label: END[end], said: SAID[end], source, started_unix: null, ended_unix: null, utc_offset_s: null, objects: objects.map((o) => o.name), left: [], missing: [], ...over }
	};
}
/** A name nothing in `held` has: the service numbers one that is taken. */
function apart(held: () => string[]): (name: string) => string {
	const given = new Set<string>();
	return (name) => {
		let out = name;
		for (let n = 2; given.has(out) || held().includes(out); n++) out = `${name} (${n})`;
		given.add(out);
		return out;
	};
}

/** The project the landing page opens to show what a project of tests looks like. */
function bracketQual(now: number): Partial<ProjectSummary> {
	const objects: Held[] = [];
	const taken = apart(() => []);
	const utc_offset_s = -new Date(now * 1000).getTimezoneOffset() * 60;
	const add = (module: string, id: string, end: Ended, at: number, over: Partial<ProjectRun> = {}) => {
		const folder = `~/Hertzforge_Data/20260301-0${id.slice(-1)}0000_${module}_${id}`;
		const made = runOf(taken, module, id, end, { started_unix: at, ended_unix: at + 300, utc_offset_s, run_folder: folder, ...(over.left ? { left_in: folder } : {}), ...over });
		objects.push(...made.objects);
		return made.run;
	};
	const table = (name: string) => objects.push(object(name, 'channel_table', '2 channels'));
	const setup: TestSetupObject = { module: 'random', protocol: PROTOCOL, config: toConfig(defaultSetup()) as unknown as Record<string, unknown>, table: { rows: null } as unknown as TestSetupObject['table'], title: '', notes: '', origin: { kind: 'typed' } as TestSetupObject['origin'] };
	const long: LeftStream = { name: 'inputs', channels: 4, frames: 92_160_000, rate_hz: 25_600, seconds: 3600, bytes: 2_949_120_000 };
	objects.push(object('Random Setup', 'test_setup', 'Random setup', { mock: { setup } }));
	table('Random Channel Table');
	const x = [add('random', 'r-0001', 'aborted', now - 6_000), add('random', 'r-0002', 'stopped', now - 5_280), add('random', 'r-0003', 'complete', now - 4_380, { left: [long] })];
	table('SRS Channel Table');
	const z = [add('srs', 'r-0004', 'complete', now - 90_000, { source: 'HARDWARE' })];
	const survey = [add('sine', 'r-0005', 'complete', now - 180_000), add('sine', 'r-0006', 'complete', now - 179_000), add('sine', 'r-0007', 'stopped', now - 178_000)];
	const loose = add('recorder', 'r-0008', 'complete', now - 260_000, { title: 'Shipping Survey', source: 'HARDWARE' });
	objects.push(object('Qual Random', 'specification', '1 record'), object('Separation Shock', 'shock_specification', '1 record'), object('Bracket', 'geometry', '412 nodes'), object('Bracket Modes', 'shape_set', '6 modes'), object('Qual Test Report', 'report', '2 pages'), object('Handbook Drive', 'time_history', '1 record'));
	return {
		objects,
		tests: [
			{ id: 'mock-x', name: 'Random, X Axis', module: 'random', kept: true, setup: 'Random Setup', table: 'Random Channel Table', runs: x },
			{ id: 'mock-z', name: 'SRS, Z Axis', module: 'srs', kept: true, setup: null, table: 'SRS Channel Table', runs: z },
			{ id: 'mock-s', name: 'Bare Fixture Survey', module: 'sine', kept: true, setup: null, table: null, runs: survey }
		],
		runs: [loose]
	};
}

const isExchange = (path: string): boolean => /\.(mat|h5|hdf5|escdf)$/i.test(path);
const withSuffix = (path: string): string => (/\.\w+$/.test(path) ? path : `${path}.hforge`);
const words = (params: Record<string, unknown>, key: string): string => (typeof params[key] === 'string' ? (params[key] as string).trim() : '');

export class MockProject {
	open: ProjectSummary | null = null;
	private readonly files = new Map<string, Stored>();
	/** Folders that cannot be read, as on a drive that is not connected. */
	readonly away = new Set<string>();
	private units = SYSTEMS[0];
	/** Work kept from a session that ended without a save, until it is restored or let go. */
	private kept: { id: string; title: string; file: string; at: string; said: string }[] = [];
	/** The page's own name, so that a reload under the same page finds its project. */
	private claimed = new Map<string, ProjectSummary>();
	private page = '';

	private tests = 0;

	/** `outcome`: how the run recorded in a folder ended, where the page knows it. */
	constructor(now = Date.now() / 1000, private readonly outcome: (folder: string) => string | null = () => null) {
		const held = (title: string, over: Partial<ProjectSummary> = {}): ProjectSummary => ({ ...emptyProject(title), ...over });
		this.files.set(MOCK_RECENTS[0].path, { project: held('Bracket Qual', { id: 'mock-bracket-qual', file: MOCK_RECENTS[0].path, details: this.detailed({ article: 'Bracket', part_number: 'AB-1042', serial_number: '003', operator: 'A. Person' }), ...bracketQual(now) }), changed_unix: now - 600 });
		this.files.set(MOCK_RECENTS[1].path, { project: held('Deck Survey', { id: 'mock-deck-survey', file: MOCK_RECENTS[1].path }), changed_unix: now - 9 * 86_400 });
		this.kept = [{ id: 'kept-1', title: 'Slip Table Checkout', file: '', at: new Date((now - 86_400) * 1000).toISOString().replace('T', ' ').slice(0, 16) + ' UTC', said: '' }];
	}

	private detailed(given: Partial<ProjectDetails>, was: ProjectDetails = NO_DETAILS): ProjectDetails {
		const d = { ...was, ...given };
		return { ...d, article_said: said(d) };
	}

	/** The open project, or a new one: an import and a run's end make one where there is none. */
	get now(): ProjectSummary {
		return (this.open ??= emptyProject());
	}

	private put(given: ProjectSummary): { project: ProjectSummary } {
		const heldBy = (name: string | null) => (name === null ? null : ((given.objects.find((o) => o.name === name) as Held | undefined)?.mock ?? name));
		const project = { ...given, key: given.file && keyOf(given.file), ...(given.tests ? { tests: given.tests.map((t) => ({ ...t, mark: JSON.stringify([heldBy(t.setup), heldBy(t.table)]) })) } : {}) };
		this.open = project;
		if (this.page) this.claimed.set(this.page, project);
		return { project: structuredClone(project) };
	}

	/** The project changed: not saved until it is saved. */
	change(over: Partial<ProjectSummary> = {}): ProjectSummary {
		return this.put({ ...this.now, ...over, modified: true }).project;
	}

	/** The file was renamed, moved or deleted: it is not there, and its folder can be read. */
	private gone(path: string): boolean {
		return !this.files.has(path) && !this.away.has(path.slice(0, path.lastIndexOf('/')));
	}

	/** Written to another file than its own it is a project of its own, where the old one stays behind. */
	private write(path: string, project: ProjectSummary): ProjectSummary {
		const file = withSuffix(path);
		if (isExchange(file) && file !== project.file) {
			// an export: the project is as unsaved as before
			this.files.set(file, { project: structuredClone({ ...project, id: identity(), modified: false }), changed_unix: Date.now() / 1000 });
			return project;
		}
		const apart = project.file !== null && project.file !== file && !this.gone(project.file);
		const saved = { ...project, ...(apart ? { id: identity() } : {}), file, units: this.units, modified: false, id_new: false };
		this.files.set(file, { project: structuredClone(saved), changed_unix: Date.now() / 1000 });
		return saved;
	}

	private taken(): (name: string) => string {
		return apart(() => this.now.objects.map((o) => o.name));
	}
	private test(params: Record<string, unknown>): ProjectTest {
		const found = (this.now.tests ?? []).find((t) => t.id === params.test);
		if (!found) throw new MockError('not_found', `the project has no test '${String(params.test)}'`);
		return found;
	}
	private newTest(module: string, name: string): ProjectTest {
		if (module !== 'series' && !(SETUP_MODULES as readonly string[]).includes(module)) throw new MockError('refused', `a test is not of ${module}`);
		const base = name || (module === 'series' ? 'Test Series' : MODULE_TITLES[module as SetupModule]);
		const names = (this.now.tests ?? []).map((t) => t.name);
		let called = base;
		for (let n = 2; names.includes(called); n++) called = `${base} ${n}`;
		return { id: `mock-${++this.tests}`, name: called, module, kept: true, setup: null, table: null, runs: [] };
	}
	/** The tests with `test` as it is now, last where it is new. */
	private withTest(test: ProjectTest): ProjectTest[] {
		const tests = this.now.tests ?? [];
		return tests.some((t) => t.id === test.id) ? tests.map((t) => (t.id === test.id ? test : t)) : [...tests, test];
	}
	/** What goes with a test: its setup, its table and its runs' objects, less what another test uses. */
	private holds(test: ProjectTest): { goes: string[]; stays: Record<string, string> } {
		const others = (this.now.tests ?? []).filter((t) => t !== test).flatMap((t) => [t.setup, t.table, ...t.runs.flatMap((r) => r.objects)]);
		const own = [...new Set([test.setup, test.table, ...test.runs.flatMap((r) => r.objects)])].filter((n): n is string => n !== null);
		return { goes: own.filter((n) => !others.includes(n)), stays: Object.fromEntries(own.filter((n) => others.includes(n)).map((n) => [n, 'used'])) };
	}
	private without(names: string[], from = this.now): Partial<ProjectSummary> {
		const gone = new Set(names);
		const runs = (all: ProjectRun[]) => all.filter((r) => !gone.has(r.record)).map((r) => ({ ...r, objects: r.objects.filter((n) => !gone.has(n)) }));
		const left = (name: string | null) => (name !== null && gone.has(name) ? null : name);
		return { objects: from.objects.filter((o) => !gone.has(o.name)), tests: (from.tests ?? []).map((t) => ({ ...t, setup: left(t.setup), table: left(t.table), runs: runs(t.runs) })), runs: runs(from.runs ?? []) };
	}

	private meant(params: Record<string, unknown>, said: string): void {
		const { opened, id, id_new, file, tests = [] } = this.now;
		const home = params.home as { opened: string; id?: string; id_new?: boolean; file?: string | null } | undefined;
		const isPath = !!home?.file && !!file && keyOf(home.file) === keyOf(file);
		const isHome = !home || home.opened === opened || (isPath && (home.id === id || (!!(home.id_new || id_new) && tests.some((t) => t.id === params.test))));
		if ((params.opened !== undefined && params.opened !== opened) || !isHome) throw new MockError('refused', `${said} than the one open`, 'other_project');
	}

	private applySetup(params: Record<string, unknown>) {
		this.meant(params, 'The setup was not saved: it is for another project');
		const setup = params.setup as TestSetupObject;
		const test = params.test === undefined ? this.newTest(setup.module, '') : { ...this.test(params) };
		if (test.module === 'series') throw new MockError('refused', `${test.name} is a test series, which has no setup of its own: each of its steps has one`);
		if (test.module !== setup.module) throw new MockError('refused', `${test.name} is a ${MODULE_TITLES[test.module as SetupModule]} test, and the setup is for ${MODULE_TITLES[setup.module]}`);
		const now = test.setup && this.setupIn(test.setup);
		if (params.test !== undefined && 'over' in params && params.over !== test.mark && JSON.stringify(now) !== JSON.stringify(setup)) throw new MockError('refused', `The setup of ${test.name} has changed since this one was applied, so this one was not saved over it`, 'setup_changed', { mark: test.mark });
		const taken = this.taken();
		const title = MODULE_TITLES[setup.module];
		const last = test.runs.at(-1)?.record;
		if (last && test.setup && JSON.stringify(this.setupIn(test.setup)?.config) !== JSON.stringify(setup.config)) test.changed_since = last;
		test.setup ??= taken(`${title} Setup`);
		const channels = params.channels as unknown[] | undefined;
		if (channels) test.table ??= taken(`${title} Channel Table`);
		const made: Held[] = [object(test.setup, 'test_setup', `${title} setup`, { mock: { setup: structuredClone(setup) } }), ...(channels && test.table ? [object(test.table, 'channel_table', `${channels.length} channels`, { mock: { channels: structuredClone(channels) } })] : [])];
		const objects = [...this.now.objects.filter((o) => !made.some((m) => m.name === o.name)), ...made];
		return { test: test.id, setup: test.setup, table: test.table, project: this.change({ objects, tests: this.withTest(test) }) };
	}

	private addRun(params: Record<string, unknown>): AddedRun {
		this.meant(params, 'The run was not added: it is of another project');
		const folder = String(params.path).replace(/\/$/, '');
		const all = (p: ProjectSummary) => [...(p.tests ?? []).flatMap((t) => t.runs.map((run) => ({ run, test: t.id }))), ...(p.runs ?? []).map((run) => ({ run, test: '' }))];
		const here = all(this.now).find(({ run }) => run.run_folder === folder);
		if (here) {
			if (params.histories !== 'all' || !here.run.left.length) return { test: here.test, record: here.run.record, added: [], left: here.run.left, was: 'already', moved: false, made_test: false, by: 'held', project: structuredClone(this.now) };
			const taken = this.taken();
			const brought = here.run.left.map((s) => object(taken(s.name), 'time_history', `${s.channels} records`));
			const { left_in: _in, ...run } = { ...here.run, left: [], objects: [...here.run.objects, ...brought.map((o) => o.name)] };
			const swap = (runs: ProjectRun[]) => runs.map((r) => (r.record === run.record ? run : r));
			const project = this.change({ objects: [...this.now.objects, ...brought], tests: (this.now.tests ?? []).map((t) => ({ ...t, runs: swap(t.runs) })), runs: swap(this.now.runs ?? []) });
			return { test: here.test, record: run.record, added: brought.map((o) => o.name), left: [], was: 'updated', moved: false, made_test: false, by: 'held', project };
		}
		const named = /(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)_([a-z_]+)_([^_]+)$/.exec(folder);
		if (!named) throw new MockError('refused', `${folder} is not a run's folder: it has no run.json`);
		const [year, month, day, hour, minute, second] = named.slice(1, 7).map(Number);
		const module = named[7];
		const started = Date.UTC(year, month - 1, day, hour, minute, second) / 1000;
		const { run, objects } = runOf(this.taken(), module, named[8], endOf(this.outcome(folder)), { started_unix: started, ended_unix: Date.now() / 1000, utc_offset_s: -new Date(started * 1000).getTimezoneOffset() * 60, run_folder: folder });
		const told = params.test === undefined ? null : this.test(params);
		if (told && told.module !== 'series' && told.module !== module) throw new MockError('refused', `${told.name} is a ${MODULE_TITLES[told.module as SetupModule]} test, and the run is of another`);
		const same = (this.now.tests ?? []).filter((t) => t.module === module);
		const test = told ?? (same.length === 1 ? same[0] : this.newTest(module, ''));
		const project = this.change({ objects: [...this.now.objects, ...objects], tests: this.withTest({ ...test, runs: [...test.runs, run], changed_since: undefined }) });
		return { test: test.id, record: run.record, added: run.objects, left: [], was: 'added', moved: false, made_test: !told && same.length !== 1, by: told ? 'told' : 'module', project };
	}

	private saveSetup(name: string, setup: TestSetupObject, replace: boolean) {
		if (!replace && this.now.objects.some((o) => o.name === name)) throw new MockError('refused', `the project already holds an object named '${name}'`);
		const made = object(name, 'test_setup', `${MODULE_TITLES[setup.module]} setup`, { mock: { setup: structuredClone(setup) } });
		return { name, project: this.change({ objects: [...this.now.objects.filter((o) => o.name !== name), made] }) };
	}
	private readonly setupIn = (name: unknown): TestSetupObject | undefined => (this.now.objects.find((o) => o.name === name) as Held | undefined)?.mock?.setup;

	describe(path: string): DescribedFile {
		const held = this.files.get(path);
		if (!held) return { path, exists: false, gone: this.gone(path), title: null, id: null, changed_unix: null, size: null, tests: null, runs: null, problem: 'The file is not there.' };
		const { tests = [], runs = [] } = held.project;
		return { path, exists: true, gone: false, title: held.project.title, id: held.project.id ?? null, changed_unix: held.changed_unix, size: 1_000_000, tests: tests.length, runs: runs.length + tests.reduce((n, t) => n + t.runs.length, 0), problem: '' };
	}

	readonly methods: Record<string, MockMethod> = {
		'project.claim': (params) => {
			this.page = String(params.session ?? '');
			const held = this.claimed.get(this.page) ?? null;
			this.open = held;
			return { project: held && structuredClone(held) };
		},
		'project.station': (params) => ({ name: params.name }),
		'project.new': (params) => {
			const title = words(params, 'title') || 'Project';
			const project = { ...emptyProject(title), details: this.detailed((params.details ?? {}) as Partial<ProjectDetails>), units: (params.units as string | undefined) ?? null };
			const folder = words(params, 'folder');
			const path = words(params, 'path') || (folder && `${folder.replace(/\/+$/, '')}/${title}.hforge`);
			if (!path) return this.put(project);
			if (this.files.has(path)) throw new MockError('refused', `${folder || path} already has a file named ${title}.hforge. Give the project another name or another folder, or open that file`, 'file_exists', { path });
			return this.put(this.write(path, project));
		},
		'project.set_details': (params) => {
			const details = this.detailed((params.details ?? {}) as Partial<ProjectDetails>, this.now.details);
			return { project: this.change({ details, ...('units' in params ? { units: params.units as string | null } : {}) }) };
		},
		'project.describe': (params) => ({ files: (params.paths as string[]).map((path) => this.describe(path)) }),
		'project.retitle': (params) => ({ project: this.change({ title: words(params, 'title') }) }),
		'project.open': (params) => {
			const path = String(params.path);
			const held = this.files.get(path);
			if (!held) throw new MockError('not_found', `${path}: the file is not there`);
			// a file from before ids has none: it is given one, which its next save keeps
			return this.put({ ...structuredClone(held.project), file: path, opened: opening(), id: held.project.id ?? identity(), id_new: held.project.id === undefined });
		},
		'project.save': (params) => {
			const path = words(params, 'path') || this.now.file;
			if (!path) throw new MockError('bad_request', 'The project has no file yet: give the path to save it at');
			const file = withSuffix(path);
			const seen = `seen-${this.files.get(file)?.changed_unix}`;
			if (params.ask_replace === true && file !== this.now.file && this.files.has(file) && params.seen !== seen) {
				const cut = file.lastIndexOf('/');
				const [folder, name] = [file.slice(0, cut), file.slice(cut + 1)];
				throw new MockError('refused', params.seen === undefined ? `${folder} already has a file named ${name}. Saving over it replaces what it holds` : `${name} in ${folder} was changed after the question about it, so nothing was written. Saving over it replaces what it holds now`, 'file_exists', { path: file, key: keyOf(file), choices: ['save_as', 'replace'], seen });
			}
			const { project } = this.put(this.write(path, this.now));
			if (!project.modified) return { path: file, project };
			const [name, own] = [file, project.file ?? ''].map((each) => each.slice(each.lastIndexOf('/') + 1));
			const note = `${name} was written at ${new Date().toTimeString().slice(0, 5)} with the project as it was then.`;
			return { path: file, project, export: { note, unsaved: `The project itself is still not saved${own ? ` in ${own}` : ': save it as .hforge'}.` } };
		},
		'project.recovery': () => ({ copies: structuredClone(this.kept) }),
		'project.recover': (params) => {
			const copy = this.kept.find((k) => k.id === params.id);
			if (!copy) throw new MockError('not_found', 'That copy is no longer kept');
			this.kept = this.kept.filter((k) => k !== copy);
			return params.action === 'restore' ? { project: this.change({ ...emptyProject(copy.title), file: copy.file || null }) } : {};
		},
		'project.new_test': (params) => {
			this.meant(params, 'The test was not made: it is for another project');
			const test = { ...this.newTest(String(params.module), words(params, 'name')), setup: (params.setup as string) ?? null, table: (params.table as string) ?? null };
			return { test: test.id, project: this.change({ tests: this.withTest(test) }) };
		},
		'project.rename_test': (params) => {
			const test = this.test(params);
			return { test: test.id, project: this.change({ tests: this.withTest({ ...test, name: words(params, 'name') }) }) };
		},
		'project.test_holds': (params) => {
			const test = this.test(params);
			const { goes, stays } = this.holds(test);
			const count = (n: number, what: string) => `${n || 'no'} ${what}${n === 1 ? '' : 's'}`;
			const runs = test.runs.length;
			return { objects: goes, runs, stays: Object.keys(stays), said: [`${test.name} holds ${count(runs, 'run')}.`, `Removing it removes ${count(goes.length, 'object')} from the project.`, ...(runs ? [runs === 1 ? "The run's folder on the disk stays." : "The runs' folders on the disk stay."] : [])].join(' ') };
		},
		'project.remove_test': (params) => {
			const test = this.test(params);
			const { goes } = this.holds(test);
			const kept = this.without(goes);
			return { removed: goes, project: this.change({ ...kept, tests: kept.tests?.filter((t) => t.id !== test.id) }) };
		},
		'project.apply_setup': (params) => this.applySetup(params),
		'project.add_run': (params) => this.addRun(params),
		'project.remove': (params) => ({ project: this.change(this.without(params.names as string[])) }),
		'project.setups': () => ({ setups: this.now.objects.flatMap((o) => (this.setupIn(o.name) ? [{ name: o.name, module: this.setupIn(o.name)!.module, title: '', protocol: PROTOCOL, origin: { kind: 'typed' }, holds: o.holds }] : [])), runs: [] }),
		'project.seeds': () => ({ seeds: [] }),
		'project.save_setup': (params) => this.saveSetup(words(params, 'name'), params.setup as TestSetupObject, params.replace === true),
		'project.open_setup': (params) => {
			const setup = this.setupIn(params.name);
			if (!setup) throw new MockError('refused', `'${String(params.name)}' holds no setup`);
			return { setup: structuredClone(setup) };
		},
		'project.actions': () => ({ table: { kinds: [], rows: [], more: [] } }),
		'project.show': (params) => ({ title: String((params.names as string[] | undefined)?.[0] ?? ''), views: [], note: 'The mock service holds no data to show.' }),
		'project.children': () => ({ kind: 'grid', rows: [], columns: [], cells: [], icons: [], undefined: [] }),
		'project.journal': () => ({ lines: ['# The mock service keeps no journal.'] }),
		'units.system': (params) => {
			if (typeof params.name === 'string') this.units = params.name;
			return { name: this.units, systems: SYSTEMS, length: { unit: 'm', to_si: 1 }, quantities: {} };
		},
		'files.choose': () => {
			throw new MockError('refused', 'The mock service shows no file dialogs; type the path instead.');
		}
	};
}
