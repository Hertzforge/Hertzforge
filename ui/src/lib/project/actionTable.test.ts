import { describe, expect, it } from 'vitest';
import type { ActionRow, ActionTable } from '$lib/protocol/types';
import { kindWords, moreIn, moreWords, nestedRows, rowsFor } from './actionTable';

const row = (verb: string, more: Partial<ActionRow> = {}): ActionRow => ({
	id: `project.${verb.toLowerCase()}`,
	verb,
	kind: 'run',
	ready: true,
	...more
});

const table: ActionTable = {
	kinds: ['geometry'],
	rows: [
		row('Off', { ready: false, reason: 'no' }),
		row('Export'),
		row('Solve', { modules: ['geometry'] }),
		row('Add Node', { part: true }),
		row('Plot', { kind: 'default', id: 'show.plot' }),
		row('Mesh', { modules: ['geometry'] }),
		row('Averaging', { modules: ['signals', 'modal'] })
	],
	more: ['shape_set', 'geometry']
};

describe('the action table', () => {
	const verbs = (held: ActionTable, module: 'modal' | 'report' | 'signals' | 'shock' | 'geometry') => rowsFor(held, module).map((r) => r.verb);
	const fit: ActionTable = { kinds: ['frf'], rows: [row('Fit', { modules: ['modal'] })], more: [] };

	it('puts defaults first, then the part, then the rest, and leaves out what cannot run', () => {
		expect(verbs(table, 'modal')).toEqual(['Plot', 'Add Node', 'Export', 'Solve', 'Mesh', 'Averaging']);
	});

	it('cuts the rows to the module', () => {
		expect(verbs(table, 'report')).toEqual(['Plot', 'Add Node', 'Export']);
		expect(verbs(fit, 'report')).toEqual([]);
	});

	it('offers the analysis module every row an earlier analysis module had', () => {
		for (const module of ['signals', 'shock', 'geometry'] as const) expect(verbs(fit, module)).toEqual(['Fit']);
	});

	it('counts what other modules offer the selection, by home', () => {
		// nothing an analysis row offers is in another module, whichever earlier id names it
		expect(moreIn(table, 'modal')).toEqual([]);
		expect(moreIn(table, 'signals')).toEqual([]);
		expect(moreIn(table, 'report')).toEqual([{ module: 'signals', count: 3 }]);
	});

	it('words a kind for a sentence', () => {
		expect(kindWords('time_history')).toBe('time history');
		expect(kindWords('group')).toBe('element group');
	});

	it('says what else could be picked, another of a kind picked already', () => {
		expect(moreWords(table)).toBe('a shape set or another geometry');
		expect(moreWords({ ...table, more: ['geometry', 'frf', 'time_history'], kinds: ['shape_set'] })).toBe('a geometry, an FRF or a time history');
		expect(moreWords({ ...table, parts: ['group'], more: ['group'] })).toBe('another element group');
		expect(moreWords({ ...table, more: [] })).toBe('');
	});
});

describe('rows under the row they work from', () => {
	const rows: ActionRow[] = [
		row('Plot', { kind: 'default', id: 'show.plot' }),
		row('PSDs', { under: 'project.averaging' }),
		row('Integrate'),
		row('Averaging', { open: true }),
		row('FRFs', { under: 'project.averaging' }),
		row('Filter'),
		row('Apply', { under: 'project.filter' }),
		row('Orphan', { under: 'project.missing' }),
		row('Rename', { kind: 'self', id: 'self.rename', under: 'group.object' }),
		{ id: 'group.object', verb: 'Object', kind: 'group', ready: true }
	];
	const drawn = (open: Record<string, boolean> = {}) => nestedRows(rows, (id, atFirst) => open[id] ?? atFirst).map((r) => `${'  '.repeat(r.depth)}${r.verb}${r.holds ? (r.opened ? ' v' : ' >') : ''}`);

	it('lists a group under its row while it is open, and opens the ones that say so', () => {
		expect(drawn()).toEqual(['Plot', 'Integrate', 'Averaging v', '  PSDs', '  FRFs', 'Filter >', 'Orphan', 'Object >']);
	});

	it('takes the choice made by hand over how a group opens at first', () => {
		expect(drawn({ 'project.averaging': false, 'project.filter': true, 'group.object': true })).toEqual(['Plot', 'Integrate', 'Averaging >', 'Filter v', '  Apply', 'Orphan', 'Object v', '  Rename']);
	});

	it('leaves a row whose holder is not there where it was, and a group of nothing out', () => {
		const few = rows.filter((r) => r.id !== 'self.rename' && r.id !== 'project.averaging');
		expect(nestedRows(few, () => false).map((r) => r.verb)).toEqual(['Plot', 'PSDs', 'Integrate', 'FRFs', 'Filter', 'Orphan']);
	});

	it('draws a view listed before its setting under it, as MAC under Project', () => {
		const pair: ActionRow[] = [
			row('MAC', { kind: 'default', id: 'show.mac', under: 'project.set_projection' }),
			row('Project', { id: 'project.set_projection', open: true, live: true }),
			row('Match Modes', { id: 'project.match_modes', under: 'project.set_projection' }),
			row('Link', { kind: 'self', id: 'self.link' })
		];
		expect(nestedRows(pair, (_id, atFirst) => atFirst).map((r) => `${'  '.repeat(r.depth)}${r.verb}`)).toEqual(['Project', '  MAC', '  Match Modes', 'Link']);
	});

	it('reads a row under its holder without the holder\'s own words', () => {
		const six: ActionRow[] = [{ id: 'group.auto_compute', verb: 'Auto Compute', kind: 'group', ready: true }, row('Auto Compute Random', { id: 'project.work_up_random', under: 'group.auto_compute' }), row('Predict', { under: 'group.auto_compute' })];
		expect(nestedRows(six, () => true).map((r) => r.label)).toEqual(['Auto Compute', 'Random', 'Predict']);
	});
});
