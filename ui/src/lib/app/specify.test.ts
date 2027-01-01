import { refusedFields } from '$lib/forms/told';
import { describe, expect, it, vi } from 'vitest';
import { AppState } from './state.svelte';
import { readConfig } from './config';
import { RequestError } from '$lib/protocol/client.svelte';
import { KIND_NOTES, sentParams } from './specify.svelte';
import { SpecifyState } from './specify.svelte';
import { momentSaid, placeSaid } from './specifyForm';
import { acceptances, broughtSaid, broughtTogether, byKind, clears, didSaid, comparisonLacks, grouped, names, products, readFindings, readFlow, readSuperseded, readPlan, readStages, recorded, replayMarked, sameNamed, staleOf, type Step } from './specifyStages';
import type { LifeEvent, OperationDescriptor, ParamDescriptor, ProjectSummary, View } from '$lib/protocol/types';

// The real state class with the service stubbed. `refresh()` is called by hand where the
// `$effect` in Specify.svelte runs it when the project or the event changes.

const enumOf = (name: string, options_from: string, more = {}) => ({ name, label: name, type: 'enum', options_from, ...more });
const ENVIRONMENT = enumOf('environment', 'objects:environment');
const EVENT = { name: 'event', label: 'Event', type: 'string' };
const INSIDE = enumOf('derivation', 'objects:derivation_record', { default: '' });
const DERIVE = 'project.derive_specification';
const SCALE = 'project.scale_specification';
const ops = [
	{ id: 'project.apply_finding_action', title: 'Apply Action', params: [enumOf('data', 'objects:time_history'), { name: 'action', label: 'Action', type: 'enum', options: [{ value: 'mask', label: 'Mask' }, { value: 'keep', label: 'Leave' }] }], previews: true },
	{ id: 'project.new_environment', title: 'Create Environment', params: [{ name: 'name', label: 'Name', type: 'string', default: 'Environment' }] },
	{ id: 'project.start_derivation', title: 'Start Derivation', params: [ENVIRONMENT, EVENT, { name: 'name', label: 'Name', type: 'string', default: '' }] },
	{ id: 'project.add_environment_event', title: 'Add Event', params: [ENVIRONMENT, EVENT, { name: 'kind', label: 'Kind', type: 'enum', options: [{ value: 'random', label: 'Random' }, { value: 'shock', label: 'Shock' }] }, { name: 'duration_s', label: 'Duration', type: 'number', min: 0 }] },
	{ id: 'project.add_environment_source', title: 'Add Source', params: [ENVIRONMENT, enumOf('source', 'objects:psd'), EVENT, { name: 'source_class', label: 'Class', type: 'enum', options: [{ value: 'field', label: 'Field' }, { value: 'model', label: 'Model' }] }] },
	{ id: DERIVE, title: 'Derive Specification', params: [enumOf('source', 'objects:psd'), { name: 'more', label: 'More', type: 'string', default: '' }, { name: 'more_records', label: 'More records', type: 'string', default: '' }, { name: 'coverage', label: 'Coverage', type: 'number', default: 0.95, suggest: 'project.suggest_coverage' }, { name: 'margin_db', label: 'Margin', type: 'number', default: 0 }, INSIDE] },
	{ id: SCALE, title: 'Scale', params: [enumOf('specification', 'objects:specification'), { name: 'decibels', label: 'dB', type: 'number', default: 3 }], previews: true },
	{ id: 'project.accept_derivation_finding', title: 'Accept a Finding', params: [enumOf('derivation', 'objects:derivation_record'), { name: 'finding', label: 'Finding', type: 'string' }, { name: 'by', label: 'By', type: 'string' }] }
].map((o) => ({ workspace: 'specify', summary: '', outputs: ['table'], ...o })) as unknown as OperationDescriptor[];

const life = {
	name: 'Life',
	kind: 'environment',
	groups: [],
	events: [
		{ name: 'Cruise', kind: 'random', duration_s: 60, occurrences: 10, location: '', form: 'an autospectral density', total_s: 600, needs: '', issued: [], sources: [{ object: 'Flight 1', class: 'field', label: 'HARDWARE' }, { object: 'Flight 2', class: 'lab', label: 'HARDWARE' }, { object: 'Model', class: 'model', label: 'SIM' }] },
		{ name: 'Landing', kind: 'shock', duration_s: 0.02, occurrences: 1, location: '', form: 'a shock response spectrum', total_s: 0.02, needs: 'it has no sources', issued: [], sources: [] }
	]
};
const psd = (name: string) => ({ name, kind: 'psd', groups: [] });
const record = (name: string, revision: string | null = null) => ({ name, kind: 'derivation_record', groups: [], derives: { environment: 'Life', event: 'Cruise', revision } });
const project = (...objects: unknown[]) => ({ title: 't', file: null, modified: false, active_geometry: null, links: [], objects }) as unknown as ProjectSummary;
const FULL = [life, psd('Flight 1'), psd('Flight 2'), psd('Model'), psd('Other')];

const table = (columns: string[], ...rows: string[][]) => ({ view: 'table', title: '', columns, rows }) as unknown as View;
const STAGES = [
	table(
		['Stage', 'State', 'Summary', 'Operations', 'Waiting'],
		['Sources', 'In work', '3 sources', 'project.start_derivation, project.add_environment_event, project.add_environment_source', ''],
		['Combine', 'Needs a person', '', DERIVE, '1'],
		['Check and issue', 'Not started', '', 'project.accept_derivation_finding', '']
	),
	table(['Stage', 'Finding', 'Default action', 'Can be accepted'], ['Combine', 'Step 1 rests on what has changed', 'Do the step again', 'Yes']),
	table(['Object', 'Of', 'Class', 'Step'], ['Flight 1', 'Flight 1', 'field', ''], ['Flight 2', 'Flight 2', 'lab', ''], ['Model', 'Model', 'model', '']),
	table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Derive Specification', DERIVE, 'Flight 1', 'Spec', '']),
	table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name'], ['1', 'Margin', '6.0', 'PERSON', ''], ['1', 'Coverage', '0.95', 'DEFAULT', ''], ['1', 'Records', '1-3', 'APPROVED', 'A. Person'])
];

const FINDINGS = [
	table(
		['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'],
		['Sources', 'Blocks issue', 'Spikes', 'It raises the level.', 'Mask it.', 'Yes', '', 'Flight 1 Screened', '2', 'Mask, Leave'],
		['Combine', 'Blocks issue', 'Step 1 rests on what has changed', '', 'Do the step again', 'Yes', '1', '', '', ''],
		['Combine', 'Note', 'Few records', '', 'Add records', 'No', '1', '', '', '']
	)
];
const PLAN = [
	table(['Event', 'Specified as', 'Total [s]', 'Sources', 'Issued', 'Status', 'Needs'], ['Cruise', 'An autospectral density', '600', '3', 'Spec revision B', 'Spec issued as revision B', ''], ['Landing', 'A shock response spectrum', '0.02', '0', '', 'Not started', 'it has no sources']),
	table(['Specification', 'Event', 'Revision', 'Object', 'Derivation', 'Issued by', 'At', 'Now'], ['Spec', 'Cruise', 'A', 'Spec', 'Record', 'A. Person', '', 'Superseded by revision B'], ['Spec', 'Cruise', 'B', 'Spec 2', 'Record 2', 'A. Person', '', 'As issued'])
];

type Sent = { op: string; params: Record<string, unknown>; preview?: boolean };

async function make(summary: ProjectSummary, answer: (sent: Sent) => unknown = () => ({ views: [] }), stages = STAGES) {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=none'));
	const runs: Sent[] = [];
	const asked: Record<string, unknown>[] = [];
	app.analysis.request = vi.fn(async (method: string, params: Sent) => {
		if (method === 'project.suggest_coverage') return (asked.push(params as never), { value: 0.9, reason: 'Few records.' });
		if (method !== 'op.run') return {};
		if (params.op === 'project.derivation_stages') return { views: stages };
		if (params.op === 'project.open_findings') return { views: FINDINGS };
		if (params.op === 'project.plan_specifications') return { views: PLAN };
		runs.push(params);
		return answer(params);
	}) as never;
	app.catalog = { operations: ops } as never;
	app.project.summary = summary;
	await app.specify.refresh();
	return { app, s: app.specify, runs, asked };
}

describe('the stages as the service says them', () => {
	it('are read by column heading, with who chose what under its step', () => {
		const read = readStages([...STAGES].reverse());
		expect(read.stages.map((s) => [s.name, s.state, s.waiting])).toEqual([['Sources', 'In work', 0], ['Combine', 'Needs a person', 1], ['Check and issue', 'Not started', 0]]);
		expect(read.stages[1].operations).toEqual([DERIVE]);
		expect(read.findings).toMatchObject([{ stage: 'Combine', finding: 'Step 1 rests on what has changed', matters: 'Blocks issue', action: 'Do the step again', accepts: true }]);
		expect(read.steps[0].chosen.map((c) => [c.param, c.by, c.name])).toEqual([['Margin', 'PERSON', ''], ['Coverage', 'DEFAULT', ''], ['Records', 'APPROVED', 'A. Person']]);
	});

	it('are none for an event no derivation is started for', () => {
		expect(readStages(STAGES.slice(0, 2)).steps).toEqual([]);
	});
});

const STALE = 'Step 3 is stale: it rests on Limit (0a1b2c3d), which step 4 replaced with Limit (2) (4d5e6f70) and on Track (00000001), which step 5 replaced with Track (00000002)';
const RENAME = { id: 'project.rename_dof', title: 'Rename DOF', params: [enumOf('source', 'objects:psd'), { name: 'old', label: 'DOF', type: 'string', default: '' }, { name: 'new', label: 'New name', type: 'string' }, { name: 'source_records', label: 'Records', type: 'string', default: '' }] };
const ISSUE = { id: 'project.issue_derivation', title: 'Issue Revision', params: [INSIDE, enumOf('specification', 'objects:specification', { default: '' }), { name: 'by', label: 'By', type: 'string', default: '' }, { name: 'earlier', label: 'Issue an earlier specification by choice', type: 'boolean', default: false }] };
const TWINS = 'Derive Specification: Flight 1: records 1, 2 are all named 101X+; Channels of one name are not averaged into one.';
const specOf = (name: string) => ({ name, kind: 'specification', groups: [] });

describe('what the service says of a step', () => {
	const stepsTable = (...rows: string[][]) => table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note', 'Recorded by hand', 'Again', 'Not again'], ...rows);

	it('gives its facts in words, whether it was recorded by hand, and why it cannot be done again', () => {
		const read = readStages([
			stepsTable(['1', 'Combine', 'Derive', DERIVE, 'A', 'B', '', '', DERIVE, ''], ['2', 'Shape', 'Look', 'Look', 'B', 'C', '', 'Yes', '', 'It was recorded by hand, and the package has no operation called "Look"']),
			table(['Step', 'Record', 'Fact', 'Shown'], ['1', 'B', 'Ends held', 'Held flat from 24 to 20 Hz'], ['1', 'B', 'Channels pooled', 'Records of 3 channels pooled'], ['2', 'C', 'Order of margin and floor', 'The margin, then the floor'])
		]);
		expect(read.steps.map((s) => s.facts.map((f) => f.said))).toEqual([['Held flat from 24 to 20 Hz', 'Records of 3 channels pooled'], ['The margin, then the floor']]);
		expect(read.steps.map((s) => [s.byHand, s.again])).toEqual([[false, DERIVE], [true, '']]);
		expect(read.steps[1].notAgain).toContain('no operation called');
	});

	it('lists every step of a finding, by its own column', () => {
		const [found] = readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it', 'Step', 'Steps'], ['Combine', 'Blocks issue', 'Two sources differ', 'Look at them', '2', '2, 5, 7'])]);
		expect(found.steps).toEqual(['2', '5', '7']);
	});

	it('reads what a stale step rests on, each with the step that replaced it', () => {
		expect(staleOf({ finding: STALE })).toEqual({ step: '3', rests: [{ on: 'Limit', by: '4', now: 'Limit (2)' }, { on: 'Track', by: '5', now: 'Track' }] });
		expect(staleOf({ finding: 'Step 3 rests on what has changed' })).toBeNull();
	});

	it('reads what was replaced where no step is named, and nothing of what was taken out', () => {
		const said = 'Step 4 is stale: it rests on Track (0a1b2c3d), whose step was taken out and on Ascent CPSDs (01a2b3c4), which was replaced with Ascent CPSDs (2) (4d5e6f70)';
		expect(staleOf({ finding: said })).toEqual({ step: '4', rests: [{ on: 'Ascent CPSDs', by: '', now: 'Ascent CPSDs (2)' }] });
	});

	it('marks a replayed step by a shape before its words, a step recorded by hand by neither a tick nor a cross', () => {
		const [marked] = replayMarked([table(['Step', 'Result', 'Why'], ['1', 'Identical', ''], ['2', 'Differs', ''], ['3', 'Recorded by hand: not replayed', ''], ['4', 'Not run', ''])]) as unknown as { rows: string[][] }[];
		expect(marked.rows.map((r) => r[1])).toEqual(['✓\u00a0Identical', '✗\u00a0Differs', '◇\u00a0Recorded by hand: not replayed', '–\u00a0Not run']);
	});
});

describe('which specification is the last', () => {
	const step = (number: string, operation: string, read: string, made: string) => ({ number, operation, read, made, reads: names(read), makes: names(made) }) as Step;
	const is = (name: string) => name.startsWith('Spec');

	it('is the one nothing was made from, however many steps lie between', () => {
		const made = products([step('1', 'limit', 'Flight', 'Spec A'), step('2', 'plot', 'Spec A', 'Curve'), step('3', 'shape', 'Curve', 'Spec B')], is);
		expect(made.map((p) => [p.name, p.after.map((o) => o.name)])).toEqual([['Spec A', ['Spec B']], ['Spec B', []]]);
	});

	it('is the one made again in place of another, and two that do not meet are both last', () => {
		const again = products([step('1', 'limit', 'Flight', 'Spec A'), step('2', 'limit', 'Flight', 'Spec A2')], is);
		expect(again[0].after).toEqual([{ name: 'Spec A2', step: '2' }]);
		const two = products([step('1', 'limit', 'Flight', 'Spec X'), step('2', 'limit', 'Other', 'Spec Y')], is);
		expect(two.every((p) => !p.after.length)).toBe(true);
	});

	it('is not one taken out and made again the same after what was made of it, and is where that is stale', () => {
		const steps = [step('1', 'limit', 'Flight', 'Limit'), step('2', 'margin', 'Spec A', 'Spec B'), step('3', 'shape', 'Limit', 'Spec A')];
		const ends = (stale?: Set<string>) => products(steps, is, stale).filter((p) => !p.after.length).map((p) => p.name);
		expect(ends()).toEqual(['Spec B']);
		expect(ends(new Set(['2']))).toEqual(['Spec B', 'Spec A']);
	});
});

describe('the path from what stops an issue to what clears it', () => {
	it('says which specification is issued, and offers the choice of an earlier one only where one is picked', async () => {
		const rows = [table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Derive', DERIVE, 'Flight 1', 'Spec', ''], ['2', 'Combine', 'Scale', SCALE, 'Spec', 'Spec 2', ''])];
		const { app, s } = await make(project(...FULL, specOf('Spec'), specOf('Spec 2'), record('Record')), undefined, [STAGES[0], ...rows]);
		app.catalog = { operations: [...ops, ISSUE] } as never;
		s.openOp(ISSUE.id);
		expect(s.willIssue?.picked).toMatchObject({ name: 'Spec 2', after: [] });
		expect(s.formParams.map((p) => p.name)).not.toContain('earlier');
		s.values.specification = 'Spec';
		expect(s.willIssue?.picked?.after).toEqual([{ name: 'Spec 2', step: '2' }]);
		expect(s.formParams.map((p) => p.name)).toContain('earlier');
	});

	it('makes the order of a margin and a floor a required choice once no document gives it, until the form is changed', async () => {
		const FLOOR = { id: 'project.workmanship_floor', title: 'Workmanship Floor', params: [enumOf('specification', 'objects:specification'), { name: 'floor', label: 'Floor', type: 'string', default: '' }, { name: 'order', label: 'Order of margin and floor', type: 'enum', default: '', options: [{ value: '', label: 'As the margin has it' }, { value: 'margin_first', label: 'Margin first' }, { value: 'floor_first', label: 'Floor first' }] }] };
		let refuse = true;
		const { app, s, runs } = await make(project(...FULL, specOf('Spec'), record('Record')), () => {
			if (refuse) throw new Error('state the order of margin and floor: no document read here gives one for SMC-S-016 with an own floor.');
			return { views: [] };
		});
		app.catalog = { operations: [...ops, FLOOR] } as never;
		s.openOp(FLOOR.id);
		s.values.specification = 'Spec';
		expect(s.errors).toEqual({});
		await s.run();
		expect(s.errors.order).toBe('Choose one of the options.');
		expect(s.notes.order).toMatchObject({ lead: 'Required.' });
		expect(s.formParams.find((p) => p.name === 'order')?.options?.map((o) => o.value)).toEqual(['margin_first', 'floor_first']);
		await s.run();
		expect(runs).toHaveLength(1);
		refuse = false;
		s.values.order = 'floor_first';
		await s.run();
		expect(runs[1].params).toMatchObject({ order: 'floor_first' });
		s.values.order = '';
		s.values.floor = 'another';
		expect(s.errors).toEqual({});
	});

	it('does a stale step again on what replaced what it read', async () => {
		const { s } = await make(project(...FULL, psd('Limit (2)'), record('Record')), undefined, [
			STAGES[0],
			table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['3', 'Combine', 'Derive', DERIVE, 'Limit', 'Spec', ''], ['4', 'Combine', 'Derive', DERIVE, 'Flight 1', 'Limit (2)', '']),
			table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name', 'Param'], ['3', 'Source', 'Limit', 'PERSON', '', 'source'], ['3', 'Coverage', '0.9', 'PERSON', '', 'coverage'])
		]);
		const [found] = readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it', 'Step', 'Steps'], ['Combine', 'Blocks issue', STALE.split(' and on')[0], 'Do step 3 again from Limit (2)', '3', '3, 4'])]);
		s.doAgain(found, '3');
		expect(s.opId).toBe(DERIVE);
		expect(s.replaced).toEqual([['Limit', 'Limit (2)']]);
		expect(s.values.coverage).toBe(0.9);
	});

	it('runs a step recorded by hand by Add Step, with the values it says', async () => {
		const add = { id: 'project.add_derivation_step', title: 'Add Step', summary: '', workspace: 'specify', outputs: ['table'], params: [...['operation', 'params', 'chosen', 'reads', 'produced'].map((name) => ({ name, label: name, type: 'string', default: '' })), { name: 'run', label: 'Run it now', type: 'boolean', default: false }, INSIDE] };
		const { app, s } = await make(project(...FULL, record('Record')), undefined, [
			STAGES[0],
			table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note', 'Recorded by hand', 'Again', 'Not again'], ['1', 'Combine', 'Bands', 'project.octave', 'Flight 1', 'Banded', '', 'Yes', add.id, '']),
			table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name', 'Param'], ['1', 'Per octave', '6', 'PERSON', '', 'fraction'])
		]);
		app.catalog = { operations: [...ops, add] } as never;
		s.doAgain(s.allFindings.find((f) => f.step === '1')!, '1');
		expect(s.opId).toBe(add.id);
		expect(s.values).toMatchObject({ operation: 'project.octave', params: '{"fraction":6}', reads: 'Flight 1', produced: '', run: true });
		expect(s.byHand).toContain('Run it now');
	});

	it('leads from two channels of one name to the rename of one, and back to the form as it was', async () => {
		expect(sameNamed(TWINS)).toEqual({ object: 'Flight 1', records: ['1', '2'], dof: '101X+' });
		const { app, s, runs } = await make(project(...FULL, record('Record')), (sent) => {
			if (sent.op === DERIVE) throw new Error(TWINS);
			return { views: [] };
		});
		app.catalog = { operations: [...ops, RENAME] } as never;
		s.pickStage(1);
		s.values.coverage = 0.8;
		await s.run();
		expect(s.toRename).toMatchObject({ object: 'Flight 1', records: ['1', '2'] });
		s.openRename('Flight 1', '2', '101X+');
		expect(s.values).toMatchObject({ source: 'Flight 1', source_records: '2', old: '101X+' });
		expect(s.leftFor).toBe('Derive Specification');
		s.values.new = '101Y+';
		await s.run();
		expect(runs.at(-1)).toMatchObject({ op: RENAME.id, params: { source: 'Flight 1', source_records: '2', new: '101Y+' } });
		expect([s.opId, s.values.coverage]).toEqual([DERIVE, 0.8]);
		expect(s.renamed).toContain('Record 2 of Flight 1 is now 101Y+.');
	});

	it('renames the source a refused product was made from, and says to do its step again', async () => {
		const { app, s } = await make(project(...FULL, psd('Flight 1 Screened'), record('Record')), undefined, [STAGES[0], table(['Object', 'Of', 'Class', 'Step'], ['Flight 1', 'Flight 1', 'field', ''], ['Flight 1 Screened', 'Flight 1', 'field', '1']), STAGES[3]]);
		app.catalog = { operations: [...ops, RENAME] } as never;
		s.pickStage(1);
		s.openRename('Flight 1 Screened', '2', '101X+');
		expect(s.values).toMatchObject({ source: 'Flight 1', source_records: '2' });
		s.values.new = '101Y+';
		await s.run();
		expect(s.renamed).toBe('Record 2 of Flight 1 is now 101Y+. Flight 1 Screened was made from it under the old name: do step 1 again, and then Derive Specification.');
	});

	it('makes the sheet of one specification alone and opens it in Report, or says why not', async () => {
		const { app, s } = await make(project(...FULL, record('Record', 'A')));
		const generate = vi.spyOn(app.report, 'generate').mockResolvedValue();
		await s.makeSheet('Spec 2');
		expect(generate).toHaveBeenCalledWith('specify_sheet', 'Spec 2');
		expect(app.workspace).toBe('report');
		app.workspace = 'specify';
		app.report.error = 'Spec was changed since it was issued';
		await s.makeSheet('Spec');
		expect(s.sheetError).toContain('changed since');
		expect(app.workspace).toBe('specify');
	});
});

describe('the open findings and the plan as the service says them', () => {
	it('say how much each finding matters, what clears it and what it takes', () => {
		const found = readFindings(FINDINGS);
		// told apart by the service's own id where it gives one, and by where they were found where it does not
		const given = readFindings([{ ...FINDINGS.find((v) => v.view === 'table')!, columns: ['Stage', 'Matters', 'Finding', 'What clears it', 'Id'], rows: [['Screen', 'Note', 'Same', '', 'a1'], ['Screen', 'Note', 'Same', '', 'b2']] } as View]);
		expect(given.map((each) => each.id)).toEqual(['a1', 'b2']);
		expect(new Set(found.map((each) => each.id)).size).toBe(found.length);
		expect(found.map((f) => [f.matters, f.accepts])).toEqual([['Blocks issue', true], ['Blocks issue', true], ['Note', false]]);
		expect(found[0]).toMatchObject({ effect: 'It raises the level.', action: 'Mask it.', record: 'Flight 1 Screened', number: '2', actions: ['Mask', 'Leave'] });
	});

	it('names every step of a finding that is of several, the first by its number and the others by what clears it', () => {
		const columns = ['Stage', 'Matters', 'Finding', 'What clears it', 'Step', 'Id', 'Shown'];
		const [many, two, one] = readFindings([table(columns, ['Combine', 'Blocks issue', 'Low 0.4', 'Hold the ends or do steps 3, 4 and 12 again, or accept it as it is', '3', 'a', 'Low 0.4 dB'], ['Combine', 'Note', 'Two', 'Do steps 3 and 4 again', '3', 'c', 'Two'], ['Combine', 'Note', 'Few', 'Do step 3 again', '3', 'b', 'Few'])]);
		expect([many.steps, two.steps, one.steps]).toEqual([['3', '4', '12'], ['3', '4'], ['3']]);
		expect(clears(many)).toBe('Hold the ends or do each of these steps again, or accept it as it is');
		expect(clears({ ...one, action: 'Do step 2 again from Run 2 Screened, or accept it as it is' }, false)).toBe('Do step 2 again from Run 2 Screened');
		expect(clears(two)).toBe('Do each of these steps again');
		expect(clears(one)).toBe('Do step 3 again');
		expect([many.finding, many.said]).toEqual(['Low 0.4', 'Low 0.4 dB']);
	});

	it('give every event its status and each revision whether it is superseded', () => {
		const plan = readPlan(PLAN);
		expect(plan.map((p) => [p.event, p.status, p.needs])).toEqual([['Cruise', 'Spec issued as revision B', ''], ['Landing', 'Not started', 'it has no sources']]);
		expect(plan[0].issued).toEqual([{ specification: 'Spec', revision: 'A', now: 'Superseded by revision B', object: 'Spec' }, { specification: 'Spec', revision: 'B', now: 'As issued', object: 'Spec 2' }]);
		expect(plan[1].issued).toEqual([]);
	});
});

