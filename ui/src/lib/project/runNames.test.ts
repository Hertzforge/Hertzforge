/** Every name a run keeps a result under has words, and a view shows the words alone. */
import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import type { TableView, View } from '$lib/protocol/types';
import { TEST_TYPES } from '$lib/acquire/testTypes.svelte';
import { holdsSaid, nameSaid, RUN_NAMES, TEST_NAMES, textSaid, viewSaid } from './runNames';

const RUNS = fileURLToPath(new URL('../../../../schema/golden/runs/', import.meta.url));

/** What the golden runs of every test type keep: their result files and their streams. */
function kept(dir = RUNS): string[] {
	return readdirSync(dir, { withFileTypes: true }).flatMap((d) => {
		if (!d.isDirectory()) return [];
		const inside = join(dir, d.name);
		if (d.name === 'results') return readdirSync(inside).filter((f) => f.endsWith('.json')).map((f) => f.slice(0, -5));
		if (d.name === 'streams') return readdirSync(inside, { withFileTypes: true }).filter((s) => s.isDirectory()).map((s) => s.name);
		return kept(inside);
	});
}

const NAMES = [...new Set(kept())].sort();
const internal = /[a-z]_[a-z0-9]/;

describe('the names a run keeps its results under', () => {
	it('each have words', () => {
		expect(NAMES.length).toBeGreaterThan(40);
		expect(NAMES.filter((n) => nameSaid(n) === n || internal.test(nameSaid(n)))).toEqual([]);
	});

	it('are told apart by their words', () => {
		const words = Object.values(RUN_NAMES);
		expect(new Set(words).size).toBe(words.length);
	});

	it('keep what tells two of them apart', () => {
		expect(['control_psd (2)', 'inputs pulse 3', 'drives identification', 'rec_0012', 'limit_ch2'].map(nameSaid)).toEqual(['Control PSD (2)', 'Inputs, pulse 3', 'Drives, identification', 'Recording 12', 'Limit Channel 2']);
	});

	it('leave the words a person gave alone', () => {
		expect(textSaid('inputs and drives')).toBe('Inputs and Drives');
		for (const name of ['the controls and drives', 'Truck Road Run 1', 'my_run_7', 'Bracket inputs', '/data/control_psd/a.csv', 'control_psd.csv']) expect([nameSaid(name), textSaid(name)]).toEqual([name, name]);
	});
});

describe('the test a run is of', () => {
	it('is named as the chooser names it', () => {
		const tests = readdirSync(RUNS, { recursive: true, encoding: 'utf8' }).filter((f) => f.endsWith('run.json')).map((f) => (JSON.parse(readFileSync(join(RUNS, f), 'utf8')) as { test: string }).test);
		expect(tests.length).toBeGreaterThan(14);
		const titles = TEST_TYPES.map((t) => t.title);
		for (const t of tests) expect(titles).toContain(TEST_NAMES[t]);
		expect(holdsSaid('mimo_twr run, completed, 14 log entries')).toBe('MIMO TWR run, completed, 14 log entries');
		expect(holdsSaid('4 records, 9 samples')).toBe('4 records, 9 samples');
	});
});

describe('a view made from a run', () => {
	const axis = { label: 'Frequency', unit: 'Hz', scale: 'log' as const };
	const views = (n: string): View[] => [
		{ view: 'spectrum', title: `${n} + ${n}`, x: axis, y: axis, series: [{ name: `${n}: 1 record 0`, role: 'measured', x: new Float32Array(), y: new Float32Array() }], groups: [{ label: `${n}: 1`, series: [0] }] } as unknown as View,
		{ view: 'waterfall', title: n, records: [`${n}: 1`] } as unknown as View,
		{ view: 'heatmap', title: n, rows: { label: 'Channel', ticks: [`${n}: 1`] }, columns: { label: '', ticks: [n] } } as unknown as View,
		{ view: 'bars', title: n, labels: [n] } as unknown as View,
		{ view: 'table', title: n, columns: ['Channel', n], rows: [[n, '1']] } as unknown as View
	];
	it('says no internal name in its title, legend, ticks or cells', () => {
		for (const n of NAMES) for (const v of views(n)) {
			const text = JSON.stringify(viewSaid(v));
			expect([n, internal.test(text.replace(/"[a-z_]+":/g, ''))]).toEqual([n, false]);
			if (n === 'inputs' || n === 'drives') expect(text).not.toMatch(new RegExp(`"${n}|\\+ ${n}`));
		}
	});

	it('is the same view when read again, and itself when it holds no such name', () => {
		const [v] = views('control_psd');
		expect(viewSaid(v)).toBe(viewSaid(v));
		expect(viewSaid(viewSaid(v))).toBe(viewSaid(v));
		const plain = views('Bracket')[0];
		expect(viewSaid(plain)).toBe(plain);
	});

	it('keeps the cells of a table that is typed into, which go back to the service', () => {
		const t = { view: 'table', title: 'control_psd', columns: ['Name'], rows: [['control_psd']], edit: { op: 'x', params: {}, columns: ['name'] } } as unknown as TableView;
		expect(viewSaid(t)).toMatchObject({ title: 'Control PSD', rows: [['control_psd']] });
	});
});
