import { describe, expect, it } from 'vitest';
import { validate } from '$lib/forms/params';
import type { ParamDescriptor, ProjectChildren, ProjectObject, TableView, View } from '$lib/protocol/types';
import { belongs, blankWords, clearable, damageAsked, headed, localLabel, momentSaid, motionsTogether, needed, numbersSaid, timeSaid, timesSaid, newestFirst, clockSaid, withBlanks, partWords, pickedFrom, plainly, recordsOf, shownValue } from './specifyForm';

const param = (name: string, more: Partial<ParamDescriptor> = {}) => ({ name, label: name, type: 'number', ...more }) as ParamDescriptor;

describe('what a form of Specify asks', () => {
	it('asks a coverage and a confidence only of a limit that takes a person\'s own', () => {
		const shown = (statistic: string) => ['coverage', 'confidence', 'k', 'low'].filter((name) => belongs(param(name), { statistic }));
		expect(shown('P99/90')).toEqual(['low']);
		expect(shown('tolerance')).toEqual(['coverage', 'confidence', 'low']);
		expect(shown('mean_k')).toEqual(['k', 'low']);
		expect(belongs(param('coverage'), {})).toBe(true);
	});

	it('needs what has no default and takes no blank', () => {
		expect([param('by', { type: 'string' }), param('by', { type: 'string', default: '' }), param('level'), param('level', { default: 3 }), param('level', { optional: true })].map(needed), 'a number is a person\'s to type too, unless it may be left blank').toEqual([true, false, true, false, false]);
		expect(blankWords(param('by', { label: 'Accepted by (a person)' }))).toBe('Accepted by is needed: fill it in.');
	});

	it('says a duration in a unit it is read in, and a run of numbers as a range', () => {
		expect([0.05, 60, 600, 7200, 9000].map(timeSaid)).toEqual(['0.05 s', '60 s', '10 min (600 s)', '2 h (7,200 s)', '2.5 h (9,000 s)']);
		expect(numbersSaid([1, 2, 3, 4, 6, 8, 9])).toBe('1-4, 6, 8-9');
	});

	it('names each record of a list or a grid by its number and its channel', () => {
		expect(recordsOf({ kind: 'channels', channels: [{ dof: '1X+' }, { dof: '2Y+' }] } as unknown as ProjectChildren)).toEqual([{ number: 1, dof: '1X+', label: '1: 1X+' }, { number: 2, dof: '2Y+', label: '2: 2Y+' }]);
		const grid = { kind: 'grid', columns: ['A', 'B'], rows: [{ dof: '1X+', label: '1X+' }, { dof: '2Y+', label: '2Y+' }], cells: [[0, 2], [1, -1]] } as unknown as ProjectChildren;
		expect(recordsOf(grid).map((each) => each.label)).toEqual(['1: 1X+ and A', '2: 2Y+ and A', '3: 1X+ and B']);
	});

	it('lists what this derivation made first, and heads nothing where there is one kind', () => {
		const picker = param('source', { type: 'enum', options_from: 'objects:psd', options: ['Old', 'Flight', 'Limit'].map((value) => ({ value, label: value })) } as Partial<ParamDescriptor>);
		expect(headed(picker, { made: ['Limit', 'Gone'], event: ['Flight', 'Limit'] })).toEqual({ Limit: 'Made in this derivation', Flight: 'Of this event', Old: 'Elsewhere in the project' });
		expect(headed(picker, { made: [], event: [] })).toBeNull();
	});

	it('asks the level only of a motion that is specified, beside its state', () => {
		const text = (name: string) => param(name, { type: 'string', default: '' });
		const all = ['state_x', 'state_rx', 'level_x', 'level_rx', 'level_db'].map(text);
		const asked = (values: Record<string, string>) => motionsTogether(all.filter((p) => belongs(p, { state_x: '', state_rx: '', ...values }))).map((p) => p.name);
		expect(asked({ states: '3dof' })).toEqual(['state_x', 'level_x', 'state_rx', 'level_db']);
		expect(asked({ states: '6dof' })).toEqual(['state_x', 'level_x', 'state_rx', 'level_rx', 'level_db']);
		expect(asked({ states: '6dof', state_x: 'free' })).not.toContain('level_x');
		expect(partWords(text('level_x'), ' ')).toBe('Type the level, or choose From the data.');
		expect([partWords(text('level_x'), ''), partWords(text('level_x'), '0.01')]).toEqual([null, null]);
	});

	it('picks a test and a revision from what the series on the form holds', () => {
		const test = param('test', { type: 'string', picks: 'series.tests' } as Partial<ParamDescriptor>);
		const objects = [{ name: 'Program', kind: 'test_series', groups: [], tests: ['Vertical', 'Lateral'] }] as unknown as ProjectObject[];
		expect(pickedFrom(test, { series: 'Program' }, objects)).toMatchObject({ type: 'enum', options: [{ value: 'Vertical' }, { value: 'Lateral' }] });
		expect(pickedFrom({ ...test, default: '' }, { series: 'Program' }, objects).options).toHaveLength(3);
		expect(pickedFrom(test, { series: 'Gone' }, objects)).toBe(test);
	});

	it('lists the fields that can be left with nothing', () => {
		expect(clearable(param('clear', { label: 'Clear (fields to leave with nothing: Axis, Control law)' }))).toEqual(['Axis', 'Control law']);
		expect(clearable(param('axis', { label: 'Axis (one of: X, Y)' }))).toEqual([]);
	});

	it('says a value as a person reads it', () => {
		expect([shownValue(param('low', { unit: 'Hz' }), 20.0000001), shownValue(param('low'), ''), shownValue(param('pool'), true)]).toEqual(['20 Hz', 'blank', 'on']);
	});

	it('lets the numbers the service says may be blank be so, and those of its own list only for a service that says it of none', () => {
		const params = [param('deepest_db', { blank_ok: true }), param('most')];
		const blank = (given: ParamDescriptor[], said?: boolean) => withBlanks('project.new_tailoring_policy', given, said).filter((p) => !needed(p)).map((p) => p.name);
		expect(blank(params)).toEqual(['deepest_db']);
		expect(blank([param('deepest_db'), param('most'), param('other')])).toEqual(['deepest_db', 'most']);
		expect(blank([param('deepest_db'), param('most')], true), 'said of another operation').toEqual([]);
	});

	it('says what to state for the damage a count adds, where the service could not read it', () => {
		const params = [param('damage_b'), param('damage_q')];
		const trade = (columns: string[], ...rows: string[][]) => ({ view: 'table', title: 'Breakpoints against what they add', columns, rows }) as TableView;
		const without = trade(['Used', 'Area added [dB]'], ['4', '1.20'], ['5', '0.80']);
		const read = (view: TableView, sent = {}, given = params) => damageAsked(view, given, sent as never) as TableView;
		expect(read(without)).toMatchObject({ columns: ['Used', 'Area added [dB]', 'Damage added: state exponent b and Q'], rows: [['4', '1.20', '–'], ['5', '0.80', '–']] });
		expect(read(without, { damage_b: 6 }).columns[2]).toBe('Damage added: state Q');
		expect(read(trade(['Used', 'Area added [dB]', 'Damage added [dB]'], ['4', '1.20', 'n/a'])).columns).toEqual(['Used', 'Area added [dB]', 'Damage added: state exponent b and Q']);
		// values that came stand, and what has no such field is left as it is
		const held = trade(['Used', 'Area added [dB]', 'Damage added, narrow-band [dB]'], ['4', '1.20', '0.31']);
		expect(read(held)).toBe(held);
		expect(read(without, { damage_b: 6, damage_q: 10 })).toBe(without);
		expect(read(without, {}, [])).toBe(without);
	});

	it('says a moment by the clock on the wall, and nothing else otherwise', () => {
		const at = '2026-01-05T20:49:53+00:00';
		const view = { view: 'table', title: '', columns: ['Object', 'At'], rows: [['2026-01-05', at]] } as TableView;
		expect((timesSaid(view) as TableView).rows).toEqual([['2026-01-05', momentSaid(at)]]);
	});

	it('lets a number that says when it is needed be left blank, and no other', () => {
		const most = { ...param('max_breakpoints'), type: 'integer', default: null, required_when: 'the profile is kept' } as unknown as ParamDescriptor;
		const plain = { ...param('test_seconds'), type: 'number', default: undefined } as ParamDescriptor;
		const [free, asked] = withBlanks('project.shape_profile', [most, plain]);
		expect([needed(free), validate(free, null)]).toEqual([false, null]);
		expect(needed(asked)).toBe(true);
		expect(validate(asked, null)).not.toBeNull();
	});
});

