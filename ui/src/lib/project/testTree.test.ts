import { describe, expect, it } from 'vitest';
import type { ProjectRun, ProjectSummary, ProjectTest } from '$lib/protocol/types';
import { leftSaid, placesOf, rowsShown, runKey, runLabel, runSource, runTime, sectionOf, testKey, treeRows, type ObjectRow, type TreeRow } from './testTree';
import { KIND_ORDER } from './icons';

const object = (name: string, kind: string) => ({ name, kind, groups: [], verbs: [] });
const run = (record: string, objects: string[], over: Partial<ProjectRun> = {}): ProjectRun => ({
	record, run_uid: `u-${record}`, run_id: record, title: '', module: 'random', state: 'complete', label: 'Complete', said: 'It ran to its end.', source: 'SIM',
	started_unix: 1_800_000_000, ended_unix: 1_800_000_060, utc_offset_s: 0, objects: [record, ...objects], left: [], missing: [], ...over
});
const test = (id: string, over: Partial<ProjectTest> = {}): ProjectTest => ({ id, name: `Test ${id}`, module: 'random', kept: true, setup: null, table: null, runs: [], ...over });
const project = (over: Partial<ProjectSummary>): ProjectSummary => ({ title: 'Bracket Qual', file: null, modified: false, objects: [], tests: [], runs: [], links: [], ...over }) as unknown as ProjectSummary;

const named = (rows: TreeRow[]) => rows.filter((r): r is ObjectRow => r.row === 'object').map((r) => r.name);
/** The tree as it reads, a line a row, indented by what it stands under. */
const reads = (rows: TreeRow[]) => rows.map((r) => ' '.repeat(r.under.length) + (r.row === 'section' ? `[${r.title}]` : r.row === 'test' ? r.test.name : r.row === 'object' ? (r.label ?? r.short ?? r.name) : r.row === 'also' ? `${r.label} = ${r.short ?? r.name}` : r.row === 'left' ? `left ${r.left.name}` : 'note'));

const SMALL = project({
	objects: [
		object('Report', 'report'), object('Bracket', 'geometry'), object('Qual Random', 'specification'), object('Loose FRF', 'frf'), object('A Thing', 'not_yet_known'),
		object('S1', 'test_setup'), object('T1', 'channel_table'), object('R1', 'run_record'), object('R1 PSD', 'psd'), object('R1 Inputs', 'time_history'), object('R2', 'run_record'), object('R9', 'run_record'), object('R9 PSD', 'psd'), object('Spare Setup', 'test_setup')
	] as never,
	tests: [test('a', { setup: 'S1', table: 'T1', runs: [run('R1', ['R1 PSD', 'R1 Inputs', 'T1'], { left: [{ name: 'drives', channels: 1, frames: 10, rate_hz: 1, seconds: 3600, bytes: 2_000_000_000 }] }), run('R2', [])] }), test('b', { setup: 'S1' }), test('c')],
	runs: [run('R9', ['R9 PSD'], { title: 'Bare Table' })]
});

