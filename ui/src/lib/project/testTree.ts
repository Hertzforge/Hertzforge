/**
 * What the project tree lists, and where: a folder for each test, with its setup, its channel table
 * and its runs in time order, each run with its results under it; then the runs in no test, and
 * every other object in the section its kind is read in. An object is listed once, however many
 * tests or runs name it: the first of them has it, and a test whose setup or table stands
 * elsewhere says where. Within a section, and within a run, the objects keep the tree's order
 * (`order.ts`), so what is linked stands together.
 */

import type { LeftStream, ProjectRun, ProjectSummary, ProjectTest } from '$lib/protocol/types';
import { treeOrder } from './order';
import { nameSaid, TEST_NAMES } from './runNames';

export interface SectionRow {
	row: 'section';
	key: string;
	title: string;
	under: string[];
}
export interface TestRow {
	row: 'test';
	key: string;
	test: ProjectTest;
	under: string[];
}
export interface ObjectRow {
	row: 'object';
	key: string;
	name: string;
	depth: number;
	/** What it is to its test: null for an object that only stands in a section, or among a run's results. */
	as: 'setup' | 'table' | 'run' | null;
	/** What the row is called where that is not the object's own name. */
	label?: string;
	/** A run's result, named without the number that only keeps it apart from another run's in the project. */
	short?: string;
	/** The test it stands under, and the run its row is or stands under. */
	test?: ProjectTest;
	run?: ProjectRun;
	under: string[];
}
/** A setup or table of a test that is listed elsewhere: named here, and no second row of the object. */
export interface AlsoRow {
	row: 'also';
	key: string;
	label: string;
	name: string;
	short?: string;
	under: string[];
}
/** Time histories left in the run's folder: no object of the project until they are brought in. */
export interface LeftRow {
	row: 'left';
	key: string;
	depth: number;
	run: ProjectRun;
	left: LeftStream;
	under: string[];
}
/** A test with nothing in it yet: what puts something there. */
export interface NoteRow {
	row: 'note';
	key: string;
	text: string;
	under: string[];
}
export type TreeRow = SectionRow | TestRow | ObjectRow | AlsoRow | LeftRow | NoteRow;

const SECTIONS = [
	{ title: 'Specifications', kinds: ['specification', 'shock_specification', 'transient_specification', 'sine_sweep_specification', 'environment', 'derivation_record', 'tailoring_policy'] },
	{ title: 'Geometry and Models', kinds: ['geometry', 'photos', 'shape_set', 'element_shape_set', 'element_stress', 'stress_comparison', 'matched_modes', 'predictions', 'article_model', 'component', 'region', 'component_map'] },
	{ title: 'Reports', kinds: ['report', 'run_log_extract'] },
	{ title: 'Setups and Channel Tables', kinds: ['test_setup', 'channel_table', 'test_series', 'test_requirement'] },
	{ title: 'Data', kinds: ['time_history', 'time_comparison', 'spectrum', 'psd', 'srs', 'sine_level', 'sine_level_set', 'sine_target', 'frf', 'coherence', 'multiple_coherence'] }
] as const;
/** Where an object of a kind this build does not know stands, so that nothing goes unlisted. */
const ELSE = 'Other';
const SECTION_OF = new Map<string, string>(SECTIONS.flatMap((s) => s.kinds.map((k) => [k, s.title] as const)));
export const sectionOf = (kind: string): string => SECTION_OF.get(kind) ?? ELSE;

/** A name without the number the project puts after one it has already (`Control PSD (5)`). */
const bare = (name: string): string => name.replace(/ \(\d+\)$/, '');

/** The keys a test's folder and a run's row are kept open or closed by. */
export const testKey = (id: string): string => `test:${id}`;
export const runKey = (record: string): string => `run:${record}`;

/** A run of a test is called by its place in it; one in no test by its own title. */
export function runLabel(run: ProjectRun, place: number | null): string {
	return place === null ? run.title || `${TEST_NAMES[run.module] ?? run.module} Run` : `Run ${place}`;
}