describe('what a form sends', () => {
	const params = [
		{ name: 'a', type: 'number', default: 1 },
		{ name: 'b', type: 'number', default: 2 },
		{ name: 'required', type: 'string' },
		{ name: 'where', type: 'string', default: '' },
		{ name: 'gone', type: 'enum', default: 'x' }
	] as unknown as ParamDescriptor[];
	it('is what was changed, what was filled in, what has no default, and a default the form could not show', () => {
		const opened = { a: 1, b: 2, required: 'r', where: 'Record', gone: 'y' };
		expect(sentParams(params, opened, { ...opened, b: 3 }, new Set(['where']))).toEqual({ b: 3, required: 'r', where: 'Record', gone: 'y' });
	});
});

describe('what the program chose and nobody touched', () => {
	const last = (runs: Sent[]) => (runs.at(-1) as Sent & { preselected?: string[] }).preselected;
	const open = async (id: string) => {
		const made = await make(project(...FULL, specOf('Spec'), specOf('Spec 2'), record('Record')));
		made.s.openOp(id);
		return made;
	};

	it('is said with every run and preview, and not of a value a person set', async () => {
		const { s, runs } = await open(SCALE);
		await s.run(true);
		expect(last(runs)).toEqual(['specification']);
		s.values = { ...s.values, specification: 'Spec 2' };
		await s.run(true);
		expect(runs[1]).not.toHaveProperty('preselected');
	});

	it('is a person\'s once worked in, though it was changed back or is the default itself', async () => {
		const { s, runs } = await open(SCALE);
		s.edit('specification');
		s.edit('decibels');
		expect(s.notes.specification).toBeUndefined();
		await s.run(true);
		expect([runs[0].params, last(runs)]).toEqual([{ specification: 'Spec', decibels: 3 }, undefined]);
	});

	it('stays the program\'s through an Apply and the reading after it, and a person\'s stays a person\'s', async () => {
		const { s, runs } = await open(DERIVE);
		s.pickStage(1);
		await s.run();
		await s.refresh();
		await s.run();
		expect(runs.map((_, k) => last(runs.slice(0, k + 1)))).toEqual([['source', 'more'], ['source', 'more']]);
		s.togglePicked('Model');
		s.togglePicked('Model');
		await s.refresh();
		await s.run();
		expect([runs[2].params.more, last(runs)], 'ticked and cleared again').toEqual(['Flight 2', undefined]);
	});

	it('is a person\'s when a suggestion is used', async () => {
		const { s, runs } = await open(DERIVE);
		await s.suggest();
		s.take();
		expect(s.values.coverage).toBe(0.9);
		await s.run();
		expect(last(runs)).toEqual(['source', 'more']);
		// the value suggested is the one the program had put there: pressing it makes it theirs
		s.openOp(SCALE);
		s.offers = [{ name: 'specification', label: 'Specification', value: 'Spec', shown: 'Spec', now: 'Spec', reason: '' }];
		s.take();
		await s.run(true);
		expect(last(runs)).toBeUndefined();
	});

	it('is what a finding filled in, until it is worked in, and what was typed in a form left and come back to is not', async () => {
		const { s, runs } = await open(DERIVE);
		s.openNamed({ operation: SCALE, label: 'Scale', stage: '', params: { specification: 'Spec 2', decibels: 5 } } as never);
		await s.run(true);
		expect(last(runs)).toEqual(['specification', 'decibels']);
		s.values.decibels = 6;
		s.edit('decibels');
		s.openOp(DERIVE);
		s.openOp(SCALE);
		await s.run(true);
		expect([runs[1].params.decibels, last(runs)]).toEqual([6, ['specification']]);
	});
});

describe('a refusal that names its field', () => {
	const BY = { name: 'combine_by', label: 'Records combined by', type: 'enum', default: '', required_when: 'the matrices are of more than one event', options: [{ value: '', label: 'Not chosen: records of one event are averaged' }, { value: 'annex', label: 'Time-weighted average' }] };
	const REFERENCE = { id: 'project.derive_reference_matrix', title: 'Derive Reference Matrix', params: [BY, { name: 'cross', label: 'Cross terms (choose one)', type: 'enum', options: [{ value: 'none', label: 'None' }, { value: 'constant', label: 'Constant' }] }, { name: 'coherence', label: 'Coherence', type: 'string', default: '' }] };
	async function open(detail: Record<string, unknown>, refuses = () => true) {
		const made = await make(project(...FULL), () => (refuses() ? Promise.reject(new RequestError('refused', 'these matrices are of 2 events: say how they are combined', 'op.run', undefined, detail)) : { views: [] }));
		made.app.catalog = { operations: [...ops, REFERENCE] } as never;
		made.s.openOp(REFERENCE.id, {});
		return made;
	}

	it('says it there, until that field changes, and does not stop the same values from being run again', async () => {
		let refuses = true;
		const { s, runs } = await open({ param: 'combine_by' }, () => refuses);
		expect(s.refusals).toEqual({});
		s.values.cross = 'none';
		expect(s.errors, 'a choice left open is no error before it is run').toEqual({});
		await s.run();
		expect(s.refusals).toEqual({ combine_by: 'These matrices are of 2 events: say how they are combined.' });
		expect(s.refusedAt).toBe('Nothing was run. Put right first: Records combined by.');
		s.values.cross = 'constant';
		expect(Object.keys(s.refusals), 'another field changed leaves this one to put right').toEqual(['combine_by']);
		s.values.combine_by = 'annex';
		expect([s.refusals, s.refusedAt], 'it was put right: nothing more is said of it').toEqual([{}, '']);
		s.values.combine_by = '';
		refuses = false;
		const sent = runs.length;
		await s.run();
		expect(runs).toHaveLength(sent + 1);
		expect(s.refusals).toEqual({});
	});

	it('does not say that two fields left blank do not go together', () => {
		const at = [{ name: 'b', label: 'Exponent', type: 'number' }, { name: 'q', label: 'Q', type: 'number' }] as never;
		const said = refusedFields({ params: ['b', 'q'] }, at, 'Give the exponent and Q.', { b: null, q: null });
		expect(said.b).toBe('Give the exponent and Q.');
		expect(said.q).toBe('This is blank too. The reason it is needed is under Exponent.');
	});

	it('points the other fields named to the first, and leaves out what the form does not show', async () => {
		const { s } = await open({ params: ['cross', 'coherence', 'elsewhere'] });
		s.values.cross = 'none';
		await s.run();
		expect(s.refusals).toEqual({ cross: 'These matrices are of 2 events: say how they are combined.', coherence: 'This and Cross terms do not go together. The reason is under Cross terms.' });
	});

	it('is said beside the buttons alone where it names no field', async () => {
		const { s } = await open({ param: 'elsewhere' });
		s.values.cross = 'none';
		await s.run();
		expect([s.refusals, s.refusedAt, s.runError]).toEqual([{}, null, 'these matrices are of 2 events: say how they are combined']);
	});
});

describe('a count of breakpoints', () => {
	const count = { name: 'max_breakpoints', label: 'Breakpoints, at most', type: 'integer', min: 2 };
	const KEPT = { id: 'project.shape_profile', title: 'Shape Profile', previews: true, params: [enumOf('limit', 'objects:specification'), { ...count, default: null, blank_ok: true, required_when: 'the profile is kept' }] };
	const FIELD = { id: 'project.field_limit', title: 'Field Limit', previews: true, params: [enumOf('limit', 'objects:specification'), { ...count, default: 12 }] };
	async function open(op: { id: string }) {
		const made = await make(project(...FULL, specOf('Spec'), record('Record')));
		made.app.catalog = { operations: [...ops, op] } as never;
		made.s.openOp(op.id, { limit: 'Spec' });
		return made;
	}

	it('is blank in every form, whatever default a service gives it, and is sent only when typed', async () => {
		const { s, runs } = await open(FIELD);
		expect(s.values.max_breakpoints).toBeUndefined();
		await s.run(true);
		expect(runs[0].params).toEqual({ limit: 'Spec' });
		s.values.max_breakpoints = 12;
		await s.run(true);
		expect(runs[1].params).toEqual({ limit: 'Spec', max_breakpoints: 12 });
	});

	it('lists what each costs, and says in the table what to state for the damage it adds', async () => {
		const op = { ...KEPT, params: [...KEPT.params, { name: 'damage_b', label: 'b', type: 'number', blank_ok: true }, { name: 'damage_q', label: 'Q', type: 'number', blank_ok: true }] };
		const { app, s } = await make(project(...FULL, specOf('Spec')), () => ({ views: [table(['Used', 'Area added [dB]'], ['4', '1.20'])] }));
		app.catalog = { operations: [...ops, op] } as never;
		s.openOp(op.id, { limit: 'Spec' });
		await s.run(true);
		expect((s.result?.views[0] as unknown as { columns: string[] }).columns[2]).toBe('Damage added: state exponent b and Q');
	});

	it('left blank is previewed, and asked for at its field before the profile is kept', async () => {
		const { s, runs } = await open(KEPT);
		await s.run();
		expect(runs).toEqual([]);
		expect(s.errors.max_breakpoints).toBe('Say how many to keep it. Preview with this blank lists what each count costs.');
		expect(s.stopped).toContain('Breakpoints, at most');
		await s.run(true);
		expect(runs).toHaveLength(1);
		expect(s.errors).toEqual({});
	});

	it('has its list asked for again when a choice of the form changes, and says it is old when a value does', async () => {
		const op = { ...KEPT, params: [...KEPT.params, { name: 'shape', label: 'Shape', type: 'enum', default: 'log', options: [{ value: 'log', label: 'Log' }, { value: 'step', label: 'Steps' }] }, { name: 'floor_db', label: 'Floor', type: 'number', default: 1 }] };
		const { s, runs } = await open(op);
		await s.run(true);
		expect(s.listOld).toBeNull();
		s.values.max_breakpoints = 6;
		expect(s.listOld, 'the count is what the list is read for').toBeNull();
		s.values.floor_db = 2;
		expect(s.listOld).toEqual({ asks: false });
		await s.listAgain();
		expect(runs).toHaveLength(1);
		s.values.shape = 'step';
		expect(s.listOld).toEqual({ asks: true });
		await s.listAgain();
		expect(runs[1].params).toMatchObject({ shape: 'step', floor_db: 2 });
		expect(s.listOld).toBeNull();
	});

	it('says of any preview left on show that a value was changed since', async () => {
		const op = { ...KEPT, params: [{ name: 'floor_db', label: 'Floor', type: 'number', default: 1 }] };
		const { s } = await open(op);
		await s.run(true);
		expect(s.listOld).toBeNull();
		s.values.floor_db = 2;
		expect(s.listOld).toEqual({ asks: false });
		s.values.floor_db = 1;
		expect(s.listOld).toBeNull();
	});

	it('is asked for once for a choice the service refuses, and not over and over', async () => {
		let refuses = false;
		const op = { ...KEPT, params: [...KEPT.params, { name: 'shape', label: 'Shape', type: 'enum', default: 'log', options: [{ value: 'log', label: 'Log' }, { value: 'step', label: 'Steps' }] }] };
		const { app, s, runs } = await make(project(...FULL, specOf('Spec')), () => {
			if (refuses) throw new RequestError('refused', 'no such shape here', 'op.run');
			return { views: [] };
		});
		app.catalog = { operations: [...ops, op] } as never;
		s.openOp(op.id, { limit: 'Spec' });
		await s.run(true);
		refuses = true;
		s.values.shape = 'step';
		await s.listAgain();
		await s.listAgain();
		expect(runs).toHaveLength(2);
		expect(s.listOld).toEqual({ asks: true });
	});
});

describe('from one form or derivation to another', () => {
	it('takes what was typed to the form a suggestion points to', async () => {
		const { app, s, runs } = await make(project(...FULL, specOf('Spec'), specOf('Spec 2'), record('Record')));
		const NEXT = { id: 'project.next', title: 'Next', previews: true, params: [enumOf('specification', 'objects:specification'), { name: 'decibels', label: 'dB', type: 'number', default: 0 }, { name: 'own', label: 'Own', type: 'string', default: '' }] };
		app.catalog = { operations: [...ops, NEXT] } as never;
		s.openOp(SCALE);
		s.values.decibels = 7;
		s.edit('decibels');
		s.offersSee = NEXT.id;
		s.openSeen();
		expect([s.opId, s.values]).toEqual([NEXT.id, { specification: 'Spec', decibels: 7, own: '' }]);
		await s.run(true);
		expect((runs[0] as unknown as { preselected: string[] }).preselected, 'what the program chose there it still chose').toEqual(['specification']);
	});

	it('drops the last answer with the project it was of', async () => {
		const { app, s } = await make(project(...FULL, record('Record')));
		s.result = { title: 'Start Derivation', views: [] };
		await s.refresh();
		expect(s.result?.title).toBe('Start Derivation');
		app.project.summary = project();
		await s.refresh();
		expect(s.result).toBeNull();
	});

	it('lands on the stage of the first thing that stops the derivation gone to', async () => {
		const { s } = await make(project(...FULL, record('Record'), record('Record 2')));
		s.pickStage(2);
		s.openDerivation('Record');
		await s.refresh();
		expect([s.record?.name, s.stages[s.stage].name]).toEqual(['Record', 'Sources']);
	});

	it('picks several channels to write tones at, and one where one is read', async () => {
		const DOF = { name: 'dof', label: 'Written at DOF', type: 'string', default: '' };
		const forms = ['project.lift_tones', 'project.read_one'].map((id) => ({ id, title: id, params: [enumOf('source', 'objects:time_history'), DOF] }));
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, ...forms] } as never;
		(s as unknown as { listed: unknown }).listed = { 'Flight 1': [{ number: 1, dof: '1Z+', label: '1' }, { number: 2, dof: '2X+', label: '2' }] };
		const many = forms.map((form) => (s.openOp(form.id, { source: 'Flight 1' }), [s.choices.dof?.many, s.choices.dof?.options.length]));
		expect(many).toEqual([[true, 2], [false, 2]]);
	});

	it('offers the time histories of the event where records are listed by name', async () => {
		const SEVERAL = { id: 'project.several', title: 'Several', params: [{ name: 'records', label: 'Records, one to a line', type: 'string', multiline: true }] };
		const histories = ['Flight 1', 'Flight 2'].map((name) => ({ name, kind: 'time_history', groups: [] }));
		const { app, s } = await make(project(life, ...histories, psd('Model'), record('Record')));
		app.catalog = { operations: [SEVERAL] } as never;
		s.openOp(SEVERAL.id);
		expect(s.choices.records.options.map((o) => o.value)).toEqual(['Flight 1', 'Flight 2']);
	});
});

describe('a component in the Specify workspace', () => {
	const history = (name: string) => ({ name, kind: 'time_history', records: 3, groups: [] });
	const matrix = (name: string) => ({ ...psd(name), records: 9 });
	const RECORDS = { name: 'records', label: 'Field records', type: 'string', multiline: true, default: '' };
	const form = (id: string, ...params: unknown[]) => ({ id: `project.${id}`, title: id, params });
	const became = (...rows: string[][]) => STAGES.map((view) => ((view as { columns: string[] }).columns[1] === 'Of' ? table(['Object', 'Of', 'Class', 'Step'], ...rows) : view));

	it('offers the matrices of the field to hold a map against, with no time history and no run of the lab', async () => {
		const forms = ['make_component_map', 'check_component_map'].map((id) => form(id, RECORDS));
		const { app, s } = await make(project(life, history('Flight 1'), history('Flight 2'), matrix('Field CPSDs'), matrix('Lab CPSDs'), psd('Model'), record('Record')), undefined, became(['Field CPSDs', 'Flight 1', 'field', '1'], ['Lab CPSDs', 'Flight 2', 'lab', '1']));
		app.catalog = { operations: [...ops, ...forms] } as never;
		for (const each of forms) {
			s.openOp(each.id);
			expect(s.choices.records).toMatchObject({ heading: 'Field matrices of the event', options: [{ value: 'Field CPSDs' }] });
		}
	});

	it('puts the bands a preview suggests in the form of a map, one route a band, to be changed there', async () => {
		const MAP = form('make_component_map', { name: 'bands', label: 'Route of each band', type: 'string', multiline: true, default: '' });
		const { app, s } = await make(project(life, matrix('Field CPSDs'), record('Record')));
		app.catalog = { operations: [...ops, MAP] } as never;
		s.openOp(MAP.id);
		expect(s.bandsShown).toBe('');
		expect(s.notes.bands).toMatchObject({ text: expect.stringMatching(/^Preview with this blank/) });
		// two routes as good as each other in one band: the first is the one suggested
		s.result = { title: 'Make Map, preview', views: [table(['Band', 'Route', 'Why', 'As Typed'], ['Up to 60 Hz', 'A rigid-body map', 'It is stiff there', '0-60: rigid'], ['60 to 400 Hz', 'A modal map', 'It has shapes', '60-400: modal'], ['60 to 400 Hz', 'A measured map', 'As good', '60-400: measured'])] };
		expect(s.bandsShown).toBe('0-60: rigid\n60-400: modal');
		s.takeBands();
		expect(s.values.bands).toBe('0-60: rigid\n60-400: modal');
		expect(s.notes.bands).toMatchObject({ lead: 'Suggested.' });
		s.values.bands = '0-60: rigid';
		expect(s.notes.bands).toBeUndefined();
	});

	it('offers no time history where records are asked for by their numbers', async () => {
		const DAMAGE = form('damage_test', { ...RECORDS, label: 'Their record numbers, a line each' });
		const { app, s } = await make(project(life, history('Flight 1'), record('Record')));
		app.catalog = { operations: [...ops, DAMAGE] } as never;
		s.openOp(DAMAGE.id);
		expect(s.choices.records).toBeUndefined();
	});

	it('maps a time history of any number of records, and no spectrum without its cross terms', async () => {
		const APPLY = form('map_to_component', enumOf('source', 'objects:psd|time_history', { label: 'Field matrix or time history, at the gauges' }), { name: 'more', label: 'And these', type: 'string', default: '' });
		const { app, s } = await make(project(life, history('Flight 1'), matrix('Flight 2'), { ...psd('Model'), records: 3 }, record('Record')));
		app.catalog = { operations: [...ops, APPLY] } as never;
		s.openOp(APPLY.id);
		expect(s.readable.map((each) => each.object)).toEqual(['Flight 1', 'Flight 2']);
		expect(s.readsHistories).toBe(true);
	});

	it('says what stood of a source of the event, and lists no other object', async () => {
		const STOOD = form('state_stood', enumOf('source', 'objects:psd'));
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, STOOD] } as never;
		s.openOp(STOOD.id);
		expect(s.formParams[0].options?.map((o) => o.value)).toEqual(['Flight 1', 'Flight 2', 'Model']);
	});

	it('stays on what is said of the component at Sources, and goes to Combine once its records are mapped', async () => {
		const DECLARE = form('declare_component', { name: 'name', label: 'Name', type: 'string', default: '' });
		const MAPPED = form('derive_for_component', ENVIRONMENT);
		const stages = STAGES.map((view, i) => (i ? view : table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'Done', '', 'project.add_environment_source, project.declare_component, project.derive_for_component', ''], ['Combine', 'Not started', '', `${DERIVE}, project.derive_single_axis`, ''])));
		const before = [...FULL, record('Record')];
		const { app, s } = await make(project(...before), (sent) => ({ views: [], project: project(...before, sent.op === MAPPED.id ? { ...life, name: 'Life at Box' } : { name: 'Box', kind: 'component', groups: [] }) }), stages);
		app.catalog = { operations: [...ops, DECLARE, MAPPED] } as never;
		s.pickStage(0);
		s.openOp(DECLARE.id, { name: 'Box' });
		await s.run();
		expect([s.runError, s.opId]).toEqual([null, DECLARE.id]);
		s.openOp(MAPPED.id);
		await s.run();
		expect([s.runError, s.environment?.name, s.stages[s.stage].name]).toEqual([null, 'Life at Box', 'Combine']);
	});
});