describe('a result as Specify shows it', () => {
	const row = (label: string, value: number | string, unit: string | null = null, status = 'info') => ({ label, value, unit, status });
	const rows = (...given: ReturnType<typeof row>[]) => (plainly({ view: 'reading', title: 'Shape', rows: given } as unknown as View) as unknown as { rows: ReturnType<typeof row>[] }).rows;
	it('has one line per kind, with what each channel has, and the verdict first', () => {
		expect(rows(row('Added', 'Spec'), row('Knee, 101Z+', 324.9, 'Hz'), row('Limit on velocity, 101Z+', 'Not given, so not judged'), row('Knee, 102Z+', 327.1, 'Hz'), row('Limit on velocity, 102Z+', 'Not given, so not judged'), row('Kurtosis, 101Z+, 3 for Gaussian', '10 as measured'), row('Ends', 'At rest', null, 'pass'))).toEqual([
			row('Ends', 'At rest', null, 'pass'),
			row('Added', 'Spec'),
			row('Knee', '101Z+ 324.9; 102Z+ 327.1', 'Hz'),
			row('Limit on velocity', 'Not given, so not judged, at each of 101Z+, 102Z+'),
			row('Kurtosis, 101Z+, 3 for Gaussian', '10 as measured')
		]);
	});
	it('keeps apart the channels that are judged differently', () => {
		expect(rows(row('Peak, 101Z+', 6, 'g', 'fail'), row('Peak, 102Z+', 5, 'g', 'pass'))).toHaveLength(2);
	});
	it('gives a measured number four figures, and a count every one', () => {
		expect(rows(row('Plateau', 58883.2, 'm/s^2'), row('Lines', 58883))).toEqual([row('Plateau', 58880, 'm/s^2'), row('Lines', 58883)]);
	});
	it('writes the numbers of a table in one form, and a total time in words', () => {
		const said = plainly({ view: 'table', title: '', columns: ['Level', 'Total [s]'], rows: [['1.065e+04', '720000'], ['5337', '0.02'], ['2.1e-10', '']] } as unknown as View) as unknown as { columns: string[]; rows: string[][] };
		expect(said.columns).toEqual(['Level', 'Total time']);
		expect(said.rows).toEqual([['10650', '200 h (720,000 s)'], ['5337', '0.02 s'], ['2.1e-10', '']]);
	});
	it('draws the bands of a single record as a line on flat axes, and several in depth', () => {
		const axis = { label: 'Frequency', unit: 'Hz', scale: 'log' };
		const one = { view: 'waterfall', title: 'Bands', x: axis, z: { ...axis, label: 'PSD', unit: 'g^2/Hz' }, records: ['1Z+'], offsets: new Uint32Array([0, 2]), x_values: new Float32Array([10, 20]), z_values: new Float32Array([1, 2]), x_range: [10, 20] } as unknown as View;
		expect(plainly(one)).toMatchObject({ view: 'spectrum', title: 'Bands', x: axis, y: { label: 'PSD' }, series: [{ name: '1Z+', role: 'measured' }] });
		// the events marked on a record are marked on its plot
		const regions = [{ x0: 11, x1: 12, kind: 'segment', label: 'Event 1, marked' }];
		expect(plainly({ ...one, regions } as never)).toMatchObject({ view: 'spectrum', regions });
		expect(plainly({ ...one, records: ['1Z+', '2Z+'] } as never)).toMatchObject({ view: 'waterfall' });
	});
});