/** Every row of the tree, whatever is open: `under` names the folders and runs it stands in. */
export function treeRows(summary: ProjectSummary | null | undefined): TreeRow[] {
	if (!summary) return [];
	const held = new Map(summary.objects.map((o) => [o.name, o]));
	const placed = new Map<string, string>();
	/** The object is this row's, unless another row has it already or the project has none of that name. */
	const claim = (name: string | null, where: string): name is string => {
		if (name === null || !held.has(name) || placed.has(name)) return false;
		placed.set(name, where);
		return true;
	};
	const tests = summary.tests ?? [];
	const loose = summary.runs ?? [];
	// the rows that say what they are are given out first: a run's results never take a test's setup, or another run's record
	for (const test of tests) for (const name of [test.setup, test.table]) claim(name, test.name);
	for (const [test, runs] of [...tests.map((t) => [t, t.runs] as const), [null, loose] as const]) for (const run of runs) claim(run.record, test?.name ?? 'Runs in No Test');

	const alike = new Map<string, number>();
	for (const name of held.keys()) alike.set(bare(name), (alike.get(bare(name)) ?? 0) + 1);
	/** The name without its number, where the project has another of that name: a number that keeps nothing apart is the name's own. */
	const short = (name: string): string => (alike.get(bare(name))! > 1 ? bare(name) : name);

	const out: TreeRow[] = [];
	const shown = new Set<string>();
	const heading = (title: string) => out.push({ row: 'section', key: `section:${title}`, title, under: [] });
	const runRows = (run: ProjectRun, place: number | null, test: ProjectTest | undefined, depth: number, under: string[]) => {
		const key = runKey(run.record);
		// what stands under a run is reached through its row: without one, it stands where the row would
		const has = held.has(run.record) && !shown.has(run.record);
		if (has) {
			shown.add(run.record);
			out.push({ row: 'object', key: `object:${run.record}`, name: run.record, depth, as: 'run', label: runLabel(run, place), test, run, under });
		}
		const within = has ? [...under, key] : under;
		const results = treeOrder(run.objects.filter((name) => claim(name, run.record)).map((name) => held.get(name)!), summary.links);
		const reads = results.map((o) => nameSaid(short(o.name)));
		results.forEach((o, i) => {
			const only = short(o.name) !== o.name && reads.indexOf(reads[i]) === reads.lastIndexOf(reads[i]);
			out.push({ row: 'object', key: `object:${o.name}`, name: o.name, depth: depth + 1, as: null, ...(only ? { short: short(o.name) } : {}), test, run, under: within });
		});
		for (const left of run.left) out.push({ row: 'left', key: `left:${run.record}:${left.name}`, depth: depth + 1, run, left, under: within });
	};

	if (tests.length) heading('Tests');
	for (const test of tests) {
		const under = [testKey(test.id)];
		out.push({ row: 'test', key: testKey(test.id), test, under: [] });
		for (const [as, name, label] of [['setup', test.setup, 'Setup'], ['table', test.table, 'Channel Table']] as const) {
			if (name === null || !held.has(name)) continue;
			if (shown.has(name)) out.push({ row: 'also', key: `also:${test.id}:${as}`, label, name, ...(short(name) !== name ? { short: short(name) } : {}), under });
			else {
				shown.add(name);
				out.push({ row: 'object', key: `object:${name}`, name, depth: 1, as, label, test, under });
			}
		}
		if (!test.runs.length && !test.setup && !test.table) out.push({ row: 'note', key: `note:${test.id}`, text: test.module === 'series' ? 'Its runs are added here as the series is carried out.' : 'Apply Setup saves the setup here, and its runs are added as they end.', under });
		test.runs.forEach((run, i) => runRows(run, i + 1, test, 1, under));
	}
	if (loose.length) heading('Runs in No Test');
	for (const run of loose) runRows(run, null, undefined, 0, []);

	const rest = treeOrder(summary.objects.filter((o) => !placed.has(o.name)), summary.links);
	for (const title of [...SECTIONS.map((s) => s.title), ELSE]) {
		const here = rest.filter((o) => sectionOf(o.kind) === title);
		if (!here.length) continue;
		heading(title);
		for (const o of here) out.push({ row: 'object', key: `object:${o.name}`, name: o.name, depth: 0, as: null, under: [] });
	}
	return out;
}