describe('the Specify workspace', () => {
	it('sends a derivation only the values a person changed, on the sources measured', async () => {
		// `test_environment_ops.py` runs these params and reads who chose each off the record
		const { s, runs } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		expect(s.op?.id).toBe(DERIVE);
		expect(s.formParams.map((p) => p.name)).toEqual(['coverage', 'margin_db']);
		expect(s.picked).toEqual(['Flight 1', 'Flight 2']);
		s.values.margin_db = 6;
		await s.run();
		expect(runs).toEqual([{ op: DERIVE, params: { source: 'Flight 1', more: 'Flight 2', margin_db: 6, derivation: 'Record' }, preselected: ['source', 'more'], ask_replace: true, derivation: { built_for: 'Record', open: 'Record' } }]);
	});

	it('reads what the last step made of each source, and offers the rest', async () => {
		const worked = [...STAGES.filter((v) => !(v as unknown as { columns: string[] }).columns.includes('Of')), table(['Object', 'Of', 'Class', 'Step'], ['Flight 1', 'Flight 1', 'field', ''], ['Flight 2', 'Flight 2', 'lab', ''], ['Model', 'Model', 'model', ''], ['One Screened', 'Flight 1', 'field', '1'], ['One A', 'Flight 1', 'field', '2'], ['One B', 'Flight 1', 'field', '2'], ['Model A', 'Model', 'model', '2'])];
		const { s, runs } = await make(project(...FULL, psd('One Screened'), psd('One A'), psd('One B'), psd('Model A'), record('Record')), undefined, worked);
		s.pickStage(1);
		expect(s.picked).toEqual(['Flight 2', 'One A', 'One B']);
		expect(s.readable.map((r) => [r.object, r.class])).toContainEqual(['Model A', 'model']);
		await s.run();
		expect(runs[0].params).toMatchObject({ source: 'Flight 2', more: 'One A\nOne B' });
	});

	it('opens past Combine on what the last step made, and on a source where a record is read', async () => {
		const { app, s } = await make(project(...FULL, psd('Spec'), record('Record')));
		const at = (options_from: string) => {
			app.catalog = { operations: [...ops, { id: 'project.late', title: 'Late', params: [enumOf('source', options_from), enumOf('limit', 'objects:psd')] }] } as never;
			s.stage = 2;
			s.openOp('project.late');
			return [s.values.source, s.values.limit];
		};
		expect(at('objects:psd|specification')).toEqual(['Spec', 'Spec']);
		expect(at('objects:psd|time_history')).toEqual(['Flight 1', 'Spec']);
	});

	it('does not fill the event a number asks for with the name of the event it is at', async () => {
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, { id: 'project.replicate', title: 'Replicate', params: [{ name: 'event', label: 'Event', type: 'integer', default: 1 }] }] } as never;
		s.openOp('project.replicate');
		expect(s.values.event).toBe(1);
		expect(s.formParams.map((p) => p.name)).toEqual(['event']);
	});

	it('leaves every other workspace sending every field', async () => {
		const { app, runs } = await make(project(...FULL, record('Record')));
		app.analyze.selectOp(DERIVE);
		await app.analyze.run();
		expect(Object.keys(runs[0].params).sort()).toEqual(['coverage', 'derivation', 'margin_db', 'more', 'more_records', 'source']);
	});

	it('keeps a changed value, and still sends only it, when the project changes under the form', async () => {
		const { s, runs } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		s.values.margin_db = 6;
		s.togglePicked('Model');
		await s.refresh();
		await s.run();
		expect(runs[0].params).toEqual({ source: 'Flight 1', more: 'Flight 2\nModel', margin_db: 6, derivation: 'Record' });
	});

	it('says when an operation will not be recorded: with no derivation, or an issued one', async () => {
		const none = await make(project(...FULL));
		none.s.pickStage(1);
		expect(none.s.unrecorded).toContain('No derivation is started');
		const issued = await make(project(...FULL, record('Record', 'A')));
		issued.s.pickStage(1);
		expect(issued.s.unrecorded).toContain('takes no more steps');
		await issued.s.run();
		expect(issued.runs[0].params).not.toHaveProperty('derivation');
		const open = await make(project(...FULL, record('Record', 'A'), record('Next')));
		open.s.pickStage(1);
		expect(open.s.unrecorded).toBeNull();
	});

	it('opens on what is missing, and asks for a class and a kind rather than choosing one', async () => {
		const empty = await make(project());
		expect(empty.s.op?.id).toBe('project.new_environment');
		const { s, runs } = await make(project(...FULL));
		expect(s.op?.id).toBe('project.start_derivation');
		s.openAtSources('project.add_environment_source');
		expect(s.values).toMatchObject({ source: '', source_class: '', environment: 'Life', event: 'Cruise' });
		await s.run();
		expect(runs).toEqual([]);
		expect(s.errors).toHaveProperty('source_class');
		s.openAtSources('project.add_environment_event');
		expect(s.formParams.map((p) => p.name)).toEqual(['event', 'kind', 'duration_s']);
		expect(s.values.kind).toBe('');
		s.pickEvent('Landing');
		await s.refresh();
		expect(s.op?.id).toBe('project.add_environment_source');
	});

	it('leaves the form of one project behind when another is opened', async () => {
		const { app, s } = await make(project());
		expect(s.op?.id).toBe('project.new_environment');
		app.project.summary = project(...FULL);
		await s.refresh();
		expect(s.op?.id).toBe('project.start_derivation');
	});

	it('goes on to what was just made', async () => {
		const { s } = await make(project(...FULL, record('Record')), () => ({ views: [], project: project(...FULL, record('Record'), record('Record 2')) }));
		s.openAtSources('project.start_derivation');
		await s.run();
		expect(s.record?.name).toBe('Record 2');
	});

	it('previews only what can be, without changing the project', async () => {
		const { s, runs } = await make(project(...FULL, { name: 'Spec', kind: 'specification', groups: [] }));
		s.pickStage(1);
		expect(s.canPreview).toBe(false);
		await s.run(true);
		expect(runs).toEqual([]);
		s.openOp(SCALE);
		expect(s.canPreview).toBe(true);
		expect(s.canSuggest).toBe(false);
		await s.run(true);
		expect(runs).toEqual([{ op: SCALE, params: { specification: 'Spec' }, preselected: ['specification'], preview: true }]);
	});

	it('settles a finding of a screened record by an action it takes', async () => {
		const { s, runs } = await make(project(...FULL, record('Record')));
		const [spikes] = s.findings;
		expect(s.actionsFor(spikes)).toEqual([{ value: 'mask', label: 'Mask' }, { value: 'keep', label: 'Leave' }]);
		await s.applyAction(spikes, 'mask');
		expect(runs).toEqual([{ op: 'project.apply_finding_action', params: { data: 'Flight 1 Screened', findings: '2', action: 'mask', derivation: 'Record' } }]);
	});

	it('draws the screen on show as an action left it, and no other result', async () => {
		const after = [{ view: 'table', title: 'Findings of Flight 1 Screened', columns: ['State'], rows: [['Chosen: Mask']] }];
		const { s } = await make(project(...FULL, record('Record')), () => ({ views: after, project: project(...FULL, record('Record')) }));
		s.result = { title: 'Reduce Data', views: [] };
		await s.applyAction(s.findings[0], 'mask');
		expect(s.result?.title).toBe('Reduce Data');
		await s.refresh();
		s.result = { title: 'Apply Action', views: [{ view: 'table', title: 'Findings', columns: ['State'], rows: [['A person chooses']] }] as never };
		await s.applyAction(s.findings[0], 'mask');
		expect(JSON.stringify(s.result?.views)).not.toContain('A person chooses');
		expect(s.result?.views).toEqual(after);
	});

	it('takes no second action on a finding until the list says what the first one left open', async () => {
		const after = project(...FULL, record('Record'));
		const { app, s, runs } = await make(project(...FULL, record('Record')), () => ({ views: [], project: after }));
		const [spikes] = s.findings;
		await s.applyAction(spikes, 'keep');
		// the project has changed and the list is still the one before it
		expect(app.project.summary).toEqual(after);
		expect(s.settling).toBe(true);
		await s.applyAction(spikes, 'keep');
		expect(runs).toHaveLength(1);
		await s.refresh();
		expect(s.settling).toBe(false);
		await s.applyAction(s.findings[0], 'keep');
		expect(runs).toHaveLength(2);
	});

	it('opens the step a finding is of to do it again', async () => {
		const { s } = await make(project(...FULL, record('Record')));
		expect(s.stepOf(s.allFindings[0])).toBeNull();
		s.doAgain(s.allFindings[1]);
		expect([s.stage, s.op?.id]).toEqual([1, DERIVE]);
	});

	describe('a step done again', () => {
		const LIMIT = 'project.limit';
		const limit = {
			id: LIMIT, title: 'Limit', summary: '', workspace: 'specify', outputs: ['table'],
			params: [
				enumOf('source', 'objects:psd'), { name: 'more', label: 'More', type: 'string', default: '' }, { name: 'more_records', label: 'More records', type: 'string', default: '' },
				{ name: 'low', label: 'From', type: 'number', default: 0, unit: 'Hz' }, { name: 'points', label: 'Breakpoints', type: 'integer', default: 12 },
				{ name: 'smooth', label: 'Smooth', type: 'boolean', default: false }, { name: 'floor', label: 'Floor', type: 'number', default: 1 },
				{ name: 'rule', label: 'Rule', type: 'enum', default: 'peak', options: [{ value: 'peak', label: 'Peak' }, { value: 'mean', label: 'Mean' }] },
				{ name: 'power', label: 'Power', type: 'number', default: 2, shown_with: ['rule', 'mean'] }, INSIDE
			]
		} as unknown as OperationDescriptor;
		const chose = (param: string, value: string, by: string, name = '') => ['1', param, value, by, name, param];
		const again = (...rows: string[][]) => [
			table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'Done', '', 'project.add_environment_source', '', ''], ['Combine', 'Needs a person', '', `${DERIVE}, ${LIMIT}`, '1', DERIVE]),
			table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Limit', LIMIT, 'Flight 2', 'Spec', '']),
			table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name', 'Param'], ...rows)
		];
		const ROWS = [chose('source', 'Flight 2', 'PERSON'), chose('more', 'Model', 'PERSON'), chose('more_records', '1-3', 'PERSON'), chose('low', '20.0', 'PERSON'), chose('points', '12', 'PERSON'), chose('smooth', 'true', 'AGENT', 'helper'), chose('floor', '4.0', 'DEFAULT'), chose('rule', 'peak', 'DEFAULT'), chose('power', '2.0', 'DEFAULT')];
		async function opened(rows = ROWS) {
			const made = await make(project(...FULL, record('Record')), undefined, again(...rows));
			made.app.catalog = { operations: [...ops, limit] } as never;
			made.s.doAgain(made.s.allFindings[1]);
			return made;
		}

		it('opens on exactly the values it recorded, on the sources it read', async () => {
			const { s } = await opened();
			expect(s.op?.id).toBe(LIMIT);
			expect(s.picked).toEqual(['Flight 2', 'Model']);
			expect(s.values).toMatchObject({ low: 20, points: 12, smooth: true, floor: 4, rule: 'peak', more_records: '1-3' });
			// the records of each source are asked where the step was run on some of them
			expect(s.formParams.map((p) => p.name)).toContain('more_records');
		});

		it('marks what a person or an agent chose until it is changed', async () => {
			const { s } = await opened();
			expect(s.notes.low).toEqual({ lead: 'A person chose this.', text: 'Step 1 was run with it.' });
			expect(s.notes.smooth.lead).toBe('Agent helper chose this.');
			expect(s.notes.floor).toBeUndefined();
			s.values.low = 30;
			expect(s.notes.low).toBeUndefined();
		});

		it('says again everything a person stated, a value equal to the default included', async () => {
			const { s, runs } = await opened();
			await s.refresh();
			await s.run();
			// the default that has changed since is sent as it was; the ones that have not are left out
			expect(runs).toEqual([{ op: LIMIT, params: { source: 'Flight 2', more: 'Model', more_records: '1-3', low: 20, points: 12, smooth: true, floor: 4, derivation: 'Record' }, preselected: ['floor'], derivation: { built_for: 'Record', open: 'Record' } }]);
		});

		it('names a source that is gone instead of taking another for it', async () => {
			const { app, s } = await opened();
			app.project.summary = project(life, psd('Flight 1'), psd('Model'), record('Record'));
			await s.refresh();
			expect(s.values.low).toBe(20);
			expect(s.picked).toEqual(['Model']);
			expect(s.gone).toEqual(['Flight 2']);
		});

		it('is another form once another operation is picked', async () => {
			const { s } = await opened();
			s.openOp(DERIVE);
			expect([s.again, s.values.low]).toEqual([null, undefined]);
			// and picked again it shows what is in use, as a form nobody asked to do the step again with
			s.openOp(LIMIT);
			expect([s.values.low, s.again?.number, s.inUse]).toEqual([20, '1', true]);
			s.reset();
			expect(s.values.low).toBe(0);
			expect(s.notes).toEqual({});
		});

		it('says each value in words, with its unit', async () => {
			const { s } = await opened();
			const said = Object.fromEntries(s.steps[0].chosen.map((c) => [c.param, s.valueWords(s.steps[0], c)]));
			expect(said).toMatchObject({ low: '20 Hz', smooth: 'on', rule: 'Peak', points: '12' });
			// where the service says the value for a person, those are its words
			expect(s.valueWords(s.steps[0], { ...s.steps[0].chosen[0], shown: '20.5 Hz' })).toBe('20.5 Hz');
		});
	});

	it('keeps the values it was run with after Apply', async () => {
		const { s, runs } = await make(project(...FULL, { name: 'Spec', kind: 'specification', groups: [] }), () => ({ views: [], project: project(...FULL, { name: 'Spec', kind: 'specification', groups: [] }, { name: 'Spec 2', kind: 'specification', groups: [] }) }), [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'Done', '', '', '', ''], ['Margin and duration', 'In work', '', SCALE, '', SCALE])]);
		s.pickStage(1);
		s.values = { ...s.values, specification: 'Spec', decibels: 6 };
		await s.run();
		await s.refresh();
		expect(s.values).toMatchObject({ specification: 'Spec', decibels: 6 });
		await s.run();
		expect(runs[1]).toEqual(runs[0]);
	});

	it('leads from the approval of what an agent chose to Issue Revision', async () => {
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'Done', '', '', '', ''], ['Check and issue', 'Needs a person', '', 'project.issue_derivation', '1', ''])];
		const { app, s } = await make(project(...FULL, record('Record')), undefined, stages);
		app.catalog = { operations: [...ops, { id: 'project.issue_derivation', title: 'Issue Revision', params: [] }] } as never;
		expect(s.approves({ ...s.allFindings[0], finding: 'An agent chose bands in step 1' })).toBe(true);
		expect(s.approves(s.allFindings[0])).toBe(false);
		s.openIssue();
		expect([s.stage, s.op?.id]).toEqual([1, 'project.issue_derivation']);
	});

	it('accepts a finding by name, and only with the name of who accepts it', async () => {
		const { s, runs } = await make(project(...FULL, record('Record')));
		s.startAccept(s.allFindings[1]);
		await s.accept();
		expect(runs).toEqual([]);
		expect(s.findingError).toContain('name of the person');
		[s.by, s.why] = ['A. Person', 'Looked at'];
		await s.accept();
		expect(runs).toEqual([{ op: 'project.accept_derivation_finding', params: { derivation: 'Record', finding: 'Step 1 rests on what has changed', by: 'A. Person', text: 'Looked at' } }]);
		expect([s.accepting, s.by]).toEqual([null, 'A. Person']);
	});

	it('says why the service refused an acceptance, and keeps it open', async () => {
		const { s } = await make(project(...FULL, record('Record')), () => Promise.reject(new Error('a person alone')));
		s.startAccept(s.allFindings[1]);
		s.by = 'A. Person';
		await s.accept();
		expect(s.findingError).toContain('Say why');
		s.why = 'Looked at';
		await s.accept();
		expect(s.findingError).toBe('a person alone');
		expect(s.accepting).toBe(s.allFindings[1].id);
	});

	it('records a step by hand from lines of words, and says it cannot be done again', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		const words = (name: string) => ({ name, label: `${name} (JSON)`, type: 'string', default: '{}', multiline: true, structured: 'json_object' });
		const op = { id: 'project.add_derivation_step', title: 'Add Step', summary: '', workspace: 'specify', outputs: ['table'], params: [{ name: 'operation', label: 'Operation', type: 'string' }, words('params'), words('chosen'), INSIDE] };
		app.catalog = { operations: [...ops, op] } as never;
		s.pickStage(1);
		s.openOp(op.id);
		expect(s.byHand).toContain('cannot be done again');
		expect(s.values.params).toBe('');
		await s.run();
		expect(s.problems.operation).toBe('Say what was done.');
		expect(runs).toEqual([]);
		Object.assign(s.values, { operation: 'Octave bands in Analysis', params: 'Bands per octave: 6' });
		await s.run();
		expect(runs[0].params).toMatchObject({ operation: 'Octave bands in Analysis', params: '{"Bands per octave":6}' });
	});

	it('settles nothing in an issued derivation', async () => {
		const { s, runs } = await make(project(...FULL, record('Record', 'A')));
		await s.applyAction(s.allFindings[0], 'mask');
		expect(runs).toEqual([]);
	});

	it('ticks the sources the service names for a form, and those only', async () => {
		const read = readStages([...STAGES, table(['Operation', 'Sources'], [DERIVE, 'Flight 2'], ['other', 'Flight 1\nFlight 2'])]);
		expect(read.opensWith).toEqual({ [DERIVE]: ['Flight 2'], other: ['Flight 1', 'Flight 2'] });
		const { s } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		expect(s.picked).toEqual(['Flight 1', 'Flight 2']);
		s['read'] = { ...s['read'], opensWith: read.opensWith };
		s.reset();
		s.openOp(DERIVE);
		expect(s.picked).toEqual(['Flight 2']);
	});

	it('holds what is suggested beside the form until a person takes it, and never replaces what they chose', async () => {
		const { s, asked } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		s.values.coverage = 0.5;
		await s.suggest();
		expect(asked).toMatchObject([{ source: 'Flight 1', more: 'Flight 2', derivation: 'Record' }]);
		expect(s.values.coverage).toBe(0.5);
		expect(s.offers).toMatchObject([{ name: 'coverage', shown: '0.9', now: '0.5', reason: 'Few records.' }]);
		s.take();
		expect(s.offers).toBeNull();
		expect(s.values.coverage).toBe(0.9);
		expect(s.notes.coverage).toEqual({ lead: 'Suggested.', text: 'Few records.' });
		await s.refresh();
		expect(s.notes.coverage?.text).toBe('Few records.');
		s.values.coverage = 0.5;
		expect(s.notes.coverage).toBeUndefined();
	});

	it('says that it is working on a suggestion, and when there is none', async () => {
		const { app, s } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		app.analysis.request = vi.fn(async () => ({ value: null })) as never;
		const asked = s.suggest();
		expect(s.suggesting).toBe(true);
		await asked;
		expect([s.suggesting, s.offers]).toEqual([false, []]);
	});

	it('keeps what was typed in a form while another stage is looked at, and forgets it once it is run', async () => {
		const { s } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		s.values.margin_db = 4;
		s.pickStage(0);
		s.pickStage(1);
		expect([s.opId, s.values.margin_db, s.restored]).toEqual([DERIVE, 4, true]);
		await s.run();
		s.pickStage(0);
		s.pickStage(1);
		expect(s.restored).toBe(false);
		s.values.margin_db = 5;
		s.pickStage(0);
		s.pickStage(1);
		s.reset();
		s.pickStage(0);
		s.pickStage(1);
		expect([s.values.margin_db, s.restored]).toEqual([s['opened'].margin_db, false]);
	});

	it('shows nothing of the derivation left, and runs nothing, until the one picked is read', async () => {
		const { s, runs } = await make(project(...FULL, record('Record'), record('Record 2')));
		expect(s.steps).not.toEqual([]);
		s.pickRecord('Record');
		expect([s.stages, s.steps, s.allFindings, s.op]).toEqual([[], [], [], null]);
		expect([s.reading, s.settling]).toEqual([true, true]);
		s.openOp(DERIVE);
		await s.run();
		expect(runs).toEqual([]);
		await s.refresh();
		expect([s.reading, s.stages.length]).toEqual([false, 3]);
	});

	it('does not show under one derivation what was run in another', async () => {
		let done = (_: unknown) => {};
		const { s } = await make(project(...FULL, record('Record'), record('Record 2')), () => new Promise((resolve) => (done = resolve)));
		s.pickStage(1);
		const run = s.run();
		s.pickRecord('Record');
		done({ views: [{ view: 'reading', title: 'Of the other', rows: [] }] });
		await run;
		expect(s.result).toBeNull();
	});

	it('settles every finding of a kind with one name and one reason, each by its own words', async () => {
		const rows = [1, 2, 3].map((n) => ['Combine', 'Blocks issue', `Polarity of ${n}13Z+ is not that of its neighbors`, '', 'Look', 'Yes', '1', '', '', '']);
		const { s, runs } = await make(project(...FULL, record('Record')));
		s['read'] = { ...s['read'], findings: readFindings([table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'], ...rows, ['Combine', 'Note', 'Few records', '', '', 'Yes', '1', '', '', ''])]) };
		expect(byKind(s.allFindings).map((kind) => kind.length)).toEqual([3, 1]);
		s.startAccept(s.allFindings[1]);
		[s.by, s.why, s.every] = ['A. Person', 'Known mounting', true];
		await s.accept();
		expect(runs.map((each) => [each.params.finding, each.params.text])).toEqual(rows.map((row) => [row[2], 'Known mounting']));
		expect(s.settledSaid).toContain('3 findings are settled');
	});

	const KIND = table(
		['Stage', 'Matters', 'Finding', 'What clears it', 'Can be accepted', 'Of this kind', 'Id', 'Shown'],
		['Screen', 'Blocks issue', 'Skew (run 2, 1Z+): 0.4', 'Look', 'Yes', '3 at 2 channels: run 2 at 1Z+, 2Z+; run 3 at 1Z+', 'a', 'Skew (run 2, 1Z+): 0.4 ms'],
		['Screen', 'Blocks issue', 'Spikes (run 2, 1Z+)', 'Look', 'Yes', '', 'b', 'Spikes (run 2, 1Z+)'],
		['Screen', 'Blocks issue', 'Skew (run 2, 2Z+): not known', 'Look', 'Yes', '', 'c', 'Skew (run 2, 2Z+): not known'],
		['Screen', 'Note', 'Skew (run 4, 1Z+): 0.1', 'Look', 'Yes', '', 'd', 'Skew (run 4, 1Z+): 0.1 ms'],
		['Screen', 'Blocks issue', 'Skew (run 3, 1Z+): 0.5', 'Look', 'Yes', '', 'e', 'Skew (run 3, 1Z+): 0.5 ms']
	);

	it('puts together the findings the service says are of one kind, whatever else their words say', () => {
		const kinds = byKind(readFindings([KIND]));
		expect(kinds.map((kind) => kind.map((f) => f.id))).toEqual([['a', 'c', 'e'], ['b'], ['d']]);
		expect(kinds[0][0].ofKind).toBe('3 at 2 channels: run 2 at 1Z+, 2Z+; run 3 at 1Z+');
	});

	it('accepts a kind in the one act the service has for several, each recorded by its name', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops.filter((o) => o.id !== 'project.accept_derivation_finding'), { id: 'project.accept_derivation_finding', title: 'Accept a Finding', params: [{ name: 'finding', type: 'string', multiline: true }] }] } as never;
		s['read'] = { ...s['read'], findings: readFindings([KIND]) };
		s.startAccept(s.allFindings[0], '', true);
		[s.by, s.why] = ['A. Person', 'Known mounting'];
		await s.accept();
		expect(runs.map((each) => each.params.finding)).toEqual(['Skew (run 2, 1Z+): 0.4\nSkew (run 2, 2Z+): not known\nSkew (run 3, 1Z+): 0.5']);
		expect(s.settledSaid).toContain('3 findings are settled');
	});

	it('issues with a finding open only once a person has said so', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, ISSUE] } as never;
		s['read'] = { ...s['read'], findings: s.allFindings.map((f) => ({ ...f, matters: 'Needs a look' })) };
		s.openOp(ISSUE.id);
		s.values.by = 'A. Person';
		await s.run();
		expect(runs).toEqual([]);
		expect(s.stopped).toContain('tick "Issue with these 3 findings open"');
		s.knowing = true;
		await s.run();
		expect(runs).toHaveLength(1);
	});

	it('answers a changed source in the name of who pressed, with or without a reason', async () => {
		const offer = { label: 'Use the changed file', operation: 'project.answer_changed_source', params: { derivation: 'Record', source: 'Flight 1', use: 'changed' } };
		const { s, runs } = await make(project(...FULL, record('Record')));
		s['read'] = { ...s['read'], findings: readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it', 'Offers'], ['Sources', 'Blocks issue', 'Flight 1 changed', 'Say which is right', JSON.stringify([offer])])]) };
		expect(s.allFindings[0].offers).toEqual([offer]);
		s.startAnswer(s.allFindings[0], s.allFindings[0].offers[0]);
		expect(await s.accept()).toBe(false);
		s.by = 'A. Person';
		expect(await s.accept()).toBe(true);
		expect(runs).toMatchObject([{ op: offer.operation, params: { ...offer.params, by: 'A. Person' } }]);
		expect(runs[0].params).not.toHaveProperty('text');
		expect([s.accepting, s.answering, s.settledSaid]).toEqual([null, null, 'Done: Use the changed file.']);
		expect(readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it', 'Offers'], ['Sources', 'Note', 'x', '', 'not JSON'])])[0].offers).toEqual([]);
	});

	it('keeps the findings of a replaced step apart from what is open', () => {
		const views = [table(['Stage', 'Matters', 'Finding', 'What clears it'], ['Combine', 'Note', 'Few records', '']), table(['Stage', 'Finding', 'Steps', 'Superseded by step', 'Id', 'Shown'], ['Shape', 'Too high', '4', '7', 'x', 'Too high over the limit'])];
		expect(readFindings(views).map((f) => f.finding)).toEqual(['Few records']);
		expect(readSuperseded(views)).toEqual([{ stage: 'Shape', said: 'Too high over the limit', steps: ['4'], by: '7' }]);
	});

	it('asks before a signature is left not standing, and goes on only where a person says so', async () => {
		let asks = true;
		const { s, runs } = await make(project(...FULL, record('Record')), () => (asks ? Promise.reject(new RequestError('refused', 'This leaves a signature not standing', 'op.run', 'voids_signature' as never)) : { views: [] }));
		s.pickStage(1);
		await s.run();
		expect([s.asksVoid, runs.length]).toEqual([true, 1]);
		s.values.margin_db = 9;
		expect(s.asksVoid).toBe(false);
		await s.run();
		asks = false;
		await s.run(false, true);
		expect(runs.map((each) => (each as { void_signatures?: boolean }).void_signatures)).toEqual([undefined, undefined, true]);
		expect([s.asksVoid, s.runError]).toEqual([false, null]);
	});

	it('runs table coordinates only on what was previewed as it stands', async () => {
		const TABLE = { id: DERIVE, title: 'Reference in Table Coordinates', previews: true, params: [{ name: 'level_x', label: 'Level of X', type: 'string', default: '' }] };
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [TABLE] } as never;
		s.openOp(DERIVE);
		await s.run();
		expect([runs.length, s.previewFirst]).toEqual([0, true]);
		await s.run(true);
		expect(s.previewFirst).toBe(false);
		s.values.level_x = 'zero';
		expect(s.previewFirst).toBe(true);
		await s.run(true);
		await s.run();
		expect(runs).toHaveLength(3);
	});

	it('shows the reason for a suggestion that has no value yet, and puts nothing in the form for it', async () => {
		const { app, s } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		app.analysis.request = vi.fn(async () => ({ value: 0.5, suggested: null, reason: 'Give the FRFs first.' })) as never;
		await s.suggest();
		expect(s.offers).toMatchObject([{ value: null, reason: 'Give the FRFs first.' }]);
		const before = { ...s.values };
		s.take();
		expect(s.values).toEqual(before);
	});

	it('lists what the last step made first, and the blank choice before it', async () => {
		const made = STAGES.map((view, k) => (k === 3 ? { ...view, rows: [...(view as unknown as { rows: string[][] }).rows, ['2', 'Combine', 'Derive Specification', DERIVE, 'Spec', 'Limit', '']] } : view)) as typeof STAGES;
		const { app, s } = await make(project(...FULL, record('Record')), undefined, made);
		app.catalog = { operations: [{ id: SCALE, title: 'Scale', params: [enumOf('limit', 'objects:psd')] }] } as never;
		s.openOp(SCALE);
		const all = ['Flight 1', '', 'Spec', 'Flight 2', 'Limit'].map((value) => ({ value, label: value }));
		const params = vi.spyOn(s as unknown as { params: ParamDescriptor[] }, 'params', 'get');
		for (const from of ['objects:psd', 'verb:shape_profile']) {
			params.mockReturnValue([{ ...enumOf('limit', from), options: all }] as never);
			expect(s.formParams[0].options?.map((o) => o.value)).toEqual(['', 'Limit', 'Spec', 'Flight 1', 'Flight 2']);
		}
	});

	it('offers a test only what is issued, and the fields it can leave with nothing', async () => {
		const ADD = { id: 'project.add_series_test', title: 'Add Test to Series', params: [enumOf('specification', 'objects:psd'), { name: 'clear', label: 'Clear (fields to leave with nothing: Axis, Control law)', type: 'string', default: '' }] };
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [ADD] } as never;
		const all = ['Spec', 'Spec 2', 'Raw'].map((value) => ({ value, label: value }));
		s.openOp(ADD.id);
		vi.spyOn(s as unknown as { params: ParamDescriptor[] }, 'params', 'get').mockReturnValue([{ ...ADD.params[0], options: all }, ADD.params[1]] as never);
		expect(s.formParams[0].options?.map((o) => o.value)).toEqual(['Spec', 'Spec 2']);
		expect(s.choices.clear.options.map((o) => o.value)).toEqual(['Axis', 'Control law']);
	});

	it('issues nothing on what was known before the last step, and asks of what is open only where nothing blocks', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, ISSUE] } as never;
		s.openOp(ISSUE.id);
		s.values.by = 'A. Person';
		app.project.summary = { ...app.project.summary! };
		expect(s.notYet).toBe(true);
		await s.run();
		expect(runs).toEqual([]);
		s.openOp(DERIVE);
		expect(s.notYet).toBe(false);
	});

	it('asks who starts a derivation and what it keeps only where a revision is issued, and then keeps every step', async () => {
		const START = { id: 'project.start_derivation', title: 'Start Derivation', params: [enumOf('revises', 'objects:derivation_record', { default: '' }), { name: 'steps_kept', label: 'Steps kept', type: 'string', default: 'all', shown_when_given: 'revises' }, { name: 'by', label: 'Started by', type: 'string', default: '', shown_when_given: 'revises' }] };
		const first = await make(project(...FULL));
		first.app.catalog = { operations: [START] } as never;
		first.s.openOp(START.id);
		expect(first.s.formParams).toEqual([]);
		const { app, s, runs } = await make(project(...FULL, record('Record', 'A')));
		app.catalog = { operations: [START] } as never;
		s.openOp(START.id);
		await s.readFollowed();
		expect(s.formParams.map((p) => p.name)).toEqual(['revises', 'by']);
		expect([s.values.revises, s.values.steps_kept, s.kept?.steps.length]).toEqual(['Record', 'all', 1]);
		await s.run();
		expect(s.problems.by).toContain('Give the name');
		s.values.by = 'A. Person';
		await s.run();
		expect(runs[0].params).toMatchObject({ revises: 'Record', by: 'A. Person' });
		expect(runs[0].params, 'every step is what the service keeps by default').not.toHaveProperty('steps_kept');
	});

	it('shows no result beside a record that could not be read after it, and no words of the program', async () => {
		const { app, s } = await make(project(...FULL, record('Record')), () => ({ views: [{ view: 'reading', title: 'Held', rows: [{ label: 'Held', value: 'Yes', status: 'pass' }] }] }));
		s.pickStage(1);
		await s.run();
		expect(s.result).not.toBeNull();
		app.analysis.request = vi.fn(() => Promise.reject(new RequestError('internal', 'op.run failed inside the service: ValueError: _Version(step=None) is not in list', 'op.run'))) as never;
		await s.refresh();
		expect(s.stagesError).toMatch(/fault inside the program/);
		expect(s.stagesError).not.toMatch(/ValueError|_Version/);
		expect(s.result).toBeNull();
	});

	it('says of a refusal that a value was changed since, and drops it when what it was of is settled', async () => {
		const { s } = await make(project(...FULL, record('Record')), (sent) => (sent.op === DERIVE ? Promise.reject(new Error('No records')) : { views: [] }));
		s.pickStage(1);
		await s.run();
		expect([s.runError, s.refusedBefore]).toEqual(['No records', false]);
		s.values.margin_db = 9;
		expect(s.refusedBefore).toBe(true);
		s.startAccept(s.allFindings[1]);
		[s.by, s.why] = ['A. Person', 'Known'];
		await s.accept();
		expect(s.runError).toBeNull();
	});

	it('says what each kind of event becomes, on one channel or several', async () => {
		const { s } = await make(project(...FULL));
		s.openAtSources('project.add_environment_event');
		expect(s.notes.kind).toBeUndefined();
		for (const [kind, text] of Object.entries(KIND_NOTES)) {
			s.values.kind = kind;
			expect(s.notes.kind.text).toBe(text);
			expect(text).toContain('several');
		}
	});

	it('offers what an import brought in as a source, once', async () => {
		const { app, s } = await make(project(...FULL));
		app.project.fileAct = vi.fn(async () => undefined);
		await s.fromRun();
		app.project.summary = project(...FULL, psd('Run 7'));
		await s.refresh();
		expect(s.op?.id).toBe('project.add_environment_source');
		expect(s.values.source).toBe('Run 7');
	});
});