describe('times and revisions as they are shown', () => {
	it('says a time as the report does: to the minute, on this clock, with its zone', () => {
		const at = new Date('2026-12-25T12:33:04+00:00');
		const two = (n: number) => String(n).padStart(2, '0');
		const said = momentSaid(at.toISOString());
		expect(said).toContain(`${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())} `);
		expect(said).toMatch(at.getTimezoneOffset() ? /UTC[+-]\d+(:\d\d)?\)?$/ : / UTC$/);
		expect(momentSaid('some day')).toBe('some day');
	});

	it('says the day of an issued revision by the clock on the wall, whichever day the label has', () => {
		// 18:00 in Mountain time on the 26th, when the UTC day has turned
		const at = '2026-12-27T01:00:00+00:00';
		for (const day of ['2026-12-26', '2026-12-27'])
			expect(localLabel({ at, label: `Ascent, 2026-01-02, revision A, ${day}, in force` })).toBe(`Ascent, 2026-01-02, revision A, ${momentSaid(at)}, in force`);
		expect(localLabel({ at, label: 'Ascent, revision A, 2026-12-26, superseded by B' })).toBe(`Ascent, revision A, ${momentSaid(at)}, superseded by B`);
	});
	it('says a time in local words wherever it stands in a sentence, a table or a reading', () => {
		const at = '2026-12-25T12:33:04+00:00';
		const local = momentSaid(at);
		expect(clockSaid(`Signed by B. Okafor at ${at}, before measuring`)).toBe(`Signed by B. Okafor at ${local}, before measuring`);
		expect(clockSaid('kept 2026-12-25 12:33 UTC')).toBe(`kept ${momentSaid('2026-12-25T12:33Z')}`);
		expect((timesSaid({ view: 'table', title: '', columns: ['Said'], rows: [[`At ${at}`]] } as unknown as View) as { rows: string[][] }).rows[0][0]).toBe(`At ${local}`);
		expect((timesSaid({ view: 'reading', title: '', rows: [{ label: 'Signed', value: `at ${at}`, status: 'info' }] } as unknown as View) as { rows: { value: string }[] }).rows[0].value).toBe(`at ${local}`);
	});
	it('puts the revision issued last first, and leaves every other table as it came', () => {
		const table = { view: 'table', title: 'Issued from Life', columns: ['Specification', 'Revision', 'At'], rows: [['S', 'A', '2026-12-25T05:33:28Z'], ['S', 'B', '2026-12-25T05:37:24Z']] } as unknown as View;
		expect((newestFirst(table) as { rows: string[][] }).rows.map((row) => row[1])).toEqual(['B', 'A']);
		const other = { ...table, columns: ['Step', 'Stage', 'At'] } as unknown as View;
		expect(newestFirst(other)).toBe(other);
	});
});