/** The rows in view, given the folders that are closed and the runs that are open. */
export const rowsShown = (rows: TreeRow[], isOpen: (key: string) => boolean): TreeRow[] => rows.filter((r) => r.under.every(isOpen));

/** Where each object's row stands: the test's folder, the run or the section it is directly in, and the test's folder if it is in one. */
export const placesOf = (rows: TreeRow[]): Map<string, { place: string; test: string | null }> => {
	const out = new Map<string, { place: string; test: string | null }>();
	let section = '';
	for (const r of rows) {
		if (r.row === 'section') section = r.key;
		// a run in no test is a folder of its own
		else if (r.row === 'object') out.set(r.name, { place: r.under.at(-1) ?? section, test: r.under[0] ?? (r.as === 'run' ? runKey(r.name) : null) });
	}
	return out;
};

/** The words of a run's end and of where it ran; a record that does not say its source is never taken for either. */
export function runSource(source: string | null): string {
	return source === 'SIM' ? 'SIM' : source === 'HARDWARE' ? 'HARDWARE' : source === null ? 'Source Not Said' : source;
}

const two = (n: number): string => String(n).padStart(2, '0');

/** When a run started by its own station's clock: the time, with the date where that is not today's (`now`, unix seconds). */
export function runTime(run: Pick<ProjectRun, 'started_unix' | 'utc_offset_s'>, now = Date.now() / 1000): { short: string; full: string } | null {
	if (run.started_unix === null) return null;
	const offset = run.utc_offset_s ?? -new Date(run.started_unix * 1000).getTimezoneOffset() * 60;
	const at = new Date((run.started_unix + offset) * 1000);
	const today = new Date((now + offset) * 1000);
	const time = `${at.getUTCHours()}:${two(at.getUTCMinutes())}`;
	const day = `${at.getUTCFullYear()}-${two(at.getUTCMonth() + 1)}-${two(at.getUTCDate())}`;
	const same = day === `${today.getUTCFullYear()}-${two(today.getUTCMonth() + 1)}-${two(today.getUTCDate())}`;
	return { short: same ? time : `${two(at.getUTCMonth() + 1)}-${two(at.getUTCDate())} ${time}`, full: `${day} ${time}` };
}

/** How long a recording left in its folder is, as a person says it. */
export function lengthSaid(seconds: number): string {
	if (seconds < 60) return `${Number(seconds.toPrecision(2))} s`;
	const minutes = Math.round(seconds / 60);
	if (minutes < 60) return `${minutes} min`;
	const rest = minutes % 60;
	return `${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ''}`;
}

export function sizeSaid(bytes: number): string {
	const units = ['bytes', 'kB', 'MB', 'GB', 'TB'];
	let n = bytes;
	let k = 0;
	while (n >= 1000 && k < units.length - 1) (n /= 1000), k++;
	return `${k === 0 ? n : Number(n.toPrecision(3))} ${units[k]}`;
}

/** A stream left in its folder, in a line: what it is, how long, how many channels and how much disk it takes. */
export const leftSaid = (left: LeftStream): string => `${lengthSaid(left.seconds)}, ${left.channels} ${left.channels === 1 ? 'channel' : 'channels'}, ${sizeSaid(left.bytes)}`;

/** Where a test's setup or table that is not its own row stands, in words. */
export const alsoSaid = (row: AlsoRow): string => `the same as ${nameSaid(row.short ?? row.name)} above`;

/** Which run a test's setup was changed after, where the one shown is not the one that run ran. */
export function changedSince(test: ProjectTest): string | null {
	const at = test.changed_since ? test.runs.findIndex((r) => r.record === test.changed_since) : -1;
	return at < 0 ? null : `changed since Run ${at + 1}`;
}