describe('the operation a stage opens on', () => {
	// `test_specify_flow.py` holds the service to these, for each kind of event
	const OPENS: Record<LifeEvent['kind'], string[]> = {
		random: ['screen_data', 'reduce_data', 'combine_sources', 'shape_profile', 'add_margin', 'check_feasibility'],
		random_and_tones: ['screen_data', 'find_tones', 'lift_tones', 'shape_profile', 'margin_on_tones', 'check_feasibility'],
		shock: ['screen_shocks', 'reduce_shocks', 'limit_shocks', 'shape_shock', 'margin_shock', 'check_feasibility'],
		replication: ['screen_data', '', '', '', '', 'replication_reference'],
		sine: ['screen_data', 'track_sweep', 'limit_sines', 'shape_sine', 'margin_sine', 'check_feasibility']
	};
	const NAMES = ['Screen', 'Reduce', 'Combine', 'Shape', 'Margin and duration', 'Check and issue'];
	const headed = (...rows: string[][]) => [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'In work', '', 'project.add_environment_source', '', ''], ...rows)];
	const plain = (id: string) => ({ id, title: id, summary: '', workspace: 'specify', params: [], outputs: [] }) as unknown as OperationDescriptor;

	for (const [kind, opens] of Object.entries(OPENS)) {
		it(`is what a ${kind} derivation needs next there, or else the first offered`, async () => {
			const stages = headed(...NAMES.map((name, i) => [name, 'Not started', '', ['project.first', opens[i] && `project.${opens[i]}`].filter(Boolean).join(', '), '', opens[i] && `project.${opens[i]}`]));
			const { app, s } = await make(project(...FULL, record('Record')), undefined, stages);
			app.catalog = { operations: [...ops, plain('project.first'), ...opens.filter(Boolean).map((id) => plain(`project.${id}`))] } as never;
			for (const [i, id] of opens.entries()) {
				s.pickStage(i + 1);
				expect(s.op?.id, NAMES[i]).toBe(id ? `project.${id}` : 'project.first');
			}
		});
	}

	it('follows what is needed next until a person picks or types', async () => {
		let next = 'project.one';
		const both = [plain('project.one'), plain('project.two'), plain('project.three')];
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, ...both] } as never;
		app.analysis.request = vi.fn(async (_method: string, params: Sent) => ({ views: params.op === 'project.derivation_stages' ? headed(['Reduce', 'In work', '', 'project.one, project.two, project.three', '', next]) : [] })) as never;
		await s.refresh();
		s.pickStage(1);
		expect(s.op?.id).toBe('project.one');
		next = 'project.two';
		await s.refresh();
		expect(s.op?.id).toBe('project.two');
		s.openOp('project.three');
		await s.refresh();
		expect(s.op?.id).toBe('project.three');
	});

	it.each([[12, '12 g'], ['100 m/s^2', '100 m/s^2']])('sends a level with the unit it is shown in, and as typed where it has its own: %s', async (typed, sent) => {
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		const check = { id: 'project.check', title: 'Check', params: [{ name: 'acceleration', label: 'Acceleration', type: 'number', unit: 'g', default: 0, default_unit: 'm/s²', quantity: 'acceleration', reads: 'a bare number is in g' }] };
		app.catalog = { operations: [...app.catalog!.operations, check] } as never;
		app.units.quantities = { acceleration: { unit: 'g', to_si: 9.80665 } };
		s.openOp('project.check');
		s.values = { ...s.values, acceleration: typed };
		await s.run();
		expect(runs.at(-1)!.params).toEqual({ acceleration: sent });
	});

	it('heads the list, and a long one is under headings that lose no operation', () => {
		const ids = ['open_findings', 'check_feasibility', 'issue_derivation', 'issue_to_random', 'tailor_controls', 'attach_article_model', 'new_test_series', 'sign_test_series', 'add_derivation_step', 'something_new', 'a1', 'a2', 'a3', 'a4', 'a5', 'a6', 'a7'].map((id) => plain(`project.${id}`));
		const groups = grouped(ids, 'project.issue_derivation');
		expect(groups[0]).toEqual({ heading: 'Usual here', operations: [ids[2]] });
		expect(groups.map((g) => g.heading)).toEqual(['Usual here', 'Check', 'Accept and issue', 'Send to a test', 'Tailor to a model of the structure', 'Test series', 'Also here']);
		expect(groups.flatMap((g) => g.operations)).toHaveLength(ids.length);
		expect(grouped(ids.slice(0, 3), '').map((g) => g.heading)).toEqual(['Also here']);
	});

	it('has what is done for a component under its own heading, in a short list too', () => {
		const ids = (...names: string[]) => names.map((id) => plain(`project.${id}`));
		const steps = ids('declare_component', 'state_stood', 'declare_region', 'make_component_map', 'compare_component_routes', 'check_component_map', 'derive_for_component');
		expect(grouped([...ids('add_environment_source'), ...steps, ...ids('import_files')], 'project.add_environment_source').map((g) => [g.heading, g.operations.length])).toEqual([['Usual here', 1], ['A component of the system', 7], ['Also here', 1]]);
		const later = ids('map_to_component', 'map_tones', 'take_axis', 'correct_mass_loading', 'response_limits', 'derive_single_axis', 'compare_component_test');
		expect(grouped(later, '')).toEqual([{ heading: 'A component of the system', operations: later }]);
		const margins = grouped(ids('add_margin', 'add_expansion_allowance', 'a1', 'a2', 'a3', 'a4', 'a5', 'a6', 'a7'), '');
		expect(margins[0]).toMatchObject({ heading: 'Margin', operations: [{ id: 'project.add_margin' }, { id: 'project.add_expansion_allowance' }] });
	});

	it('has a place for what changes the derivation, for swept sine and for the time on test', () => {
		const of = (...names: string[]) => grouped([...names, 'a1', 'a2', 'a3', 'a4', 'a5', 'a6', 'a7'].map((id) => plain(`project.${id}`)), '').slice(0, -1).map((g) => [g.heading, g.operations.map((op) => op.id.slice(8))]);
		expect(of('bring_up_to_date', 'remove_derivation_step', 'undo_last_step', 'withdraw_acceptance')).toEqual([['Accept and issue', ['withdraw_acceptance']], ['Change the derivation', ['bring_up_to_date', 'remove_derivation_step', 'undo_last_step']]]);
		expect(of('limit_sines', 'shape_sine', 'margin_sine', 'notch_sine', 'sweep_sine', 'set_test_duration', 'set_number_of_shocks')).toEqual([['Swept sine', ['limit_sines', 'shape_sine', 'margin_sine', 'notch_sine', 'sweep_sine']], ['Time on test', ['set_test_duration', 'set_number_of_shocks']]]);
		// what is offered at the last stage, under what a person is doing there
		expect(of('set_test_duration', 'scale_specification', 'add_margin', 'set_tolerance', 'compare_revisions', 'issue_derivation', 'tailor_levels', 'test_series')).toEqual([
			['Time on test', ['set_test_duration']], ['Margin', ['scale_specification', 'add_margin']], ['Tolerance', ['set_tolerance']], ['Check', ['compare_revisions']],
			['Accept and issue', ['issue_derivation']], ['Tailor to a model of the structure', ['tailor_levels']], ['Test series', ['test_series']]]);
	});

	it('reads a recorded value back as its param holds it', () => {
		const p = (more: object) => ({ name: 'x', label: 'x', ...more }) as unknown as ParamDescriptor;
		expect(recorded(p({ type: 'number' }), '20.0')).toBe(20);
		expect(recorded(p({ type: 'boolean' }), 'false')).toBe(false);
		expect(recorded(p({ type: 'string' }), '12')).toBe('12');
		expect(recorded(p({ type: 'enum', options: [{ value: 6, label: '6' }] }), '6')).toBe(6);
		expect(recorded(p({ type: 'number' }), 'null')).toBeUndefined();
	});
});

describe('running every stage by its rules', () => {
	const row = (label: string, value: string) => ({ label, value, unit: null, status: 'info' });
	const ANSWER = [
		{ view: 'reading', title: 'Record', rows: [row('Result', 'Ran 1 step and stopped at Combine: a finding blocks the issue.'), row('Stopped at', 'Combine'), row('Why', 'A finding blocks the issue.'), row('Finding', 'Step 1 rests on what has changed'), row('A person supplies', 'Do the step again.'), row('Not read', 'Model: added by a person.')] },
		table(['Stage', 'Done', 'Operation', 'Made', 'Because'], ['Combine', 'Combine Sources', 'project.combine_sources', 'Limit', 'Suggested so.'])
	] as unknown as View[];

	it('runs it in the open derivation, goes to the stage it stopped at and opens the finding there', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')), () => ({ views: ANSWER, project: project(...FULL, record('Record'), psd('Limit')) }));
		await s.runAll();
		expect(runs).toEqual([{ op: 'project.run_all_stages', params: { derivation: 'Record', keep: true } }]);
		expect(s.stages[s.stage].name).toBe('Combine');
		expect(s.flow).toMatchObject({ preview: false, stopped: 'Combine', unread: 'Model: added by a person.', ran: [{ stage: 'Combine', done: 'Combine Sources', made: 'Limit', because: 'Suggested so.' }] });
		expect(s.flowFindings).toMatchObject([{ finding: { finding: 'Step 1 rests on what has changed', accepts: true }, open: true }]);
		expect(app.project.summary?.objects.some((o) => o.name === 'Limit')).toBe(true);
		expect(s.running).toBe(false);
	});

	it('lists what it would run and stays where it is', async () => {
		const { s, runs } = await make(project(...FULL, record('Record')), () => ({ views: ANSWER }));
		const stage = s.stage;
		await s.runAll(true);
		expect(runs[0].params).toEqual({ derivation: 'Record', keep: false });
		expect([s.flow?.preview, s.stage]).toEqual([true, stage]);
		s.pickEvent('Landing');
		expect(s.flow).toBeNull();
	});

	it('runs nothing in an issued derivation, and says why a run failed', async () => {
		const issued = await make(project(...FULL, record('Record', 'A')));
		await issued.s.runAll();
		expect(issued.runs).toEqual([]);
		const { s } = await make(project(...FULL, record('Record')), () => {
			throw new Error('not now');
		});
		await s.runAll();
		expect([s.flow, s.flowError, s.running]).toEqual([null, 'not now', false]);
	});

	it('lists every finding it stops at, those only a preview would find among them, each in its words for a person', async () => {
		const stops = table(['Stage', 'Finding', 'What clears it', 'Can be accepted', 'Id', 'Shown'], ['Combine', 'Over by 0.4', 'Do the step again', 'Yes', 'f1', 'Over by 0.4 g'], ['Shape', 'Wide', 'Narrow it', 'Yes', 'f2', 'Wide']);
		const open = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions', 'Id', 'Shown'], ['Combine', 'Blocks issue', 'Over by 0.4', '', 'Do the step again', 'Yes', '1', '', '', '', 'f1', 'Over by 0.4 g']);
		const { app, s } = await make(project(...FULL, record('Record')));
		const before = app.analysis.request as unknown as (m: string, p: Sent) => Promise<unknown>;
		app.analysis.request = vi.fn(async (m: string, p: Sent) => (p.op === 'project.open_findings' ? { views: [open] } : p.op === 'project.run_all_stages' ? { views: [...ANSWER, stops] } : before(m, p))) as never;
		app.project.summary = project(...FULL, record('Record'));
		await s.refresh();
		await s.runAll(true);
		expect(s.flowFindings.map((f) => [f.finding.said, f.finding.finding, f.open])).toEqual([['Over by 0.4 g', 'Over by 0.4', true], ['Wide', 'Wide', false]]);
		s.flow = { ...s.flow!, preview: false };
		expect(s.flowFindings).toHaveLength(1);
	});

	it('reads an answer with no finding as a choice no rule makes', () => {
		expect(readFlow([{ view: 'reading', title: '', rows: [row('Stopped at', 'Shape')] }] as unknown as View[], false)).toMatchObject({ stopped: 'Shape', finding: '', ran: [] });
	});
});

describe('what the source a curve is of is', () => {
	const summary = { title: '', file: null, modified: false, active_geometry: null, links: [], objects: [life, psd('Flight 1'), psd('Flight 2'), psd('Model')] } as unknown as ProjectSummary;

	it('comes from the object its name begins with, the title of a plot of one, or the one read', async () => {
		const { s } = await make(summary);
		expect(s.markOf({ name: 'Model, 1Z+' })).toEqual({ class: 'model', simulated: true });
		expect(s.markOf({ name: '1Z+' }, ['Flight 1', 'Flight 2'], 'Flight 2')).toEqual({ class: 'lab', simulated: false });
		expect(s.markOf({ name: '1Z+' }, ['Flight 1'])).toEqual({ class: 'field', simulated: false });
		Object.assign(s.event!.sources.find((each) => each.object === 'Model')!, { reached_short: 'reached by a rigid-body map', tag: 'mapped' });
		expect(s.markOf({ name: 'Model, 1Z+' })).toEqual({ class: 'model', simulated: true, reached: 'reached by a rigid-body map', tag: 'mapped' });
		// a limit made from a source, whose name begins with it, is no source
		expect(s.markOf({ name: 'Model Limit' }, ['Flight 1', 'Flight 2'], 'Model Limit over 5 records')).toBeNull();
	});
});