describe('the tree by test', () => {
	it('lists each test with its setup, its table and its runs in order, then the rest in named sections', () => {
		expect(reads(treeRows(SMALL))).toEqual([
			'[Tests]',
			'Test a', ' Setup', ' Channel Table', ' Run 1', '  R1 Inputs', '  R1 PSD', '  left drives', ' Run 2',
			'Test b', ' Setup = S1',
			'Test c', ' note',
			'[Runs in No Test]', 'Bare Table', ' R9 PSD',
			'[Specifications]', 'Qual Random',
			'[Geometry and Models]', 'Bracket',
			'[Reports]', 'Report',
			'[Setups and Channel Tables]', 'Spare Setup',
			'[Data]', 'Loose FRF',
			'[Other]', 'A Thing'
		]);
	});

	it('names a result under its run without the number that only keeps it apart from another run\'s', () => {
		const objects = ['R1', 'R2', 'R3'].map((n) => object(n, 'run_record')).concat(
			['Control PSD', 'Control PSD (2)', 'Control PSD (3)', 'Control PSD (4)', 'Drive PSD (7)', 'control_psd', 'control_psd (2)', 'Loose PSD', 'Loose PSD (2)'].map((n) => object(n, 'psd')),
			['Random Setup', 'Random Setup (2)'].map((n) => object(n, 'test_setup'))
		) as never;
		const rows = treeRows(project({
			objects,
			tests: [
				test('a', { setup: 'Random Setup', runs: [run('R1', ['Control PSD']), run('R2', ['Control PSD (2)', 'Drive PSD (7)', 'control_psd (2)']), run('R3', ['Control PSD (3)', 'Control PSD (4)'])] }),
				test('b', { setup: 'Random Setup (2)' }), test('c', { setup: 'Random Setup (2)' })
			]
		}));
		const under = (record: string) => rows.flatMap((r) => (r.row === 'object' && r.under.includes(runKey(record)) ? [r.short ?? r.name] : []));
		expect(under('R1')).toEqual(['Control PSD']);
		// (7) keeps it apart from nothing here: it is the name's own. Both of R2's control PSDs read the same in words
		expect(under('R2').sort()).toEqual(['Control PSD (2)', 'Drive PSD (7)', 'control_psd (2)']);
		// two of one run would read alike
		expect(under('R3')).toEqual(['Control PSD (3)', 'Control PSD (4)']);
		expect(reads(rows).slice(-6)).toEqual(['Test c', ' Setup = Random Setup', '[Data]', 'control_psd', 'Loose PSD', 'Loose PSD (2)']);
	});

	it('shows under a closed test or run nothing, and everything once all are open', () => {
		const rows = treeRows(SMALL);
		const open = new Set([testKey('a')]);
		const seen = named(rowsShown(rows, (k) => open.has(k)));
		expect(seen).toContain('R1');
		expect(seen).not.toContain('R1 PSD');
		expect(seen).not.toContain('R9 PSD');
		expect(rowsShown(rows, () => true)).toHaveLength(rows.length);
		open.add(runKey('R1'));
		expect(named(rowsShown(rows, (k) => open.has(k)))).toContain('R1 PSD');
	});

	it('lists every object of any project exactly once', () => {
		// a small generator, the same every time: tests that share setups, runs that share results, links across all of it
		let seed = 7;
		const next = (n: number) => ((seed = (Math.imul(seed, 1103515245) + 12345) & 0x7fffffff), (seed >>> 12) % n); // the low bits of such a generator hardly vary
		const kinds = [...KIND_ORDER, 'run_record', 'test_setup', 'test_series', 'a_kind_of_tomorrow'];
		for (let round = 0; round < 300; round++) {
			const objects = Array.from({ length: next(40) }, (_, i) => object(`O${i}`, kinds[next(kinds.length)]));
			const names = objects.map((o) => o.name);
			// a name the project does not hold too: a reference that outlived its object
			const pick = () => (names.length && next(12) ? names[next(names.length)] : 'Gone');
			const some = (n: number) => Array.from({ length: next(n) }, pick);
			const runs = () => some(4).map((r) => run(r, some(6)));
			const summary = project({
				objects: objects as never,
				tests: Array.from({ length: next(4) }, (_, i) => test(String(i), { setup: next(2) ? pick() : null, table: next(2) ? pick() : null, runs: runs() })),
				runs: runs(),
				links: Array.from({ length: next(4) }, () => ({ members: some(5), role: null, name: '' }))
			});
			const rows = treeRows(summary);
			expect([...named(rows)].sort()).toEqual([...names].sort());
			expect(new Set(rows.map((r) => r.key)).size).toBe(rows.length);
			// and each can be reached: what it stands under has a row before it
			const before = new Set<string>();
			for (const r of rows) {
				for (const u of r.under) expect(before.has(u) || (r.row === 'object' && u === `object:${r.name}`)).toBe(true);
				before.add(r.key);
				if (r.row === 'object' && r.as === 'run') before.add(runKey(r.name));
			}
		}
	});

	it('has a section for every kind the app draws', () => {
		for (const kind of KIND_ORDER) expect(sectionOf(kind), kind).not.toBe('Other');
		expect(sectionOf('a_kind_of_tomorrow')).toBe('Other');
	});

	it('tells what stands together: a test, a run, a section', () => {
		const at = placesOf(treeRows(SMALL));
		expect(at.get('R1')).toEqual({ place: testKey('a'), test: testKey('a') });
		expect(at.get('R1 PSD')).toEqual({ place: runKey('R1'), test: testKey('a') });
		expect([at.get('R9')!.test, at.get('R9 PSD')!.test]).toEqual([runKey('R9'), runKey('R9')]);
		expect(at.get('Bracket')).toEqual({ place: 'section:Geometry and Models', test: null });
	});
});

describe('a run in words', () => {
	it('is called by its place in its test, and by its title in none', () => {
		expect(runLabel(run('x', [], { title: 'Bare Table' }), 3)).toBe('Run 3');
		expect(runLabel(run('x', [], { title: 'Bare Table' }), null)).toBe('Bare Table');
		expect(runLabel(run('x', []), null)).toBe('Random Run');
	});

	it('is SIM or HARDWARE only where its record says so', () => {
		expect(runSource('SIM')).toBe('SIM');
		expect(runSource('HARDWARE')).toBe('HARDWARE');
		expect(runSource(null)).toBe('Source Not Said');
	});

	it('has its time by the station it ran on, with the date once it is another day', () => {
		const at = Date.UTC(2026, 11, 30, 15, 14) / 1000;
		const ran = { started_unix: at, utc_offset_s: -6 * 3600 };
		expect(runTime(ran, at + 3600)).toEqual({ short: '9:14', full: '2026-12-30 9:14' });
		expect(runTime(ran, at + 86_400)!.short).toBe('12-30 9:14');
		expect(runTime({ started_unix: null, utc_offset_s: null })).toBeNull();
	});

	it('says how long a recording left in its folder is, and what bringing it in writes', () => {
		expect(leftSaid({ name: 'inputs', channels: 4, frames: 1, rate_hz: 1, seconds: 3600, bytes: 2_949_120_000 })).toBe('1 h, 4 channels, 2.95 GB');
		expect(leftSaid({ name: 'drives', channels: 1, frames: 1, rate_hz: 1, seconds: 5400, bytes: 900 })).toBe('1 h 30 min, 1 channel, 900 bytes');
	});
});