describe('the object selected as a matrix', () => {
	it('is asked for as magnitude and phase, and only for an object of every pair of its channels', async () => {
		const objects = [life, { ...psd('Pairs'), records: 4 }, { ...psd('Three'), records: 3 }];
		const { app, s } = await make({ title: '', file: null, modified: false, active_geometry: null, links: [], objects } as unknown as ProjectSummary);
		const names = ['1Z+/1Z+', '1Z+/2Z+', '2Z+/1Z+', '2Z+/2Z+'];
		const asked: unknown[] = [];
		app.analysis.request = vi.fn(async (_method: string, params: { prefs: { component: string } }) => {
			asked.push(params.prefs.component);
			return { views: [{ view: 'spectrum', title: '', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' }, series: names.map((name) => ({ name, role: 'measured', x: Float64Array.of(1, 2), y: Float64Array.of(1, 1) })) }] };
		}) as never;
		app.project.selection = { ...app.project.selection, objects: ['Pairs'], records: {} };
		await s.readSelected();
		expect(asked).toEqual(['magnitude', 'phase']);
		expect(s.matrix?.held.names).toEqual(['1Z+', '2Z+']);
		expect(s.matrixRead).toEqual({ name: 'Pairs', state: 'done' });
		// it is said to be read while it is, and that it could not be where it could not
		const answered = app.analysis.request;
		let fail = (_: Error) => {};
		app.analysis.request = vi.fn(() => new Promise((_, reject) => (fail = reject))) as never;
		s.matrix = null;
		const again = s.readSelected();
		expect(s.matrixRead).toEqual({ name: 'Pairs', state: 'reading' });
		fail(new Error('gone'));
		await again;
		expect([s.matrixRead?.state, s.matrix]).toEqual(['failed', null]);
		app.analysis.request = answered;
		app.project.selection = { ...app.project.selection, objects: ['Three'], records: {} };
		await s.readSelected();
		expect(s.matrix).toBeNull();
		// three curves are no matrix: they are asked for once, on flat axes
		expect(asked).toEqual(['magnitude', 'phase', 'magnitude']);
		expect(s.flat).toHaveLength(1);
	});
});

describe('a value typed with its unit', () => {
	const PUSH = 'project.push';
	const heard = { view: 'reading', title: 'Values as understood', rows: [{ label: 'Acceleration', value: '10.2 g (100 m/s²)', unit: null, status: 'info' }] } as unknown as View;
	async function pushing() {
		const made = await make(project(...FULL), () => ({ views: [table(['What'], ['done']), heard] }), [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'Done', '', '', ''], ['Combine', 'In work', '', PUSH, ''])]);
		const push = { id: PUSH, title: 'Push', workspace: 'specify', summary: '', outputs: ['table'], previews: true, params: [{ name: 'accel', label: 'Acceleration', type: 'number', unit: 'g', min: 0, max: 50, default: 1, reads: 'a bare number is in g' }] };
		made.app.catalog = { operations: [...ops, push] } as never;
		made.s.pickStage(1);
		made.s.openOp(PUSH);
		return made;
	}

	it('is sent as it was typed, past a range that is in another unit', async () => {
		const { s, runs } = await pushing();
		expect(s.readAs).toEqual({ accel: 'No unit typed: read as g.' });
		s.values = { ...s.values, accel: '100 m/s^2' };
		await s.run(true);
		expect(runs).toEqual([{ op: PUSH, params: { accel: '100 m/s^2' }, preview: true }]);
	});

	it('is said back beside the form and not in the result, until a value is changed', async () => {
		const { s } = await pushing();
		s.values = { ...s.values, accel: '100 m/s^2' };
		expect(s.understood).toBeNull();
		await s.run(true);
		expect(s.understood).toMatchObject({ preview: true, rows: [{ label: 'Acceleration', value: '10.2 g (100 m/s²)' }] });
		expect(s.result?.views).toHaveLength(1);
		s.values = { ...s.values, accel: 100 };
		expect(s.understood).toBeNull();
	});

	it('stays when the project changes under the form, and counts as a duration', async () => {
		const { app, s } = await pushing();
		s.values = { ...s.values, accel: '100 m/s^2' };
		app.project.summary = project(...FULL, psd('New'));
		await s.refresh();
		expect(s.values.accel).toBe('100 m/s^2');
		s.openOp('project.add_environment_event');
		s.values = { ...s.values, event: 'Taxi', duration_s: '10 min' };
		expect(s.problems).toEqual({});
	});
});

describe('what a person does to the steps of an open derivation', () => {
	const by = { name: 'by', label: 'By', type: 'string', default: '' };
	const ACTS = [
		{ id: 'project.bring_up_to_date', title: 'Bring Up to Date', params: [INSIDE] },
		{ id: 'project.undo_last_step', title: 'Undo Last Step', params: [INSIDE, by] },
		{ id: 'project.remove_derivation_step', title: 'Remove Step', params: [INSIDE, { name: 'step', label: 'Step', type: 'integer' }, by] },
		{ id: 'project.withdraw_acceptance', title: 'Withdraw', params: [INSIDE, { name: 'finding', label: 'Finding', type: 'string' }, by, { name: 'text', label: 'Why', type: 'string', default: '' }] }
	];
	const REDO = [
		...STAGES,
		table(['Step', 'Operation', 'Not by itself'], ['3', 'Derive Specification', ''], ['4', 'Add a Step', 'It was recorded by hand']),
		table(['Was step', 'What became of it', 'What', 'By', 'At'], ['2', 'Replaced', 'Combine Sources', 'A. Person', '2026-12-24'], ['5', 'Undone', 'Scale', 'A. Person', '2026-12-24'])
	];
	const start = async (answer?: (sent: Sent) => unknown, revision: string | null = null, stages = REDO) => {
		const made = await make(project(...FULL, record('Record', revision)), answer, stages);
		made.app.catalog = { operations: [...ops, ...ACTS] } as never;
		return made;
	};

	it('brings every step up to date by one press, and says which run and which need a person', async () => {
		const { s, runs } = await start(() => ({ views: [table(['Step'], ['3']), table(['Step', 'Stage', 'Operation', 'Read', 'Made', 'Chosen', 'Note'], ['1', '', '', '', '', '', ''])] }));
		expect(s.toRun.map((each) => [each.step, each.why])).toEqual([['3', ''], ['4', 'It was recorded by hand']]);
		expect([s.runsAgain, s.byHandFirst.map((each) => each.step)]).toEqual(['2 steps', ['4']]);
		expect(await s.bringUpToDate()).toBe(true);
		expect(runs).toEqual([{ op: 'project.bring_up_to_date', params: { derivation: 'Record' } }]);
		expect(s.result?.title).toBe('Bring Up to Date');
		expect(s.result?.views, 'the record is in its own panel').toHaveLength(1);
	});

	it('undoes the last step and takes out one, by who is at the station', async () => {
		const { app, s, runs } = await start();
		app.person.answer('A. Person');
		await s.undoLast();
		await s.refresh();
		s.removing = '1';
		await s.removeStep();
		expect(runs.map((r) => [r.op, r.params])).toEqual([
			['project.undo_last_step', { derivation: 'Record', by: 'A. Person' }],
			['project.remove_derivation_step', { derivation: 'Record', step: 1, by: 'A. Person' }]
		]);
		expect(s.removing).toBeNull();
	});

	it('says what Undo will take back where the service names it, and Undo alone where it does not', async () => {
		const named = (label: string, steps: string) => start(undefined, null, [...REDO, table(['Undo takes back', 'Steps'], [label, steps])]);
		expect((await named('Bring Up to Date (5 steps)', '5')).s.undoLabel).toBe('Undo Bring Up to Date (5 steps)');
		expect((await named('Step 4, Scale', '1')).s.undoLabel).toBe('Undo Step 4, Scale');
		// the names of all it made are in what the control says on hover, not on the control
		expect((await named('Reduce Data, 5 records: Run 1 PSDs, Run 1 CPSDs, Run 2 PSDs and 2 more', '1')).s.undoLabel).toBe('Undo Reduce Data, 5 records');
		expect((await named('Reduce Data, Run 1 PSDs, Run 1 CPSDs', '1')).s.undoLabel).toBe('Undo Reduce Data, 2 records');
		const { s } = await start();
		expect([s.canUndo, s.undoLabel]).toEqual([true, 'Undo']);
	});

	it('undoes the removal of the only step there was, where the service says so', async () => {
		const { s } = await start(undefined, null, [...REDO.filter((view) => !('columns' in view && (view.columns as string[]).includes('Done'))), table(['Undo takes back', 'Steps'], ['Remove Step, Scale', '1'])]);
		expect([s.steps.length, s.canUndo, s.undoLabel]).toEqual([0, true, 'Undo Remove Step, Scale']);
	});

	it('offers the step that what clears a finding names, and not the one that reads what is missing', async () => {
		const { s } = await start();
		const missing = { ...s.findings[0], action: 'Do step 1 again', step: '2', steps: ['2'] };
		expect(s.stepOf(missing)?.number).toBe('1');
	});

	it('takes a refusal off the screen once an operation has run', async () => {
		let refuse = true;
		const { s } = await start((sent) => {
			if (refuse && sent.op === 'project.bring_up_to_date') throw new RequestError('refused', 'step 2 reads Limit: do step 1 again', 'op.run');
			return { views: [] };
		});
		expect(await s.bringUpToDate()).toBe(false);
		expect(s.notDone).toContain('do step 1 again');
		refuse = false;
		s.pickStage(1);
		s.openOp(DERIVE);
		await s.run();
		expect(s.runError).toBeNull();
		expect(s.notDone).toBeNull();
	});

	it('withdraws an acceptance only by a name, with the reason given', async () => {
		const { s, runs } = await start();
		s.startWithdraw('Spikes');
		expect(await s.withdraw()).toBe(false);
		expect(s.notDone).toContain('Give the name');
		s.by = ' A. Person ';
		s.why = 'a door after all';
		expect(await s.withdraw()).toBe(true);
		expect(runs[0].params).toEqual({ derivation: 'Record', finding: 'Spikes', by: 'A. Person', text: 'a door after all' });
	});

	describe('of a finding several people accepted', () => {
		const said = (by: string, finding = 'Spikes', more = {}) => ({ finding, by, text: `${by} knows`, at: '2026-12-24T10:00:00Z', ...more });
		const held = async (...accepted: object[]) => {
			const of = record('Record');
			const made = await make(project(...FULL, { ...of, derives: { ...of.derives, accepted } }), undefined, REDO);
			made.app.catalog = { operations: [...ops, ...ACTS] } as never;
			return made;
		};

		it('lists each finding once, with everyone who accepted it', async () => {
			const { s } = await held(said('A. Person'), said('B. Person', 'Wide'), said('B. Person'), said('B. Person'));
			expect(s.accepted.map((each) => [each.finding, each.people.map((one) => one.name)])).toEqual([['Spikes', ['B. Person', 'A. Person']], ['Wide', ['B. Person']]]);
			const { s: keyed } = await held(said('A. Person', 'Over by 0.4', { key: 'k' }), said('B. Person', 'Over by 0.5', { key: 'k' }));
			expect(keyed.accepted).toHaveLength(1);
		});

		it('keeps one that no longer holds apart from those that do, and offers none to withdraw', async () => {
			const gone = { void: 'No longer holds: the data changed' };
			const { s } = await held(said('A. Person', 'Spikes', gone), said('B. Person'), said('C. Person', 'Wide', gone), said('A. Person', 'Skew'), said('A. Person', 'Skew', gone));
			expect(s.accepted.map((each) => [each.finding, each.people.map((one) => [one.name, one.void ?? ''])])).toEqual([['Skew', [['A. Person', '']]], ['Wide', [['C. Person', gone.void]]], ['Spikes', [['B. Person', ''], ['A. Person', gone.void]]]]);
			s.startWithdraw('Spikes');
			expect(s.withdrawsOf, 'the only one that stands').toBe('B. Person');
			s.openOp('project.withdraw_acceptance');
			expect(s.formParams.find((p) => p.name === 'finding')?.options?.map((o) => o.value)).toEqual(['Skew', 'Spikes']);
		});

		it('withdraws the one who withdraws of them, or the one picked, and asks where it is neither', async () => {
			const { s, runs } = await held(said('A. Person'), said('B. Person'));
			s.startWithdraw('Spikes');
			s.by = 'C. Person';
			expect(await s.withdraw()).toBe(false);
			expect(s.notDone).toContain('Pick whose acceptance');
			expect(runs).toEqual([]);
			s.by = 'A. Person';
			expect(s.withdrawsOf).toBe('A. Person');
			s.withdrawOf('B. Person');
			expect(await s.withdraw()).toBe(true);
			expect(runs[0].params).toMatchObject({ by: 'A. Person', accepted_by: 'B. Person' });
		});

		it('asks nothing more of the only one', async () => {
			const { s, runs } = await held(said('A. Person'));
			s.startWithdraw('Spikes');
			s.by = 'C. Person';
			expect(await s.withdraw()).toBe(true);
			expect(runs[0].params.accepted_by).toBe('A. Person');
		});
	});

	it('offers none of it for a revision that is issued, and lists what is no longer in the record, the last first', async () => {
		const { s } = await start(undefined, 'A');
		expect([s.canUndo, s.canRemove, s.canWithdraw, s.toRun]).toEqual([false, false, false, []]);
		expect(s.noLonger.map((each) => [each.was, each.became])).toEqual([['5', 'Undone'], ['2', 'Replaced']]);
	});

	it('opens Add Source on no object, neither one a step of the derivation made nor another', async () => {
		const made = STAGES.map((view, i) => (i === 3 ? table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Derive Specification', DERIVE, 'Flight 1', 'Limit', '']) : view));
		const { s } = await make(project(life, psd('Limit'), psd('Flight 1'), psd('Other')), undefined, made);
		s.openOp('project.add_environment_source');
		expect(s.values.source).toBe('');
	});

	it('marks a check read over another time as stale, and still offers to accept it', async () => {
		const { s } = await start();
		const one = { ...s['read'].findings[0], finding: 'Step 3 is out of date: it read the peaks of Spec over 90 s, and the test runs 3 min', action: 'Do step 3 again, or accept it by name', accepts: true, steps: ['3'] };
		s['read'] = { ...s['read'], findings: [one] };
		expect([...s.stale.keys()]).toEqual(['3']);
		expect(s.takesAccept(one)).toBe(true);
	});

	it('leaves no finding of replaced steps on the page once the project they were of is gone', async () => {
		const { app, s } = await start();
		s.superseded = [{ said: 'Wide', steps: ['1'], by: '2' }] as never;
		app.project.summary = project();
		await s.refresh();
		expect(s.superseded).toEqual([]);
	});

	it('marks every step of the one finding that brings them up to date as stale', async () => {
		const { s } = await start();
		s['read'] = { ...s['read'], findings: [{ ...s['read'].findings[0], action: 'Bring everything up to date', steps: ['3', '4'] }] };
		expect([...s.stale.keys()]).toEqual(['3', '4']);
	});

	it('asks the person before a signature is left not standing, and sends it again only with their yes', async () => {
		const sent: Record<string, unknown>[] = [];
		const refuse = async (params: Sent) => {
			sent.push(params as never);
			if (!(params as unknown as { void_signatures?: boolean }).void_signatures) throw new RequestError('refused', 'Test series 1 is signed', 'op.run', 'voids_signature' as never);
			return { views: [] };
		};
		const { s } = await start(refuse as never);
		const asked = vi.fn(() => false);
		vi.stubGlobal('confirm', asked);
		try {
			expect(await s.undoLast()).toBe(false);
			expect([sent.length, s.notDone]).toEqual([1, 'Test series 1 is signed']);
			asked.mockReturnValue(true);
			expect(await s.undoLast()).toBe(true);
			expect(sent.at(-1)).toMatchObject({ op: 'project.undo_last_step', void_signatures: true });
		} finally {
			vi.unstubAllGlobals();
		}
	});
});

describe('who is at the station', () => {
	it('is put where a form asks for a name, follows a change, and never takes the place of one that was typed', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')), undefined, STAGES);
		app.catalog = { operations: [...ops, ISSUE] } as never;
		app.person.answer('A. Person');
		s.signAs();
		expect(s.by).toBe('A. Person');
		s.openOp('project.accept_derivation_finding');
		expect(s.values.by).toBe('A. Person');
		app.person.answer('B. Person');
		s.signAs();
		expect([s.by, s.values.by]).toEqual(['B. Person', 'B. Person']);
		s.values.by = 'C. Person';
		s.by = 'C. Person';
		app.person.answer('A. Person');
		s.signAs();
		expect([s.by, s.values.by, runs]).toEqual(['C. Person', 'C. Person', []]);
	});
});

describe('another project opened in place of this one', () => {
	it('takes the last result and form with it, though its environment and event have the same names', async () => {
		const { app, s } = await make(project(...FULL));
		s.pickStage(1);
		s.result = { title: 'Of the first project', views: [] } as never;
		await s.refresh();
		expect(s.result).not.toBeNull();
		const was = app.analysis.request;
		app.analysis.request = vi.fn(async (method: string, params: never) => (method === 'project.open' ? { project: project(...FULL) } : was.call(app.analysis, method, params))) as never;
		await app.project.open('/tmp/second.hforge');
		await s.refresh();
		expect(s.result).toBeNull();
	});
});

describe('what the forms are answered with and sent', () => {
	const steps = (...numbers: string[]) => table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ...numbers.map((n) => [n, 'Combine', 'Derive Specification', DERIVE, '', `Made ${n}`, '']));
	const text = (name: string, more = {}) => ({ name, label: name, type: 'string', default: '', ...more });
	const ISSUING = { id: ISSUE.id, title: 'Issue Revision', params: [INSIDE, enumOf('specification', 'objects:specification', { default: '' }), text('name'), text('revises'), { name: 'with_open', label: 'Open', type: 'boolean', default: false }, { name: 'by', label: 'By', type: 'string' }] };
	const swap = (...views: View[]) => [...STAGES.filter((view) => !views.some((v) => v.view === 'table' && view.view === 'table' && v.columns.join() === view.columns.join())), ...views];

	it('keeps any of the steps of the revision before, and names those kept as the service reads them', async () => {
		const START = { id: 'project.start_derivation', title: 'Start Derivation', params: [enumOf('revises', 'objects:derivation_record', { default: '' }), text('steps_kept', { default: 'all', shown_when_given: 'revises' }), text('by', { shown_when_given: 'revises' })] };
		const { app, s, runs } = await make(project(...FULL, record('Record', 'A')), undefined, swap(steps('1', '2', '3', '4', '5')));
		app.catalog = { operations: [START] } as never;
		s.openOp(START.id);
		await s.readFollowed();
		s.keepStep('4', false);
		expect([s.values.steps_kept, [...s.kept!.out]]).toEqual(['1-3, 5', ['4']]);
		s.values.by = 'A. Person';
		await s.run();
		expect(runs[0].params).toMatchObject({ steps_kept: '1-3, 5' });
		for (const each of ['1', '2', '3', '5']) s.keepStep(each, false);
		expect(s.values.steps_kept).toBe('none');
	});

	it('opens Issue on what the service says it asks, offers what is in force to revise, and says open findings stay open', async () => {
		const asks = table(['Param', 'Opens with', 'Said'], ['specification', 'Spec', ''], ['name', 'Life Cruise 2', ''], ['revises', '', 'Life Cruise revision B; Roof, aft revision A'], ['with_open', '', '1 finding to look at is open']);
		const { app, s, runs } = await make(project(...FULL, specOf('Spec'), record('Record')), undefined, swap(asks));
		app.catalog = { operations: [...ops, ISSUING] } as never;
		s.stage = 2;
		s.openOp(ISSUE.id);
		expect(s.values).toMatchObject({ specification: 'Spec', name: 'Life Cruise 2', revises: '' });
		expect(s.formParams.map((p) => p.name)).toEqual(['specification', 'name', 'revises', 'by']);
		expect(s.formParams[2].options?.map((o) => o.value)).toEqual(['', 'Life Cruise', 'Roof, aft']);
		s['read'] = { ...s['read'], findings: [{ ...s['read'].findings[0], matters: 'Needs a look' }] };
		s.values = { ...s.values, by: 'A. Person', revises: 'Roof, aft' };
		await s.run();
		expect(runs, 'nothing is issued until the person says so').toEqual([]);
		s.knowing = true;
		await s.run();
		expect(runs[0].params).toEqual({ derivation: 'Record', specification: 'Spec', name: 'Life Cruise 2', revises: 'Roof, aft', by: 'A. Person', with_open: true });
	});

	it('stays on the derivation that was issued, whichever other is open', async () => {
		const open = project(...FULL, specOf('Spec'), record('Other'), record('Record'));
		const { app, s } = await make(open, () => ({ views: [], project: project(...FULL, specOf('Spec'), record('Other'), record('Record', 'A')) }));
		app.catalog = { operations: [...ops, ISSUE] } as never;
		expect(s.record?.name).toBe('Record');
		s.stage = 2;
		s.openOp(ISSUE.id);
		s.knowing = true;
		s.values = { ...s.values, specification: 'Spec', by: 'A. Person' };
		await s.run();
		expect([s.runError, s.record?.name, s.record?.derives?.revision]).toEqual([null, 'Record', 'A']);
	});

	it('asks whether a revision is issued though nothing was changed only where nothing was', async () => {
		const REPEATS = { ...ISSUING, params: [...ISSUING.params, { name: 'unchanged', label: 'Issue it though nothing was changed', type: 'boolean', default: false }] };
		const asks = (said: string) => table(['Param', 'Opens with', 'Said'], ['specification', 'Spec', ''], ['name', 'Life Cruise', ''], ['unchanged', '', said]);
		const issuing = async (said: string) => {
			const made = await make(project(...FULL, specOf('Spec'), record('Record')), undefined, swap(asks(said)));
			made.app.catalog = { operations: [...ops, REPEATS] } as never;
			made.s.stage = 2;
			made.s.openOp(ISSUE.id);
			return made;
		};
		expect((await issuing('')).s.formParams.map((p) => p.name)).not.toContain('unchanged');
		const { s, runs } = await issuing('Nothing was changed since Life Cruise, revision A');
		expect(s.formParams.map((p) => p.name)).toContain('unchanged');
		expect(s.notes.unchanged.text).toBe('Nothing was changed since Life Cruise, revision A.');
		s.values = { ...s.values, by: 'A. Person', unchanged: true };
		await s.run();
		expect(runs[0].params).toMatchObject({ unchanged: true });
	});

	it('says which derivation a form was filled in for, when another is the open one by then', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		s.values.margin_db = 6;
		app.project.summary = project(...FULL, record('Record'), record('Record 2'));
		await s.refresh();
		await s.run();
		expect((runs[0] as unknown as { derivation: unknown }).derivation).toEqual({ built_for: 'Record', open: 'Record 2' });
	});

	it('asks a shock\'s fields of a shock alone, and of another kind only where the form is told to read one', async () => {
		const REDUCE = { id: DERIVE, title: 'Reduce', params: [INSIDE, { ...text('spectrum'), type: 'enum', options: [{ value: '', label: 'By kind' }, { value: 'shock', label: 'Shock' }] }, { name: 'q', label: 'Q', type: 'number', default: 10, event_kinds: ['shock'] }, { name: 'frame_s', label: 'Frame', type: 'number', default: 0, event_kinds: ['random', 'sine'] }] };
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [REDUCE] } as never;
		s.openOp(DERIVE);
		expect(s.formParams.map((p) => p.name)).toEqual(['spectrum', 'frame_s']);
		s.values.spectrum = 'shock';
		expect(s.formParams.map((p) => p.name)).toEqual(['spectrum', 'q']);
	});

	it('needs the unit of a source that states none, and says so before Apply', async () => {
		const ADD = { id: 'project.add_environment_source', title: 'Add Source', params: [enumOf('source', 'objects:psd'), text('data_unit')] };
		const { app, s } = await make(project(...FULL), undefined, swap(table(['Object'], ['Other'])));
		app.catalog = { operations: [ADD] } as never;
		s.openOp(ADD.id);
		s.values.source = 'Other';
		expect([s.values.source, s.required.includes('data_unit')]).toEqual(['Other', true]);
		expect(s.problems.data_unit).toContain('states no unit');
		s.values.data_unit = 'g^2/Hz';
		expect(s.problems.data_unit).toBeUndefined();
	});

	it('opens the form that says two channels are one on the pairs the service found', async () => {
		const SAME = { id: 'project.same_channels', title: 'Same Channels', params: [enumOf('source', 'objects:psd'), text('pairs', { multiline: true }), text('by')] };
		const { app, s } = await make(project(...FULL, record('Record')), undefined, swap(table(['Source', 'Its name', "The project's name", 'As in'], ['Flight 1', 'VIB Z', 'Vib_Z', 'Flight 2'], ['Flight 1', 'VIB X', 'Vib_X', 'Flight 2'])));
		app.catalog = { operations: [...ops, SAME] } as never;
		expect(s.alikeChannels.map((each) => [each.source, each.pairs.length])).toEqual([['Flight 1', 2]]);
		s.openSame('Flight 1');
		expect(s.values).toMatchObject({ source: 'Flight 1', pairs: 'VIB Z = Vib_Z\nVIB X = Vib_X' });
	});

	it('offers a test only what is issued, and nothing in its place where nothing is', async () => {
		const TO = { id: 'project.issue_to_random', title: 'Issue to Random', params: [enumOf('specification', 'objects:specification', { issued: true })] };
		const { app, s, runs } = await make(project(...FULL, specOf('Spec'), specOf('Spec 2'), specOf('Draft'), record('Record', 'B')));
		app.catalog = { operations: [TO] } as never;
		s.openOp(TO.id);
		expect([s.formParams[0].options?.map((o) => o.value), s.values.specification]).toEqual([['Spec', 'Spec 2'], 'Spec 2']);
		s.planned = [];
		s.openOp(TO.id);
		expect([s.formParams[0].options, s.values.specification]).toEqual([[], '']);
		await s.run();
		expect(runs).toEqual([]);
	});

	it('combines whole events in place of sources, and lists only those with a matrix', async () => {
		const REF = { id: DERIVE, title: 'Reference', params: [enumOf('source', 'objects:psd', { default: '' }), text('more'), text('combine_events', { multiline: true }), INSIDE] };
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		const before = app.analysis.request;
		app.analysis.request = vi.fn(async (method: string, params: never) => (method === 'project.suggest_events' ? { reason: 'Landing: no current matrix.', events: [{ event: 'Cruise', seconds: 7200, matrices: ['M 1'], derivations: [] }, { event: 'Landing', seconds: 1, matrices: [], derivations: [] }] } : before(method, params))) as never;
		app.catalog = { operations: [REF] } as never;
		s.openOp(DERIVE);
		await s.readEvents();
		expect(s.choices.combine_events.options).toEqual([{ value: 'Cruise', label: 'Cruise, 2 h (7,200 s): M 1' }]);
		s.picked = [];
		await s.run();
		expect([runs, s.runError]).toEqual([[], 'Pick at least one source.']);
		s.values.combine_events = 'Cruise';
		await s.run();
		expect(runs[0].params).toEqual({ combine_events: 'Cruise', derivation: 'Record' });
	});

	it('fills one form in for every matrix of the event, and lists no spectrum without its cross terms', async () => {
		const MAP = { id: DERIVE, title: 'Map', params: [enumOf('source', 'objects:psd', { label: 'Field matrix, at the gauges' }), text('more'), text('bands'), text('combine_events'), INSIDE] };
		const { app, s, runs } = await make(project(...FULL.map((o) => (o.kind === 'psd' ? { ...o, records: o.name === 'Model' ? 3 : 9 } : o)), record('Record')));
		app.catalog = { operations: [MAP] } as never;
		s.openOp(DERIVE);
		expect([s.readsMatrices, s.readable.map((each) => each.object), s.picked]).toEqual([true, ['Flight 1', 'Flight 2'], ['Flight 1', 'Flight 2']]);
		s.values.combine_events = 'Cruise';
		await s.run();
		expect(runs[0].params, 'what the app ticked is not combined beside the events a person named').toEqual({ combine_events: 'Cruise', derivation: 'Record' });
		s.values = { ...s.values, combine_events: '', bands: '20-100' };
		await s.run();
		expect(runs[1].params).toEqual({ source: 'Flight 1', more: 'Flight 2', bands: '20-100', derivation: 'Record' });
	});

	it('opens a number that has no default blank, needs it, and sends none that may be left blank', async () => {
		const SIGN = { id: 'project.new_tailoring_policy', title: 'Sign', params: [{ name: 'margin_db', label: 'Margin', type: 'number' }, { name: 'deepest_db', label: 'Deepest notch', type: 'number', min: 0 }] };
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [SIGN] } as never;
		s.openOp(SIGN.id);
		expect([s.values.margin_db, s.required, Object.keys(s.errors)]).toEqual([undefined, ['margin_db'], ['margin_db']]);
		await s.run();
		expect(runs).toEqual([]);
		s.values.margin_db = 0;
		s.values.deepest_db = Number.NaN;
		await s.run();
		expect(runs[0].params, 'a depth of 0 dB would forbid every notch in the name of who signs').toEqual({ margin_db: 0 });
	});

	it('marks what the app picked as DEFAULT until a person changes it', async () => {
		const { s } = await make(project(...FULL, specOf('Spec'), record('Record')));
		s.openOp(SCALE);
		expect(s.notes.specification).toMatchObject({ lead: 'DEFAULT.' });
		s.openOp(DERIVE);
		expect(s.pickedByApp).toBe(true);
		s.togglePicked('Model');
		expect(s.pickedByApp).toBe(false);
		s.openOp(SCALE, { specification: 'Spec' });
		expect(s.notes.specification, 'given by a press').toBeUndefined();
	});

	it('draws the matrix a run made with its result, and nothing where none was made', async () => {
		const matrix = { name: 'Matrix', kind: 'psd', source: 'SIM', records: 4 };
		const { app, s } = await make(project(...FULL, record('Record')), () => ({ views: [table(['A'], ['1'])], project: project(...FULL, matrix as never, record('Record')) }));
		const before = app.analysis.request;
		const read: unknown[] = [];
		app.analysis.request = vi.fn(async (method: string, params: Record<string, unknown>) => (['view.data', 'object.records', 'project.view'].includes(method) && read.push([method, params]), before(method, params))) as never;
		s.openOp(DERIVE);
		await s.run();
		expect(s.result).not.toBeNull();
		expect(vi.mocked(app.analysis.request).mock.calls.some(([, params]) => JSON.stringify(params ?? {}).includes('"Matrix"'))).toBe(true);
	});

	it('draws the matrix of a step that was done again in place, by what the record says it made', async () => {
		const REDUCE = { id: DERIVE, title: 'Reduce', params: [enumOf('source', 'objects:psd'), text('more'), INSIDE] };
		const step = table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Reduce', DERIVE, 'Flight 1, Flight 2', 'Matrix', '']);
		const objects = [...FULL, { ...psd('Matrix'), records: 4 }, record('Record')];
		const { app, s } = await make(project(...objects), () => ({ views: [table(['A'], ['1'])], project: project(...objects) }), swap(step));
		app.catalog = { operations: [REDUCE] } as never;
		s.openOp(DERIVE);
		await s.run();
		await s.refresh();
		expect(s.madeAll).toEqual(['Matrix']);
	});

	it('offers a folder of only the references this derivation made', async () => {
		const made = (name: string, by: string) => ({ name, kind: 'specification', groups: [], made_in: [by] });
		const { app, s } = await make(project(...FULL, made('Mine', 'Record'), made('Theirs', 'Another'), record('Record')));
		const folder = { id: 'project.write_reference_folder', title: 'Write Reference Folder', workspace: 'specify', summary: '', outputs: ['reading'], params: [enumOf('derivation', 'objects:derivation_record'), enumOf('specification', 'objects:specification'), { name: 'folder', label: 'New folder', type: 'string' }] };
		app.catalog = { operations: [...ops, folder] } as never;
		s.openOp('project.write_reference_folder');
		expect(s.formParams.find((p) => p.name === 'specification')?.options?.map((o) => o.value)).toEqual(['Mine']);
	});

	it('opens the form a finding names, at its stage and filled in, and runs nothing', async () => {
		const opens = JSON.stringify([{ label: 'Derive', operation: DERIVE, stage: 'combine', params: { derivation: 'Record', source: 'Flight 2' } }]);
		const [found] = readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it', 'Opens'], ['Shape', 'Needs a look', 'Profile higher over its limit than wanted', 'Band the spectrum', opens])]);
		const { s, runs } = await make(project(...FULL, record('Record')));
		s.pickStage(0);
		const ran = runs.length;
		s.openNamed(found.opens[0]);
		expect([s.stage, s.opId, s.values.source]).toEqual([1, DERIVE, 'Flight 2']);
		expect(runs.slice(ran).filter((each) => each.op === DERIVE)).toEqual([]);
		expect(readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it'], ['Shape', 'Note', 'Few', ''])])[0].opens).toEqual([]);
	});

	it('has a file imported beside the form that takes out a source the project does not hold', async () => {
		const opens = JSON.stringify([{ label: 'Remove Source', operation: 'project.remove_environment_source', stage: 'sources', params: { environment: 'Life', event: 'Cruise', name: 'Flight 2' } }]);
		const read = (given: string) => readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it', 'Opens'], ['Sources', 'Blocks issue', 'Flight 2 is not in the project', 'Import it again', given])])[0];
		const { s } = await make(project(...FULL, record('Record')));
		expect([s.lacksSource(read(opens)), s.lacksSource(read(''))]).toEqual([true, false]);
	});

	it('goes to the derivation that blocks this one, though it is of another event', async () => {
		const { s } = await make(project(...FULL, record('Record'), { ...record('Landing Matrix'), derives: { environment: 'Life', event: 'Landing', revision: null } }));
		const finding = { ...s['read'].findings[0], said: 'Landing Matrix, which made Matrix, is itself blocked by 2 findings' };
		expect([s.derivationOf(finding), s.derivationOf({ ...finding, said: 'Record: spikes' })]).toEqual(['Landing Matrix', null]);
		s.openDerivation('Landing Matrix');
		expect([s.event?.name, s.record?.name]).toEqual(['Landing', 'Landing Matrix']);
	});

	it('says how far a run has got and stops it on request', async () => {
		const heard: Record<string, (data: never) => void> = {};
		const made = await make(project(...FULL, record('Record')));
		const app = made.app;
		app.analysis.on = ((topic: string, fn: never) => ((heard[topic] = fn), () => {})) as never;
		const s = new SpecifyState(app);
		s.running = true;
		heard['op.progress']({ op: DERIVE, done: 1, total: 4 } as never);
		expect(s.progress).toEqual({ done: 1, total: 4 });
		const asked = vi.fn(async () => ({}));
		app.analysis.request = asked as never;
		await s.cancel();
		expect([asked.mock.calls, s.cancelling]).toEqual([[['op.cancel', {}]], true]);
	});

	it('says how far a suggestion has got, and stops it on request with the form as it was', async () => {
		const heard: Record<string, (data: never) => void> = {};
		const COUNTS = 'project.suggest_breakpoints';
		const made = await make(project(...FULL, record('Record')));
		const app = made.app;
		app.catalog = { operations: [...ops, { id: 'project.count', title: 'Count', params: [{ name: 'most', label: 'Most', type: 'integer', default: 5, suggest: COUNTS }] }] } as never;
		app.analysis.on = ((topic: string, fn: never) => ((heard[topic] = fn), () => {})) as never;
		const s = new SpecifyState(app);
		await s.refresh();
		s.openOp('project.count', {});
		let stop: (why: Error) => void = () => {};
		const asked: string[] = [];
		app.analysis.request = ((method: string) => {
			asked.push(method);
			return method === COUNTS ? new Promise((_, no) => (stop = no)) : Promise.resolve({});
		}) as never;
		const working = s.suggest();
		heard['op.progress']({ op: DERIVE, done: 1, total: 2 } as never);
		expect(s.progress, 'the progress of something else is not of this').toBeNull();
		heard['op.progress']({ op: COUNTS, done: 1, total: 4 } as never);
		expect(s.progress).toEqual({ done: 1, total: 4 });
		await s.cancel();
		expect([asked, s.cancelling]).toEqual([[COUNTS, 'op.cancel'], true]);
		stop(new RequestError('refused', 'it was cancelled; the project is as it was', COUNTS));
		await working;
		expect([s.suggesting, s.cancelling, s.progress, s.offers, s.values.most, s.runError]).toEqual([false, false, null, null, 5, 'it was cancelled; the project is as it was']);
	});

	it('says where each point suggested is, in the length unit on display', () => {
		const place = { node: '12', xyz: [0.0254, 0, 0.0508], on: 'Deck', named: 'Mount A', distance: 0.127 };
		expect(placeSaid(place, { unit: 'in', to_si: 0.0254 })).toBe('Node 12, on Deck, at 1, 0, 2 in, 5 in from Mount A');
		expect(placeSaid({ ...place, on: '', named: '', distance: null }, null)).toBe('Node 12, at 0.0254, 0, 0.0508 m');
	});

	it('opens on a level this derivation made, and on none where it made none', async () => {
		const SHAPE = 'project.shape_profile';
		const { app, s } = await make(project(...FULL, specOf('Spec'), record('Record')));
		const shape = { id: SHAPE, title: 'Shape', params: [enumOf('limit', 'objects:psd')], previews: true };
		app.catalog = { ...app.catalog, operations: [...app.catalog!.operations, shape] } as never;
		s.openOp(SHAPE);
		expect(s['steps'].flatMap((each) => each.makes)).not.toContain('Flight 1');
		expect(s.values.limit).toBe('');
	});

	it('asks a preview again in the units chosen, and leaves an answer that was applied in its own', async () => {
		const { app, s, runs } = await make(project(...FULL, specOf('Spec'), record('Record')), () => ({ views: [table(['A'], ['1'])] }), swap(table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'In work', '', SCALE, ''])));
		app.units.name = 'SI';
		s.openOp(SCALE);
		await s.run(true);
		s.unitsChanged(null, {});
		await vi.waitFor(() => expect(runs).toHaveLength(2));
		expect(runs[1]).toMatchObject({ op: SCALE, preview: true });
		await vi.waitFor(() => expect(s.running).toBe(false));
		await s.run();
		expect(s.result?.units).toBe('SI');
		s.unitsChanged(null, {});
		await new Promise((done) => setTimeout(done));
		expect(runs).toHaveLength(3);
	});
});

describe('a form that puts nothing wrong before a person', () => {
	const REMOVE = { id: 'project.remove_environment_source', title: 'Remove Source', params: [ENVIRONMENT, EVENT, { name: 'name', label: 'Source', type: 'string' }] };
	const CHANGED = { id: 'project.answer_changed_source', title: 'Changed Source', params: [INSIDE, { name: 'source', label: 'Source', type: 'string' }, { name: 'text', label: 'In your words', type: 'string', default: '' }] };
	const WITHDRAW = { id: 'project.withdraw_acceptance', title: 'Withdraw Acceptance', params: [INSIDE, { name: 'finding', label: 'Finding accepted', type: 'string' }, { name: 'accepted_by', label: 'Accepted by', type: 'string', default: '' }] };
	const REPORT = { id: 'project.derive_other', title: 'Other', params: [enumOf('model', 'objects:psd')] };
	const more = async (summary: ProjectSummary, answer?: (sent: Sent) => unknown, stages?: View[]) => {
		const made = await make(summary, answer, stages);
		made.app.catalog = { operations: [...ops, ...[REMOVE, CHANGED, WITHDRAW, REPORT].map((o) => ({ workspace: 'specify', summary: '', outputs: ['table'], ...o }))] } as never;
		return made;
	};

	it('opens Add Source on no source, for the first there is may be another event\'s', async () => {
		const { s, runs } = await more(project(...FULL));
		s.openAtSources('project.add_environment_source');
		expect(s.values.source).toBe('');
		s.values.source_class = 'field';
		await s.run();
		expect([runs, Object.keys(s.errors)]).toEqual([[], ['source']]);
	});

	it('opens a list of objects on what this derivation made or on nothing, never on the first of the project', async () => {
		const { s } = await more(project(...FULL));
		s.openOp(REPORT.id);
		expect(s.values.model).toBe('');
	});

	it('lists the sources of the event where one is named, and what was accepted where that is', async () => {
		const accepted = [{ finding: 'Spikes [0a1b2c3d]', by: 'A. Person', text: '', at: '2026-12-24T00:00:00Z' }, { finding: 'Spikes [0a1b2c3d]', by: 'B. Person', text: '', at: '2026-12-24T00:00:00Z' }];
		const held = record('Record') as { derives: Record<string, unknown> };
		held.derives.accepted = accepted;
		const { s } = await more(project(...FULL, held));
		const listed = (id: string, name: string) => {
			s.openOp(id);
			const p = s.formParams.find((each) => each.name === name)!;
			return [p.type, p.options?.map((o) => o.value)];
		};
		expect(listed(REMOVE.id, 'name')).toEqual(['enum', ['Flight 1', 'Flight 2', 'Model']]);
		expect(s.values.name, 'and picks none').toBe('');
		expect(listed(CHANGED.id, 'source')).toEqual(['enum', ['Flight 1', 'Flight 2', 'Model']]);
		expect(listed(WITHDRAW.id, 'finding')).toEqual(['enum', ['Spikes [0a1b2c3d]']]);
		s.values.finding = 'Spikes [0a1b2c3d]';
		expect(s.formParams.find((p) => p.name === 'accepted_by')?.options?.map((o) => o.value)).toEqual(['', 'B. Person', 'A. Person']);
	});

	it('lists the open findings where Accept a Finding names them', async () => {
		const { s } = await more(project(...FULL, record('Record')));
		s.openOp('project.accept_derivation_finding');
		expect(s.choices.finding.options.map((o) => o.value)).toEqual(['Spikes', 'Step 1 rests on what has changed']);
	});
});

describe('a finding of stale steps', () => {
	it('is not offered Accept, which would leave them stale, but where the step cannot be done again', async () => {
		const { s } = await make(project(...FULL, record('Record')));
		const finding = { ...s.allFindings[0], accepts: true };
		expect(s.takesAccept(finding)).toBe(true);
		expect(s.takesAccept({ ...finding, finding: STALE, steps: ['1'] })).toBe(false);
		expect(s.takesAccept({ ...finding, action: 'Bring everything up to date', steps: ['1'] })).toBe(false);
		expect(s.takesAccept({ ...finding, accepts: false })).toBe(false);
		s['read'] = { ...s['read'], steps: [{ ...s['read'].steps[0], number: '3', notAgain: 'It was recorded by hand' }] };
		expect(s.takesAccept({ ...finding, finding: STALE, steps: ['3'] })).toBe(true);
	});
});

describe('what was said of one derivation', () => {
	it('goes with it when another event or derivation is chosen', async () => {
		const { s } = await make(project(...FULL, record('Record'), record('Record 2')));
		const say = () => Object.assign(s, { settledSaid: 'Accepted: the finding is settled.', findingError: 'refused', sheetError: 'refused', renamed: 'Record 1 is now 2X+.' });
		const said = () => [s.settledSaid, s.findingError, s.sheetError, s.renamed];
		say();
		s.pickRecord('Record');
		expect(said()).toEqual(['', null, null, '']);
		say();
		s.pickEvent('Landing');
		expect(said()).toEqual(['', null, null, '']);
	});
});

describe('the form after an undo', () => {
	const UNDO = { id: 'project.undo_last_step', title: 'Undo Last Step', params: [INSIDE] };
	const margin = (value: string) => STAGES.map((view, i) => (i === 4 ? table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name', 'Param'], ['1', 'Margin', value, 'PERSON', '', 'margin_db'], ['1', 'Source', 'Flight 1', 'PERSON', '', 'source']) : view));
	const stood = async () => {
		const stages = margin('6');
		const { app, s } = await make(project(...FULL, record('Record')), () => ({ views: [], project: project(...FULL, record('Record')) }), stages);
		app.catalog = { operations: [...ops, UNDO] } as never;
		s.pickStage(1);
		s.doStepAgain('1');
		s.values.margin_db = 9;
		await s.run();
		// done again: the record now has the new value
		stages.splice(0, stages.length, ...margin('9'));
		await s.refresh();
		return { app, s, stages };
	};

	it('shows the values the step is back to, and not the ones taken back', async () => {
		const { s, stages } = await stood();
		expect(s.values.margin_db).toBe(9);
		stages.splice(0, stages.length, ...margin('6'));
		await s.undoLast();
		await s.refresh();
		expect([s.values.margin_db, s.again?.number]).toEqual([6, '1']);
	});

	it('opens on the values in use, and asks before it takes the place of their step', async () => {
		const { app, s } = await make(project(...FULL, record('Record')), undefined, margin('6'));
		s.pickStage(1);
		s.openOp(DERIVE);
		expect([s.values.margin_db, s.picked, s.again?.number, s.inUse]).toEqual([6, ['Flight 1'], '1', true]);
		await s.run();
		const calls = vi.mocked(app.analysis.request).mock.calls as unknown as [string, { op: string; ask_replace?: boolean }][];
		expect(calls.map(([, sent]) => sent).findLast((sent) => sent?.op === DERIVE)?.ask_replace).toBe(true);
		// Start Over gives the defaults, and a form a person opened to do the step again asks nothing
		s.reset();
		expect([s.again, s.inUse]).toEqual([null, false]);
		s.doStepAgain('1');
		expect([s.again?.number, s.inUse]).toEqual(['1', false]);
	});

	const CHECK = { id: 'project.check_feasibility', title: 'Check Feasibility', params: [enumOf('specification', 'objects:specification'), INSIDE] };
	const checked = async (more: View[] = [], op = CHECK) => {
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'Done', '', '', ''], ['Combine', 'Done', '', `${DERIVE}, project.tailor_reference`, ''], ['Check and issue', 'Not started', '', CHECK.id, '']), ...margin('6').slice(1, 3), table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Derive', DERIVE, 'Flight 1', 'Spec', ''], ['2', 'Check and issue', 'Check', CHECK.id, 'Spec', '', '']), table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name', 'Param'], ['2', 'Specification', 'Spec', 'PERSON', '', 'specification']), ...more];
		const { app, s } = await make(project(...FULL, specOf('Theirs'), specOf('Spec'), specOf('Spec (2)'), record('Record')), undefined, stages);
		app.catalog = { operations: [...ops, op] } as never;
		return s;
	};

	it('opens a check done again on what took the place of what it read', async () => {
		const s = await checked([table(['Step', 'It read', 'Now'], ['2', 'Spec', 'Spec (2)'])]);
		s.doStepAgain('2');
		expect([s.values.specification, s.again?.number]).toEqual(['Spec (2)', '2']);
	});

	it('opens a check from the list on what would be issued', async () => {
		const s = await checked([table(['Specification', 'Name', 'Revision', 'Duration'], ['Spec (2)', 'Life Cruise', 'B', '60 s'])]);
		s.stage = 2;
		s.openOp(CHECK.id);
		expect(s.values.specification).toBe('Spec (2)');
	});

	it('offers a tailoring only the levels the derivation in hand made', async () => {
		const FILL = { ...CHECK, id: 'project.tailor_reference', title: 'Fill Cross Terms' };
		const s = await checked([], FILL);
		s.stage = 1;
		s.openOp(FILL.id);
		expect(s.formParams.find((p) => p.name === 'specification')?.options?.map((o) => o.value)).toEqual(['Spec']);
	});

	it('shows the values in use, and not the defaults, after everything is brought up to date', async () => {
		const stages = margin('6');
		const { app, s } = await make(project(...FULL, record('Record')), () => ({ views: [], project: project(...FULL, record('Record')) }), stages);
		app.catalog = { operations: [...ops, { id: 'project.bring_up_to_date', title: 'Bring Up to Date', params: [INSIDE] }] } as never;
		s.pickStage(1);
		s.openOp(DERIVE);
		await s.run();
		// the step that was run again is told by what it made, which is new
		stages.splice(3, 1, table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Derive', DERIVE, 'Flight 1', 'Spec (2)', '']));
		await s.bringUpToDate();
		await s.refresh();
		expect(s.values.margin_db).toBe(6);
	});

	it('follows the values in use while nothing was typed, and keeps what was', async () => {
		const stages = margin('6');
		const { s } = await make(project(...FULL, record('Record')), undefined, stages);
		s.pickStage(1);
		s.openOp(DERIVE);
		stages.splice(0, stages.length, ...margin('9'));
		await s.refresh();
		expect(s.values.margin_db).toBe(9);
		s.values.margin_db = 4;
		stages.splice(0, stages.length, ...margin('7'));
		await s.refresh();
		expect(s.values.margin_db).toBe(4);
	});

	it('takes the list of what would run away once the project is another', async () => {
		const { app, s } = await make(project(...FULL, record('Record')), undefined, margin('6'));
		Object.assign(s, { flow: { preview: true, sentence: '', ran: [], stopped: '', why: '', supplies: '', finding: '', found: [], unread: '' }, flowOf: app.project.summary });
		await s.refresh();
		expect(s.flow).not.toBeNull();
		app.project.apply(project(...FULL, record('Record')));
		await s.refresh();
		expect(s.flow).toBeNull();
	});

	it('keeps what was typed after the run that was undone', async () => {
		const { s, stages } = await stood();
		s.values.margin_db = 4;
		stages.splice(0, stages.length, ...margin('6'));
		await s.undoLast();
		await s.refresh();
		expect(s.values.margin_db).toBe(4);
	});

	it('is no longer of a step that is gone', async () => {
		const { s, stages } = await stood();
		stages.splice(0, stages.length, ...STAGES.filter((_, i) => i < 3));
		await s.undoLast();
		await s.refresh();
		expect(s.again).toBeNull();
		// nor does it hold what that step was run with
		const now = s.values.margin_db;
		s.reset();
		expect([now, now === 9]).toEqual([s.values.margin_db, false]);
	});
});

describe('the progress of a press that runs several steps', () => {
	it('is a share only where the service counts all of them, and names the step it is at', async () => {
		const BRING = { id: 'project.bring_up_to_date', title: 'Bring Up to Date', params: [INSIDE] };
		let answer: (value: unknown) => void = () => {};
		const { app, s } = await make(project(...FULL, record('Record')), () => new Promise((done) => (answer = done)));
		app.catalog = { operations: [...ops, BRING] } as never;
		const tell = (data: Record<string, unknown>) => app.analysis['handlers'].get('op.progress')?.forEach((heard) => heard(data, null as never));
		const run = s.bringUpToDate();
		tell({ op: BRING.id, done: 5, total: 5 });
		expect(s.progress, 'one step at its end is not the whole at its end').toEqual({ done: 0, total: -1 });
		tell({ op: BRING.id, done: 40, total: 300, doing: 'Step 4, Reduce Data (1 of 3)' });
		expect(s.progress).toEqual({ done: 40, total: 300, doing: 'Step 4, Reduce Data (1 of 3)' });
		tell({ op: BRING.id, done: 120, total: 300, step: 'Step 5, Shape Profile' });
		expect(s.progress).toEqual({ done: 120, total: 300, doing: 'Step 5, Shape Profile' });
		answer({ views: [] });
		await run;
		expect(s.progress).toBeNull();
	});
});

describe('an operation run again on what it read before', () => {
	const words = 'Step 1, Derive Specification, was done before on Flight 1. Run it again and replace step 1?';
	const sentTo = (app: AppState) => (app.analysis.request as ReturnType<typeof vi.fn>).mock.calls.filter(([method, sent]) => method === 'op.run' && sent.op === DERIVE).map(([, sent]) => sent);
	async function asked() {
		let refuse = true;
		const made = await make(project(...FULL, record('Record')), () => {
			if (refuse) throw new RequestError('refused', words, 'op.run', 'replaces_step' as never, { step: 1, operation: DERIVE, title: 'Derive Specification', reads: ['Flight 1'] });
			return { views: [] };
		});
		made.s.pickStage(1);
		made.s.openOp(DERIVE);
		await made.s.run();
		return { ...made, allow: () => (refuse = false) };
	}
	it('asks before the step is replaced, and is sent as meant after one press', async () => {
		const { app, s, allow } = await asked();
		expect(sentTo(app)[0].ask_replace).toBe(true);
		expect(s.replacing).toBe('1');
		expect(s.runError).toBe(words);
		allow();
		await s.replaceStep();
		expect(sentTo(app)).toHaveLength(2);
		expect(sentTo(app)[1]).not.toHaveProperty('ask_replace');
		expect(s.replacing).toBe('');
	});
	it('is asked again once the form is changed', async () => {
		const { app, s } = await asked();
		s.values.margin_db = 3;
		s.edit('margin_db');
		expect(s.replacing).toBe('');
		await s.run();
		expect(sentTo(app)[1].ask_replace).toBe(true);
	});
	it('is not asked of a step a person opened to do again', async () => {
		const { app, s } = await make(project(...FULL, record('Record')));
		s.doStepAgain('1');
		s.picked = ['Flight 1'];
		await s.run();
		expect(sentTo(app)[0]).not.toHaveProperty('ask_replace');
	});
});

describe('what the stages say of files and of the issue', () => {
	const more = [
		table(['Source', 'File', 'What to do'], ['Flight 1', '/data/flight1.unv', 'Import the file again']),
		table(['Specification', 'Name', 'Revision', 'Overall level', 'Duration', 'Against'], ['Spec', 'Cruise Random', 'B', '6.1 g rms', '60 s', 'Against revision A: overall level +1.00 dB'])
	];
	it('is read by its columns', () => {
		const read = readStages([...STAGES, ...more]);
		expect(read.changedFiles).toEqual([{ source: 'Flight 1', file: '/data/flight1.unv', todo: 'Import the file again' }]);
		expect(read.toIssue).toEqual([{ specification: 'Spec', name: 'Cruise Random', revision: 'B', level: '6.1 g rms', duration: '60 s', against: 'Against revision A: overall level +1.00 dB' }]);
		expect(readStages(STAGES)).toMatchObject({ changedFiles: [], toIssue: [] });
	});
});

describe('a form opened while the stages are read', () => {
	it('is not run on the sources known from before, and says what it waits for', async () => {
		const { app, s, runs } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		s.openOp(DERIVE);
		expect(s.waitsForStages).toBe(false);
		app.project.summary = project(...FULL, record('Record'));
		expect(s.waitsForStages).toBe(true);
		await s.run();
		expect(runs).toEqual([]);
		await s.refresh();
		expect(s.waitsForStages).toBe(false);
	});
});

describe('a form opened while the step before it still runs', () => {
	const SCREENING = { id: 'project.screen_data', title: 'Screen Data', params: [enumOf('source', 'objects:psd', { default: '' }), { name: 'more', label: 'With', type: 'string', default: '' }, INSIDE] };
	const screened = table(['Object', 'Of', 'Class', 'Step'], ['Flight 1', 'Flight 1', 'field', ''], ['Flight 1 Screened', 'Flight 1', 'field', '1'], ['Flight 2', 'Flight 2', 'lab', ''], ['Model', 'Model', 'model', '']);
	async function leftRunning() {
		let end = (_answer: unknown) => {};
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'Done', '', 'project.start_derivation', ''], ['Screen', 'In work', '', 'project.screen_data', ''], ['Reduce', 'Not started', '', DERIVE, '']), ...STAGES.slice(2, 3)];
		const { app, s } = await make(project(...FULL, record('Record')), () => new Promise((resolve) => (end = resolve)), stages);
		app.catalog = { operations: [...ops, { ...ops[0], ...SCREENING }] } as never;
		s.pickStage(1);
		s.openOp('project.screen_data');
		const ran = s.run();
		await vi.waitFor(() => expect(s.running).toBe(true));
		s.pickStage(2);
		s.openOp(DERIVE);
		const ended = async () => {
			stages[1] = screened;
			end({ views: [], project: project(...FULL, psd('Flight 1 Screened'), record('Record')) });
			await ran;
			await s.refresh();
		};
		return { s, ended };
	}
	it('says so, and reads what that step made once it ends', async () => {
		const { s, ended } = await leftRunning();
		expect(s.picked).toEqual(['Flight 1', 'Flight 2']);
		expect(s.stillMaking).toBe('Screen Data');
		await ended();
		expect(s.stillMaking).toBe('');
		expect([...s.picked].sort()).toEqual(['Flight 1 Screened', 'Flight 2']);
	});
	it('keeps the sources a person picked meanwhile', async () => {
		const { s, ended } = await leftRunning();
		s.picked = ['Flight 2'];
		s.edit('source');
		await ended();
		expect(s.picked).toEqual(['Flight 2']);
	});
});

describe('a pair of channels with no signal in common', () => {
	const SCREEN = { id: 'project.screen_data', title: 'Screen Data', params: [enumOf('source', 'objects:psd', { default: '' }), { name: 'more', label: 'With', type: 'string', default: '' }, { name: 'shared', label: 'Channels with one signal', type: 'string', default: '', multiline: true, columns: [{ label: 'Channel' }, { label: 'Channel with the same signal' }] }, INSIDE] };
	const PAIR = [table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'], ['Screen', 'Needs a look', 'No shared signal', '', 'Name another pair', 'Yes', '', 'Flight 1', '2', 'Name Another Pair'])];
	it('is named in the form that screens, on the channels of the record, and not applied', async () => {
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'Done', '', 'project.start_derivation', ''], ['Screen', 'In work', '', 'project.screen_data, project.apply_finding_action', '']), ...STAGES.slice(2, 3)];
		const { app, s, runs } = await make(project(...FULL, record('Record')), undefined, stages);
		const action = { name: 'action', label: 'Action', type: 'enum', options: [{ value: 'mask', label: 'Mask' }, { value: 'name_another_pair', label: 'Name Another Pair' }] };
		app.catalog = { operations: [...ops.filter((o) => o.id !== 'project.apply_finding_action'), { ...ops[0], params: [ops[0].params[0], action] }, SCREEN] } as never;
		const [finding] = readFindings(PAIR);
		expect(s.actionsFor(finding).map((each) => each.value)).toEqual(['name_another_pair']);
		await s.applyAction(finding, 'name_another_pair');
		expect(runs).toEqual([]);
		expect(s.opId).toBe('project.screen_data');
		expect(s.picked).toContain('Flight 1');
		const was = app.analysis.request;
		app.analysis.request = vi.fn(async (method: string, sent: never) => (method === 'project.children' ? { kind: 'channels', channels: [{ dof: '1Z+' }, { dof: '2Z+' }] } : was.call(app.analysis, method, sent))) as never;
		await s.readRecords();
		expect(s.choices.shared.options.map((o) => o.value)).toEqual(['1Z+', '2Z+']);
		s.openOp('project.apply_finding_action');
		expect(s.formParams.find((p) => p.name === 'action')!.options!.map((o) => o.value), 'it is done by screening again').toEqual(['mask']);
	});
});

describe('the channel a response is held at', () => {
	it('is one of the frequency response picked, and not of the profile', async () => {
		const NOTCH = { id: 'project.notch_sine', title: 'Notch', params: [enumOf('source', 'objects:psd', { default: '' }), enumOf('function', 'objects:frf', { default: '' }), { name: 'channel', label: 'Limited channel', type: 'string', default: '' }, INSIDE] };
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, NOTCH] } as never;
		s.openOp(NOTCH.id);
		const was = app.analysis.request;
		app.analysis.request = vi.fn(async (method: string, sent: { name: string }) => (method === 'project.children' ? { kind: 'channels', channels: [{ dof: sent.name === 'FRF' ? '5Z+' : '1Z+' }] } : was.call(app.analysis, method, sent as never))) as never;
		s.values = { ...s.values, source: 'Flight 1', function: '' };
		await s.readRecords();
		expect(s.choices.channel).toBeUndefined();
		s.values = { ...s.values, function: 'FRF' };
		await s.readRecords();
		expect(s.choices.channel.options.map((o) => o.value)).toEqual(['5Z+']);
	});
});

describe('a value kept from an earlier step', () => {
	const LIMIT = 'project.limit_shocks';
	const OPS = [
		{ id: LIMIT, title: 'Shock Limit', workspace: 'specify', summary: '', outputs: ['table'], previews: true, params: [enumOf('source', 'objects:psd'), { name: 'more', label: 'More', type: 'string', default: '' }, { name: 'q', label: 'Q', type: 'number', default: 10, optional: true }, { name: 'per_octave', label: 'Grid', type: 'enum', options: [{ value: 6, label: '1/6' }, { value: 12, label: '1/12' }] }, { name: 'rise_db', label: 'Rise', type: 'number', default: 20 }, { name: 'threshold', label: 'Threshold', type: 'number', optional: true }, { name: 'reject', label: 'Leave out', type: 'string', default: '', multiline: true }, { name: 'pyroshock', label: 'Pyroshock', type: 'boolean', default: false }, { name: 'afresh', label: 'Start afresh', type: 'boolean', default: false }, INSIDE] }
	] as unknown as OperationDescriptor[];
	const HEAD = ['Operation', 'Param', 'Value', 'Step', 'From', 'Object', 'Label', 'Shown'];
	const row = (param: string, value: string, object = 'Flight 1', step = '1') => [LIMIT, param, value, step, 'Screen Shocks', object, param, value];
	const both = (param: string, value: string) => [row(param, value), row(param, value, 'Flight 2')];
	async function kept(rows: string[][] = [...both('q', '25'), ...both('pyroshock', 'true'), ...both('per_octave', '12')], revision: string | null = null) {
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Combine', 'In work', '', LIMIT, '']), ...STAGES.slice(1), table(HEAD, ...rows)];
		const made = await make(project(...FULL, record('Record', revision)), undefined, stages);
		made.app.catalog = { operations: OPS } as never;
		made.s.openOp(LIMIT);
		made.s.readKept();
		return made;
	}
	const last = (runs: Sent[]) => runs.at(-1) as Sent & { preselected?: string[] };

	it('is in its field, said as kept and from which step, and not as the default', async () => {
		const { s } = await kept();
		expect(s.values).toMatchObject({ q: 25, pyroshock: true, per_octave: 12 });
		expect(s.notes.q).toEqual({ lead: 'Kept from step 1, Screen Shocks.', text: 'It is run again unless you change it here.' });
	});

	it('is in its field at an issued revision too, where the service still says one', async () => {
		const { s } = await kept([row('q', '25')], 'A');
		expect(s.openRecord).toBeNull();
		expect(s.values.q).toBe(25);
	});

	it('is not sent as a person\'s while nobody changes it: left out, or named as untouched where it has no default', async () => {
		const { s, runs } = await kept();
		await s.run(true);
		expect(last(runs).params).not.toHaveProperty('q');
		expect(last(runs).params).toMatchObject({ per_octave: 12 });
		expect(last(runs).preselected).toContain('per_octave');
	});

	it('gives way to what a person types, the default itself included', async () => {
		const { s, runs } = await kept();
		s.values = { ...s.values, q: 10, pyroshock: false, per_octave: 6 };
		for (const name of ['q', 'pyroshock', 'per_octave']) s.edit(name);
		expect(s.notes.q).toEqual({ lead: 'Yours.', text: 'It is run in place of 25, kept from step 1.' });
		expect(s.notes.pyroshock.text).toBe('It is run in place of On, kept from step 1.');
		await s.run();
		expect(last(runs).params).toMatchObject({ q: 10, pyroshock: false, per_octave: 6 });
		expect(last(runs).preselected ?? []).not.toContain('per_octave');
	});

	it('is sent as the default where a person cleared it, and the field says so', async () => {
		const { s, runs } = await kept();
		s.values = { ...s.values, q: NaN };
		s.edit('q');
		expect(s.notes.q.text).toBe('Blank runs the default, 10, in place of 25, kept from step 1.');
		await s.run(true);
		expect(last(runs).params.q).toBe(10);
	});

	it('leaves the field with Start afresh, and stays under what is typed when the project changes', async () => {
		const { s, app } = await kept();
		s.values = { ...s.values, afresh: true };
		s.edit('afresh');
		s.readKept();
		expect(s.values).toMatchObject({ q: 10, pyroshock: false });
		s.values = { ...s.values, afresh: false, q: 12 };
		s.edit('q');
		s.readKept();
		app.project.summary = project(...FULL, record('Record'), psd('New'));
		await s.refresh();
		expect(s.values).toMatchObject({ q: 12, pyroshock: true });
	});

	it('is of the sources picked, and the lines of each object are put together', async () => {
		const { s } = await kept([row('q', '25', 'Flight 2'), row('reject', 'Flight 1 event 1, 1Z+'), row('reject', 'Flight 2 event 3, 1Z+', 'Flight 2')]);
		expect(s.values.reject).toBe('Flight 1 event 1, 1Z+\nFlight 2 event 3, 1Z+');
		s.togglePicked('Flight 2');
		s.readKept();
		expect(s.values).toMatchObject({ q: 10, reject: 'Flight 1 event 1, 1Z+' });
	});

	it('is blank where the sources hold different ones, which the field says and does not send', async () => {
		const { s, runs } = await kept([row('q', '25'), row('q', '50', 'Flight 2', '2'), ...both('per_octave', '12')]);
		expect(s.values.q).toBeNaN();
		expect(s.notes.q).toEqual({ lead: 'The sources differ.', text: 'Kept for Flight 1: 25, from step 1. Kept for Flight 2: 50, from step 2. Type the one to run with.' });
		expect(s.errors).not.toHaveProperty('q');
		await s.run(true);
		expect(last(runs).params).not.toHaveProperty('q');
	});

	it('goes when a person states the same thing the other way', async () => {
		const { s, runs } = await kept([...both('rise_db', '30'), ...both('per_octave', '12')]);
		expect(s.values.rise_db).toBe(30);
		s.values.threshold = 5;
		s.edit('threshold');
		expect(s.values.rise_db).toBe(20);
		expect(s.notes).not.toHaveProperty('rise_db');
		await s.run(true);
		expect(last(runs).params).toMatchObject({ threshold: 5 });
		expect(last(runs).params).not.toHaveProperty('rise_db');
	});
});

describe('the tolerance of what would be issued', () => {
	const SET = 'project.set_tolerance';
	async function open(by = 'Default') {
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Check and issue', 'In work', '', `project.plan_specifications, ${SET}`, '']), ...STAGES.slice(1), table(['Specification', 'Band', 'About the level', 'Chosen by'], ['Spec', 'Alarm', '±3 dB', by], ['Spec', 'Abort', '±6 dB', by], ['Other Spec', 'Alarm', '+2 to 3 dB, −3 dB', by])];
		const made = await make(project(...FULL, specOf('Spec'), specOf('Other Spec'), record('Record')), undefined, stages);
		made.app.catalog = { operations: [{ id: SET, title: 'Set Tolerance', workspace: 'specify', summary: '', outputs: ['table'], params: [{ ...enumOf('specification', 'objects:specification'), options: ['Spec', 'Other Spec'].map((value) => ({ value, label: value })) }, { name: 'alarm_db', label: 'Alarm', type: 'number' }, { name: 'abort_db', label: 'Abort', type: 'number' }, INSIDE] }] } as never;
		return made;
	}
	it('is read with who chose each band', async () => {
		const { s } = await open();
		expect(s.tolerance[0]).toEqual({ specification: 'Spec', band: 'Alarm', about: '±3 dB', by: 'Default' });
	});
	it('opens its form on what stands, which Apply states as the person\'s', async () => {
		const { s, runs } = await open();
		s.setTolerance('Spec');
		expect(s.values).toMatchObject({ specification: 'Spec', alarm_db: 3, abort_db: 6 });
		await s.run();
		expect(runs[0].params).toMatchObject({ alarm_db: 3, abort_db: 6 });
		expect((runs[0] as Sent & { preselected?: string[] }).preselected ?? []).not.toContain('alarm_db');
	});
	it('fills nothing for a band that is not one number either way', async () => {
		const { s } = await open();
		s.setTolerance('Other Spec');
		expect(s.values.alarm_db).toBeUndefined();
	});
});

describe('after a step is applied', () => {
	it('the stage keeps its form, and a derivation started goes on to Screen', async () => {
		const START = 'project.start_derivation';
		const at = (opens: string) => [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'Done', '', START, '', ''], ['Screen', 'Not started', '', 'project.apply_finding_action', '', ''], ['Combine', 'In work', '', `${DERIVE}, ${SCALE}`, '', opens]), ...STAGES.slice(1)];
		const stages = at(DERIVE);
		const { app, s } = await make(project(...FULL, record('Record')), undefined, stages);
		s.pickStage(2);
		expect(s.opId).toBe(DERIVE);
		await s.run();
		stages.splice(0, 1, at(SCALE)[0]);
		app.project.summary = project(...FULL, record('Record'), psd('Made'));
		await s.refresh();
		expect(s.opId, 'the form a person works in is not changed under them').toBe(DERIVE);
		s.pickStage(0);
		s.openOp(START);
		await s.run();
		expect(s.stages[s.stage].name).toBe('Screen');
	});
	it('a preview that is refused takes the picture of the one before away', async () => {
		let refuse = false;
		const { s } = await make(project(...FULL, specOf('Spec'), record('Record')), () => {
			if (refuse) throw new RequestError('refused', 'No.', 'op.run');
			return { views: [table(['What'], ['previewed'])] };
		});
		s.pickStage(1);
		s.openOp(SCALE);
		s.values = { ...s.values, specification: 'Spec' };
		await s.run(true);
		expect(s.result).not.toBeNull();
		refuse = true;
		await s.run(true);
		expect(s.result).toBeNull();
	});
});

describe('the form that signs a tailoring policy', () => {
	const SIGN = 'project.new_tailoring_policy';
	const WHO = { name: 'two_people', label: 'Who gives the two signatures of a series', type: 'enum', options: [{ value: 'required', label: 'Two people', help: 'x'.repeat(70) }, { value: 'not_required', label: 'One person may give both', help: 'y'.repeat(70) }] };
	async function open() {
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Combine', 'In work', '', SIGN, '']), ...STAGES.slice(1)];
		const made = await make(project(...FULL, record('Record')), undefined, stages);
		made.app.catalog = { operations: [{ id: SIGN, title: 'Sign Tailoring Policy', workspace: 'specify', summary: '', outputs: ['table'], params: [{ name: 'name', label: 'Name', type: 'string', default: 'Policy' }, WHO] }] } as never;
		made.s.openOp(SIGN);
		return made;
	}

	it('opens with neither chosen, says what it waits for, and signs nothing', async () => {
		const { s, runs } = await open();
		expect(s.values.two_people).toBe('');
		expect(s.waiting).toBe('Still needed: "Who gives the two signatures of a series".');
		await s.run();
		expect(runs).toEqual([]);
		expect(s.stopped).toBe('Nothing was run. Put right first: Who gives the two signatures of a series.');
	});

	it.each(['required', 'not_required'])('sends %s as it was chosen, and opens blank for the next to sign', async (value) => {
		const { s, runs } = await open();
		s.values = { ...s.values, two_people: value };
		s.edit('two_people');
		expect(s.waiting).toBeNull();
		await s.run();
		expect(runs.at(-1)!.params.two_people).toBe(value);
		expect(s.values.two_people).toBe('');
		s.openOp(SIGN);
		expect(s.values.two_people).toBe('');
	});
});

describe('what was settled', () => {
	it('is said of its own derivation, and of no other or of a new one', async () => {
		const { s } = await make(project(...FULL, record('Record'), record('Second')));
		s.pickRecord('Record');
		s.settledSaid = 'Accepted: the finding is settled.';
		expect(s.settledSaid).toContain('Accepted');
		(s as unknown as { recordName: string }).recordName = 'Second';
		expect(s.settledSaid).toBe('');
	});
});

describe('where a matrix is combined from events', () => {
	const REFERENCE = 'project.derive_reference';
	it('opens on the operation that takes the events, with the events first', async () => {
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'Done', '', '', '', ''], ['Combine', 'In work', '', `project.combine_sources, ${REFERENCE}`, '', 'project.combine_sources']), ...STAGES.slice(1)];
		const reduced = table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name'], ['1', 'Spectrum', 'Cross-spectral matrix', 'PERSON', '']);
		const { s, app } = await make(project(...FULL, record('Record')), undefined, stages);
		const ref = enumOf('source', 'objects:psd');
		app.catalog = { operations: [{ id: 'project.combine_sources', title: 'Combine Sources', workspace: 'specify', summary: '', params: [ref] }, { id: REFERENCE, title: 'Derive Reference Matrix', workspace: 'specify', summary: '', params: [ref, { name: 'margin', label: 'Margin', type: 'number', default: 0 }, { name: 'combine_events', label: 'Events', type: 'string', default: '' }] }] } as never;
		s.pickStage(1);
		expect(s.opId).toBe('project.combine_sources');
		stages.splice(-1, 1, reduced);
		await s.refresh();
		s.pickStage(0);
		s.pickStage(1);
		expect(s.opId).toBe(REFERENCE);
		expect(s.formParams[0].name).toBe('combine_events');
	});
});

describe('nothing of what was left stays on show', () => {
	it('starts a new project on its first stage, with nothing said or shown of the old one', async () => {
		const { app, s } = await make(project(...FULL, record('Spec')));
		s.pickStage(2);
		s.result = { title: 'Life will issue', views: [] };
		s.settledSaid = 'Accepted: the finding is settled.';
		app.project.replaced++;
		app.project.summary = project(...FULL, record('Spec'));
		await s.refresh();
		expect([s.stage, s.result, s.settledSaid]).toEqual([0, null, '']);
	});
	it('takes the object of another environment or event off the page', async () => {
		const other = { ...life, name: 'Road' };
		const { app, s } = await make(project(...FULL, other));
		const cleared = vi.fn();
		app.project.clearSelection = cleared;
		s.pickEnvironment('Life');
		expect(cleared).not.toHaveBeenCalled();
		s.pickEnvironment('Road');
		expect(cleared).toHaveBeenCalledTimes(1);
	});
	it('takes it off when the environment gone to was just made', async () => {
		const { app, s } = await make(project(...FULL), () => ({ views: [], project: project(...FULL, { ...life, name: 'Road' }) }));
		const cleared = vi.fn();
		app.project.clearSelection = cleared;
		s.openAtSources('project.new_environment');
		await s.run();
		expect(s.environment?.name).toBe('Road');
		expect(cleared).toHaveBeenCalled();
	});
	it('takes it off when an event is added', async () => {
		const added = { ...life, events: [...(life as { events: object[] }).events, { ...(life as { events: object[] }).events[0], name: 'Touchdown', sources: [] }] } as never;
		const { app, s } = await make(project(...FULL), () => ({ views: [], project: project(...FULL.filter((o) => o !== life), added) }));
		const cleared = vi.fn();
		app.project.clearSelection = cleared;
		s.openAtSources('project.add_environment_event');
		s.values = { ...s.values, event: 'Touchdown', kind: 'shock', duration_s: 2 };
		await s.run();
		expect(s.event?.name).toBe('Touchdown');
		expect(cleared).toHaveBeenCalled();
	});
	it('lets go of what was settled once something is run', async () => {
		const { s } = await make(project(...FULL, record('Spec')));
		s.pickStage(1);
		s.settledSaid = 'Accepted: the finding is settled.';
		await s.run();
		expect(s.settledSaid).toBe('');
	});
	it('says of a result that only reads the project that the project has changed since', async () => {
		const { app, s } = await make(project(...FULL, record('Spec')), ({ op }) => (op === s_op ? { views: [table(['Now'], ['As issued'])] } : { views: [] }));
		s.pickStage(1);
		s_op = s.opId!;
		await s.run();
		expect(s.resultOld).toBe(false);
		app.project.summary = project(...FULL, record('Spec'));
		expect(s.resultOld, 'the same objects, read again').toBe(false);
		app.project.summary = project(...FULL, psd('Louder'), record('Spec'));
		expect(s.resultOld).toBe(true);
	});
});
let s_op = '';

describe('what a form of Specify opens with, and who signs', () => {
	const SIGN = { id: 'project.sign_test_series', title: 'Sign Test Series', params: [{ name: 'by', label: 'Signed by', type: 'string' }, { name: 'said', label: 'In their words', type: 'string', default: '' }] };
	it('says that a signature is under another name than the one at the station, and keeps nobody else\'s words', async () => {
		const { app, s } = await make(project(...FULL, record('Spec')));
		app.catalog = { operations: [...app.catalog!.operations, SIGN] } as never;
		app.person.name = 'B. Okafor';
		s.openOp(SIGN.id);
		s.values.by = 'B. Okafor';
		s.values.said = 'Agreed with program';
		s.edit('said');
		expect(s.notes.by).toBeUndefined();
		s.values.by = 'C. Chen';
		s.edit('by');
		expect(s.values.said).toBe('');
		expect(s.notes.by).toEqual({ lead: 'Not the name at the station.', text: 'B. Okafor is at the station. The signature is taken as C. Chen\'s, in words of their own, and the record keeps both names.' });
		// a slip in the name put right brings the words back
		s.values.by = 'B. Okafor';
		s.edit('by');
		expect(s.values.said).toBe('Agreed with program');
	});
	it('does the same of a policy and of an issue, and takes a name in other capitals as the same person\'s', async () => {
		const POLICY = { id: 'project.new_tailoring_policy', title: 'Sign Policy', params: [{ name: 'by', label: 'Signed by', type: 'string' }] };
		const { app, s } = await make(project(...FULL, record('Spec')));
		app.catalog = { operations: [...app.catalog!.operations, POLICY, ISSUE] } as never;
		app.person.name = 'B. Okafor';
		for (const id of [POLICY.id, ISSUE.id]) {
			s.openOp(id);
			s.values.by = 'b.  okafor ';
			expect(s.notes.by).toBeUndefined();
			s.values.by = 'C. Chen';
			expect(s.notes.by?.lead).toBe('Not the name at the station.');
			expect(s.notes.by?.text).toContain('keeps both names');
		}
	});
	it('does not call the revision a person asked for the app\'s pick', async () => {
		const START = { id: 'project.start_derivation', title: 'Start Derivation', params: [enumOf('revises', 'objects:derivation_record', { default: '' }), { name: 'by', label: 'By', type: 'string', default: '' }] };
		const { app, s } = await make(project(...FULL, record('Spec', 'A')));
		app.catalog = { operations: [...app.catalog!.operations, START] } as never;
		s.startNext();
		expect(s.values.revises).toBe('Spec');
		expect(s.notes.revises).toBeUndefined();
	});
	it('opens Add Source on what was just imported', async () => {
		const ADD = { id: 'project.add_environment_source', title: 'Add Source', params: [ENVIRONMENT, EVENT, enumOf('source', 'objects:psd')] };
		const { app, s } = await make(project(...FULL));
		app.catalog = { operations: [...app.catalog!.operations, ADD] } as never;
		s.openAtSources(ADD.id);
		expect(s.values.source).toBe('');
		app.project.cameIn = ['Flight 1', 'Other'];
		s.openAtSources(ADD.id);
		expect(s.values.source, 'one that is a source already is passed over').toBe('Other');
		expect(s.notes.source).toEqual({ lead: 'DEFAULT.', text: 'It came in with the last import.' });
	});
	it('opens Add Source on nothing where something came in after the last import by another way', async () => {
		const ADD = { id: 'project.add_environment_source', title: 'Add Source', params: [ENVIRONMENT, EVENT, enumOf('source', 'objects:psd')] };
		const { app, s } = await make(project(...FULL, psd('Rail Impact')));
		app.catalog = { operations: [...app.catalog!.operations, ADD] } as never;
		app.project.cameIn = ['Other'];
		s.openAtSources(ADD.id);
		expect(s.values.source).toBe('');
		expect(s.notes.source?.lead).toBeUndefined();
	});
	it('opens Add Source on nothing once the derivation has steps: what came in last may be of another event', async () => {
		const ADD = { id: 'project.add_environment_source', title: 'Add Source', params: [ENVIRONMENT, EVENT, enumOf('source', 'objects:psd')] };
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...app.catalog!.operations, ADD] } as never;
		app.project.cameIn = ['Other'];
		s.openAtSources(ADD.id);
		expect(s.values.source).toBe('');
	});
	it('carries the class and the origin of a source to the next one, which is what has just come in', async () => {
		const origin = { name: 'origin', label: 'Origin', type: 'enum', default: '', options: [{ value: '', label: 'Not stated' }, { value: 'measured', label: 'Measured' }] };
		const ADD = { ...ops.find((o) => o.id === 'project.add_environment_source')! };
		ADD.params = [...ADD.params, origin as never];
		const flights = [psd('Flight 1'), psd('Other'), psd('Other 2')];
		const held = (...names: string[]) => project({ ...life, events: life.events!.map((e, i) => (i ? e : { ...e, sources: names.map((object) => ({ ...e.sources[0], object })) })) }, ...flights);
		const { app, s } = await make(held('Flight 1'), (sent) => ({ views: [], project: held('Flight 1', String(sent.params.source)) }));
		app.catalog = { operations: [...ops.filter((o) => o.id !== ADD.id), ADD] } as never;
		app.project.cameIn = ['Other', 'Other 2'];
		s.openAtSources(ADD.id);
		expect(s.values).toMatchObject({ source: 'Other', source_class: '', origin: '' });
		Object.assign(s.values, { source_class: 'field', origin: 'measured' });
		await s.run();
		await s.refresh();
		s.openAtSources(ADD.id);
		expect(s.values).toMatchObject({ source: 'Other 2', source_class: 'field', origin: 'measured' });
		// said as what it is, and not sent as the app's pick: a person stated it
		expect(s.notes.source_class).toEqual({ lead: 'As the last source.', text: 'Change it where this one differs.' });
		expect(s.notes.origin).toEqual({ lead: 'As the last source.', text: 'Change it where this one differs.' });
		s.values.source_class = 'model';
		expect(s.notes.source_class).toBeUndefined();
		s.values.source_class = 'field';
		// a source of another kind is another thing: nothing is stated of it until a person does
		app.project.summary = { ...app.project.summary!, objects: [...app.project.summary!.objects, { ...psd('Table'), kind: 'specification' }] } as never;
		s.values.source = 'Table';
		s.edit('source');
		expect(s.values).toMatchObject({ source_class: '', origin: '' });
		expect(s.notes.source_class).toBeUndefined();
		// another project starts anew
		app.project.replaced++;
		await s.refresh();
		s.openAtSources(ADD.id);
		expect(s.values).toMatchObject({ source_class: '', origin: '' });
	});
	it('opens on the first of several spectra a step made, and then on the next of them', async () => {
		const { app, s } = await make(project(...FULL, specOf('S1'), specOf('S2'), specOf('S3'), specOf('S1 Banded'), record('Spec')));
		const step = (operation: string, reads: string[], makes: string[]) => ({ ...s.steps[0], operation, again: operation, reads, makes });
		app.catalog = { operations: [...app.catalog!.operations, { id: 'project.band', title: 'Band', params: [enumOf('density', 'objects:specification')] }] } as never;
		const reduce = step('Reduce', [], ['S1', 'S2', 'S3']);
		s['read'] = { ...s['read'], steps: [reduce], toIssue: [] };
		s.openOp('project.band');
		expect(s.values.density).toBe('S1');
		s['read'] = { ...s['read'], steps: [reduce, step('project.band', ['S1'], ['S1 Banded'])] };
		s.openOp('project.band');
		expect(s.values.density).toBe('S2');
	});
	it('lists the other spectra the derivation holds beside the first, to be banded with it', async () => {
		const { app, s } = await make(project(...FULL, specOf('S1'), specOf('S2'), specOf('S1 Banded'), specOf('Elsewhere'), record('Spec')));
		const more = { name: 'more', label: 'And these', type: 'string', default: '', multiline: true };
		app.catalog = { operations: [...app.catalog!.operations, { id: 'project.band', title: 'Band', params: [enumOf('density', 'objects:specification'), more] }] } as never;
		const step = (operation: string, reads: string[], makes: string[]) => ({ ...s.steps[0], operation, again: operation, reads, makes });
		s['read'] = { ...s['read'], steps: [step('Reduce', [], ['S1', 'S2']), step('project.band', ['S1'], ['S1 Banded'])], toIssue: [] };
		s.openOp('project.band');
		s.values.density = 'S1';
		expect(s.choices.more).toMatchObject({ many: true, options: [{ value: 'S2', label: 'S2' }] });
	});
	it('offers as a source only what the event can be derived from and does not hold yet', async () => {
		const kinds = { Run: 'time_history', Held: 'time_history', Issued: 'specification', Density: 'psd', Made: 'time_history', Mine: 'time_history' };
		const { app, s } = await make(project(...FULL, record('Record'), ...(Object.entries(kinds).map(([name, kind]) => ({ name, kind, ...(name === 'Made' ? { made_in: ['Other'] } : name === 'Mine' ? { made_in: ['Record'] } : {}) })) as never[])));
		const source = { ...enumOf('source', 'objects:psd|time_history|specification'), options: ['Made', 'Mine', ...Object.keys(kinds).slice(0, 4)].map((value) => ({ value, label: value })) };
		app.catalog = { operations: [...app.catalog!.operations.filter((o) => o.id !== 'project.add_environment_source'), { id: 'project.add_environment_source', title: 'Add Source', params: [source] }] } as never;
		s.openOp('project.add_environment_source');
		const offered = (kind: string) => {
			vi.spyOn(s, 'event', 'get').mockReturnValue({ ...s.event!, kind, sources: [{ object: 'Held' }] } as never);
			return s['canServe'](source as never).options!.map((o) => o.value);
		};
		expect(offered('replication')).toEqual(['Run', 'Made']);
		expect(offered('random')).toEqual(['Run', 'Issued', 'Density', 'Made']);
		vi.restoreAllMocks();
	});
	it('adds the others ticked beside the source picked in one step, and nothing more where none is', async () => {
		const more = { name: 'more', label: 'And these', type: 'string', default: '', multiline: true };
		const ADD = { id: 'project.add_environment_source', title: 'Add Source', params: [ENVIRONMENT, EVENT, enumOf('source', 'objects:psd|specification'), more] };
		const { app, s, runs } = await make(project(...FULL, psd('Run 7'), psd('Run 8'), { ...psd('Table'), kind: 'specification' }));
		app.catalog = { operations: [...ops.filter((o) => o.id !== ADD.id), ADD] } as never;
		s.openAtSources(ADD.id);
		expect(s.addable, 'nothing to go with until one is picked').toEqual([]);
		expect(s.readsSeveral, "it adds sources, and reads none of the event's").toBe(false);
		s.values.source = 'Run 7';
		s.edit('source');
		expect(s.addable, 'the others of its kind that are no source yet').toEqual(['Other', 'Run 8']);
		expect(s.formParams.map((p) => p.name)).not.toContain('more');
		expect(s.notes.source.text).toContain('ticked at the foot of this form');
		s.toggleAdding('Run 8');
		s.toggleAdding('Other');
		expect(s.adding).toEqual(['Other', 'Run 8']);
		s.toggleAdding('Other');
		await s.run();
		expect(runs.at(-1)!.params).toMatchObject({ source: 'Run 7', more: 'Run 8' });
		s.openAtSources(ADD.id);
		s.values.source = 'Run 7';
		s.edit('source');
		await s.run();
		expect(runs.at(-1)!.params).not.toHaveProperty('more');
	});
	it('starts on what the open revision made and not on the revision issued before', async () => {
		const { app, s } = await make(project(...FULL, specOf('Old'), specOf('New'), record('Spec')));
		Object.assign(s, { read: { ...s['read'], steps: [{ ...s.steps[0], makes: ['New'] }, { ...s.steps[0], makes: ['Old'] }], toIssue: [{ specification: 'New', name: 'Spec', revision: 'B', level: '', duration: '', against: '' }] } });
		app.catalog = { operations: [...app.catalog!.operations, { id: 'project.x', title: 'X', params: [enumOf('specification', 'objects:specification')] }] } as never;
		s.openOp('project.x');
		expect(s.values.specification).toBe('New');
		// a replication made beside what the revision carried over is the one worked on
		s['read'] = { ...s['read'], toIssue: [{ ...s['read'].toIssue[0], specification: 'Old' }, { ...s['read'].toIssue[0], specification: 'New' }] };
		s.openOp('project.x');
		expect(s.values.specification).toBe('New');
	});
});

describe('a replication', () => {
	it('shows each stage as the service says it stands', async () => {
		const shaken = { ...life, events: life.events.map((each) => ({ ...each, kind: 'replication' })) };
		const { s } = await make(project(shaken, psd('Flight 1'), psd('Flight 2'), psd('Model')), undefined, [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'Done', '', '', '', ''], ['Screen', 'Not started', 'Start here', 'project.screen_data', '', 'project.screen_data'], ['Reduce', 'Not needed', '', '', '', ''], ['Check and issue', 'Not started', '', 'project.replication_reference', '', ''])] as never);
		expect(s.stages.map((each) => each.state)).toEqual(['Done', 'Not started', 'Not needed', 'Not started']);
	});

});

describe('what the service says after a revision and a suggestion', () => {
	it('follows a specification on show to the name it is issued under', async () => {
		const issued = project(...FULL, specOf('Spec Revision B'), record('Rec', 'B'));
		const { app, s } = await make(project(...FULL, specOf('Spec'), record('Rec')), ({ op }) => (op === ISSUE.id ? { views: [], project: issued } : { views: [] }));
		app.catalog = { operations: [...app.catalog!.operations, ISSUE] } as never;
		s.openOp(ISSUE.id);
		Object.assign(s.values, { specification: 'Spec', by: 'A. Person' });
		app.project.selection = { objects: ['Spec'], records: {}, part: null, anchor: 'Spec' } as never;
		const shown = vi.spyOn(app.project, 'clickObject').mockImplementation(() => {});
		await s.run();
		expect(shown.mock.calls[0]?.[0]).toBe('Spec Revision B');
	});
	it('takes a value that is what a blank field already does for no change', async () => {
		const { s } = await make(project(...FULL, record('Spec')));
		s.openOp('project.derive_specification');
		const field = s.formParams.find((p) => p.type === 'number')!;
		const offer = (value: number) => ({ name: field.name, label: '', value, shown: '', now: '', reason: '' });
		s.values[field.name] = NaN;
		expect(s.changes(offer(field.default as number))).toBe(false);
		expect(s.changes(offer((field.default as number) + 7))).toBe(true);
		s.values[field.name] = '12' as never;
		expect(s.changes(offer(12))).toBe(false);
	});
});

describe('the object a form opens on', () => {
	const KINDS: Record<string, { op: string; param: string }[]> = {
		random: [{ op: 'project.shape_profile', param: 'limit' }, { op: 'project.add_margin', param: 'specification' }, { op: 'project.set_test_duration', param: 'specification' }, { op: 'project.check_feasibility', param: 'specification' }],
		sine: [{ op: 'project.shape_sine', param: 'limit' }, { op: 'project.margin_sine', param: 'source' }, { op: 'project.set_test_duration', param: 'specification' }, { op: 'project.check_feasibility', param: 'specification' }],
		shock: [{ op: 'project.shape_shock', param: 'limit' }, { op: 'project.margin_shock', param: 'specification' }, { op: 'project.set_number_of_shocks', param: 'specification' }, { op: 'project.check_feasibility', param: 'specification' }]
	};
	const opened = async (kind: string, order: number[], leaves: string[], limited = true) => {
		const forms = KINDS[kind];
		const chain = [['Limit', 'Profile'], ['Profile', 'Margined'], ['Margined', 'Margined'], ['Margined', '']];
		const all = [...(limited ? [['1', 'Combine', 'Limit', 'project.limit', 'Flight 1', 'Limit', '']] : []), ...order.map((i, k) => [String(k + 2), 'Check and issue', forms[i].op, forms[i].op, ...chain[i], ''])];
		const { app, s } = await make(project(...FULL, ...['Limit', 'Profile', 'Margined'].map(specOf), record('Record')), undefined, [
			table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'Done', '', '', ''], ['Combine', 'Done', '', '', ''], ['Check and issue', 'In work', '', forms.map((each) => each.op).join(', '), '']),
			table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ...all),
			// a column with nothing in it is not sent, and a shock has no overall level
			kind === 'shock' ? table(['Specification', 'Name', 'Revision', 'Duration'], ...leaves.map((name) => [name, 'Spec', 'A', 'Not stated'])) : table(['Specification', 'Name', 'Revision', 'Overall level', 'Duration'], ...leaves.map((name) => [name, 'Spec', 'A', '2 g', '60 s']))
		]);
		app.catalog = { operations: [...ops, ...forms.map(({ op, param }) => ({ id: op, title: op, workspace: 'specify', summary: '', outputs: [], params: [enumOf(param, 'objects:specification'), INSIDE] }))] } as never;
		s.pickStage(2);
		return forms.map(({ op, param }) => (s.openOp(op), s.values[param]));
	};
	it.each(Object.keys(KINDS))('is never what the form itself made, for %s: it is what the stage before gives', async (kind) => {
		expect(await opened(kind, [0, 1, 2, 3], ['Margined'])).toEqual(['Limit', 'Profile', 'Margined', 'Margined']);
		// the first was taken out and made again, and stands after what was made of it
		expect(await opened(kind, [1, 2, 3, 0], ['Margined'])).toEqual(['Limit', 'Profile', 'Margined', 'Margined']);
	});
	it('is what the step read where no step made that, as a specification that was imported', async () => {
		expect((await opened('random', [1], ['Margined'], false))[1]).toBe('Profile');
	});
});

describe('the revisions an environment issued', () => {
	const entry = (revision: string, at: string, superseded_by: string | null) => ({ environment: 'Life', specification: 'Spec', event: 'Cruise', revision, derivation: revision === 'A' ? 'Record' : 'Record 2', superseded_by, at: `${at}T12:00:00+00:00`, label: `Spec, revision ${revision}, ${at}, ${superseded_by ? `superseded by ${superseded_by}` : 'in force'}` });
	const [A, B] = ['2026-03-04', '2026-03-05'].map((day) => momentSaid(`${day}T12:00:00+00:00`));
	const COMPARE = { id: 'project.compare_revisions', title: 'Compare Revisions', params: [enumOf('revision', 'objects:specification', { issued: true }), enumOf('before', 'objects:specification', { default: '', issued: true })] };
	const made = async (stages = STAGES.with(0, table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'In work', '', '', ''], ['Check and issue', 'Not started', '', COMPARE.id, '']))) => {
		const all = await make(project(...FULL, { ...specOf('Spec'), issued: [entry('A', '2026-03-04', 'B')] }, { ...specOf('Spec 2'), issued: [entry('B', '2026-03-05', null)] }, specOf('Draft'), record('Record', 'A'), record('Record 2', 'B')), undefined, stages);
		all.app.catalog = { operations: [...all.app.catalog!.operations, COMPARE] } as never;
		return all;
	};
	it('are compared from a button, on the one in force and against any other', async () => {
		const { s } = await made();
		expect(s.canCompare).toBe(true);
		s.compare();
		expect([s.stages[s.stage].name, s.opId, s.values.revision, s.values.before]).toEqual(['Check and issue', COMPARE.id, 'Spec 2', '']);
		expect(s.formParams.find((p) => p.name === 'revision')?.options).toEqual([{ value: 'Spec 2', label: `Spec 2, issued as Spec, revision B, ${B}, in force` }, { value: 'Spec', label: `Spec, revision A, ${A}, superseded by B` }]);
		expect(s.formParams.find((p) => p.name === 'before')?.options, 'a revision is not compared with itself').toEqual([{ value: '', label: 'The revision before it' }, { value: 'Spec', label: `Spec, revision A, ${A}, superseded by B` }]);
		s.compare('Spec');
		expect(s.values.revision).toBe('Spec');
	});
	it('are offered no comparison where the service offers none', async () => {
		expect((await made(STAGES)).s.canCompare).toBe(false);
	});
	it('are listed with their date and standing, the one in force first', async () => {
		const { s } = await made();
		expect(s.revisionsIssued('Cruise').map((each) => each.label)).toEqual([`Spec, revision B, ${B}, in force`, `Spec, revision A, ${A}, superseded by B`]);
		expect(s.recordSaid('Record')).toBe(`revision A, ${A}, superseded by B`);
	});
	it('say what a comparison leaves out, in words', () => {
		const change = { view: 'reading', title: 'Revision B against A', rows: [{ label: 'What changed', value: 'x' }] } as never;
		const drawn = (quantity: string, unit: string) => ({ view: 'spectrum', title: 'Revision B against A', x: { label: quantity, unit }, y: {}, series: [] }) as never;
		const bands = { view: 'table', title: 'Difference by band', columns: ['Band'], rows: [['20 to 22 Hz']] } as never;
		expect(comparisonLacks([change, drawn('Frequency', 'Hz'), bands])).toBeNull();
		expect(comparisonLacks([drawn('Frequency', 'Hz')])).toBeNull();
		expect(comparisonLacks([change, drawn('Frequency', 'Hz')])).toBe('No difference by band is given: a sine specification has one level at each frequency, and no bands.');
		expect(comparisonLacks([change, drawn('Time', 's')])).toBe('No difference by band is given: a waveform is over time, and has no bands.');
		expect(comparisonLacks([change])).toMatch(/^The two are not drawn together/);
	});
});

describe('the origin of a source', () => {
	const ORIGIN = { id: 'project.set_source_origin', title: 'Set Origin', params: [ENVIRONMENT, EVENT, { name: 'name', label: 'Source', type: 'string' }, { name: 'origin', label: 'Origin', type: 'enum', default: '', options: [{ value: '', label: 'Not stated' }, { value: 'measured', label: 'Measured' }, { value: 'simulated', label: 'Simulated' }] }] };
	it('is edited where the source does not say it itself, on a list and with what stands', async () => {
		const { app, s } = await make(project(life, psd('Flight 1'), { ...psd('Flight 2'), source: 'HARDWARE' }, psd('Model')));
		expect(s.canSetOrigin('Flight 1'), 'the service offers none').toBe(false);
		app.catalog = { operations: [...app.catalog!.operations, ORIGIN] } as never;
		expect(['Flight 1', 'Flight 2', 'Model'].map((name) => s.canSetOrigin(name))).toEqual([true, false, true]);
		s.setOrigin('Cruise', 'Model');
		expect([s.opId, s.values.name, s.values.origin]).toEqual([ORIGIN.id, 'Model', 'simulated']);
		expect(s.formParams.find((p) => p.name === 'name')).toMatchObject({ type: 'enum', options: [{ value: 'Flight 1' }, { value: 'Model' }] });
	});
	it('opens by one press at an event that is not on show', async () => {
		const events = life.events.map((each) => (each.name === 'Landing' ? { ...each, sources: [{ object: 'Other', class: 'field', label: '' }] } : each));
		const stages = [table(['Stage', 'State', 'Summary', 'Operations', 'Waiting'], ['Sources', 'In work', '', `project.add_environment_source, ${ORIGIN.id}`, '']), ...STAGES.slice(1)];
		const { app, s } = await make(project({ ...life, events }, psd('Flight 1'), psd('Other')), undefined, stages);
		app.catalog = { operations: [...app.catalog!.operations, ORIGIN] } as never;
		s.setOrigin('Landing', 'Other');
		await s.refresh();
		expect([s.event?.name, s.opId, s.values.name]).toEqual(['Landing', ORIGIN.id, 'Other']);
	});
});

describe('a finding that names the field to put right', () => {
	it('opens its step again at that field', async () => {
		const found = { ...readFindings(FINDINGS)[1], finding: 'Written at a DOF the records are not of (Flight 1)', action: 'Do the step again with the DOF of the records under "Written at DOF".' };
		const { app, s } = await make(project(...FULL, record('Record')));
		expect(s.fieldOf(found)).toBeNull();
		app.catalog = { operations: app.catalog!.operations.map((o) => (o.id === DERIVE ? { ...o, params: [...o.params, { name: 'dof', label: 'Written at DOF (blank: the source\'s)', type: 'string', default: '' }] } : o)) } as never;
		expect(s.fieldOf(found)).toEqual({ name: 'dof', label: 'Written at DOF' });
		expect(s.fieldOf({ ...found, action: 'Add records' })).toBeNull();
	});
	it('is read by its step and its name, whatever the advice says', async () => {
		const DOF = { name: 'dof', label: 'Written at DOF (blank: the source\'s)', type: 'string', default: '' };
		const row = (cell: string) => readFindings([table(['Stage', 'Matters', 'Finding', 'What clears it', 'Step', 'Field'], ['Combine', 'Needs a look', 'Written elsewhere', 'Put the DOF of the records under "Written at DOF" and do step 1 again, or accept it as it is', '', cell])])[0];
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: app.catalog!.operations.map((o) => (o.id === DERIVE ? { ...o, params: [...o.params, DOF] } : o)) } as never;
		const named = row(JSON.stringify({ step: 1, operation: DERIVE, param: 'dof' }));
		expect(s.fieldOf(named)).toEqual({ name: 'dof', label: 'Written at DOF' });
		expect(s.stepOf(named)?.number).toBe('1');
		s.doAgain(named);
		expect(s.opId).toBe(DERIVE);
		// one its form does not have is no field to go to, nor is a cell that is blank or cannot be read
		expect(s.fieldOf({ ...named, field: { step: 1, operation: DERIVE, param: 'gone' } })).toBeNull();
		expect([row(''), row('not JSON'), row('{"step": 1}')].map((each) => each.field)).toEqual([null, null, null]);
	});
});

describe('what an agent brought in, what a step did and what is issued', () => {
	it('takes what one agent brought from one file as one', () => {
		const from = { file: 'climb.hforge', agent: 'preparer' };
		const held = broughtTogether([{ name: 'Life', brought_from: from }, { name: 'Flight' }, { name: 'Record', brought_from: { ...from } }, { name: 'Policy', brought_from: { file: 'other.hforge', agent: 'preparer' } }]);
		expect(held.map((each) => each.names)).toEqual([['Life', 'Record'], ['Policy']]);
		expect(broughtSaid(held[0])).toBe('2 objects brought in from climb.hforge by the agent preparer wait for a person: what they say a person did does not hold until they are confirmed here.');
		expect(broughtSaid(held[1])).toMatch(/^Policy brought in from other\.hforge by the agent preparer waits for a person: what it says/);
	});
	it('says a step that wrote into what it read changed it, and names what was issued as that', () => {
		const step = (read: string[], made: string[]) => ({ reads: read, makes: made, read: read.join(', ') });
		expect(didSaid(step(['Limit'], ['Climb Revision A']), ['Climb Revision A'])).toEqual({ verb: 'made what was issued as', read: 'Limit' });
		expect(didSaid(step(['Climb Revision A'], ['Climb Revision A']), ['Climb Revision A'])).toEqual({ verb: 'changed', read: '' });
		expect(didSaid(step(['Limit', 'Ratings'], ['Limit']))).toEqual({ verb: 'changed', read: 'Ratings' });
		expect(didSaid(step(['Limit'], ['Profile']), ['Climb Revision A'])).toEqual({ verb: 'made', read: 'Limit' });
		expect(didSaid(step(['Limit'], [])).read).toBe('Limit');
	});
	it('shows the name typed for a first issue, and of a later one the name it keeps', async () => {
		const { app, s } = await make(project(...FULL, record('Record')));
		app.catalog = { operations: [...ops, { id: 'project.issue_derivation', title: 'Issue Revision', params: [{ name: 'name', label: 'Name', type: 'string', default: '' }] }] } as never;
		const row = (revision: string) => ({ specification: 'Spec', name: 'Truck Climb', revision, level: '', duration: '', against: '' });
		s['read'] = { ...s['read'], toIssue: [row('A')] };
		expect(s.toIssue[0].name).toBe('Truck Climb');
		s.openOp('project.issue_derivation');
		s.values = { ...s.values, name: ' Shelf Climb ' };
		expect(s.toIssue[0].name).toBe('Shelf Climb');
		s['read'] = { ...s['read'], toIssue: [row('B')] };
		expect(s.toIssue[0].name).toBe('Truck Climb');
	});
});

describe('what was accepted', () => {
	it('is read with the unit of its limit, and by its own words where none came', () => {
		const one = { finding: 'Force on Shaker 1 60 N, against 50', by: 'A', text: '', at: '' };
		expect(acceptances([{ ...one, shown: `${one.finding} N` }])[0].shown).toBe(`${one.finding} N`);
		expect(acceptances([one])[0].shown).toBe(one.finding);
	});
});
