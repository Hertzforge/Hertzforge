import { describe, expect, it, vi } from 'vitest';
import { AppState } from './state.svelte';
import { readConfig } from './config';
import { sentParams } from './specify.svelte';
import { readStages } from './specifyStages';
import type { OperationDescriptor, ParamDescriptor, ProjectSummary, View } from '$lib/protocol/types';

// The real state class with the service stubbed. `refresh()` is called by hand where the
// `$effect` in Specify.svelte runs it when the project or the event changes.

const enumOf = (name: string, options_from: string, more = {}) => ({ name, label: name, type: 'enum', options_from, ...more });
const ENVIRONMENT = enumOf('environment', 'objects:environment');
const EVENT = { name: 'event', label: 'Event', type: 'string' };
const INSIDE = enumOf('derivation', 'objects:derivation_record', { default: '' });
const DERIVE = 'project.derive_specification';
const SCALE = 'project.scale_specification';
const ops = [
	{ id: 'project.new_environment', title: 'Create Environment', params: [{ name: 'name', label: 'Name', type: 'string', default: 'Environment' }] },
	{ id: 'project.start_derivation', title: 'Start Derivation', params: [ENVIRONMENT, EVENT, { name: 'name', label: 'Name', type: 'string', default: '' }] },
	{ id: 'project.add_environment_event', title: 'Add Event', params: [ENVIRONMENT, EVENT, { name: 'kind', label: 'Kind', type: 'enum', options: [{ value: 'random', label: 'Random' }, { value: 'shock', label: 'Shock' }] }, { name: 'duration_s', label: 'Duration', type: 'number', min: 0 }] },
	{ id: 'project.add_environment_source', title: 'Add Source', params: [ENVIRONMENT, enumOf('source', 'objects:psd'), EVENT, { name: 'source_class', label: 'Class', type: 'enum', options: [{ value: 'field', label: 'Field' }, { value: 'model', label: 'Model' }] }] },
	{ id: DERIVE, title: 'Derive Specification', params: [enumOf('source', 'objects:psd'), { name: 'more', label: 'More', type: 'string', default: '' }, { name: 'more_records', label: 'More records', type: 'string', default: '' }, { name: 'coverage', label: 'Coverage', type: 'number', default: 0.95 }, { name: 'margin_db', label: 'Margin', type: 'number', default: 0 }, INSIDE] },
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
	table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Combine', 'Derive Specification', DERIVE, 'Flight 1', 'Spec', '']),
	table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name'], ['1', 'Margin', '6.0', 'PERSON', ''], ['1', 'Coverage', '0.95', 'DEFAULT', ''], ['1', 'Records', '1-3', 'APPROVED', 'A. Person'])
];

type Sent = { op: string; params: Record<string, unknown>; preview?: boolean };

async function make(summary: ProjectSummary, answer: (sent: Sent) => unknown = () => ({ views: [] })) {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=none'));
	const runs: Sent[] = [];
	app.analysis.request = vi.fn(async (method: string, params: Sent) => {
		if (method !== 'op.run') return {};
		if (params.op === 'project.derivation_stages') return { views: STAGES };
		runs.push(params);
		return answer(params);
	}) as never;
	app.catalog = { operations: ops } as never;
	app.project.summary = summary;
	await app.specify.refresh();
	return { app, s: app.specify, runs };
}

describe('the stages as the service says them', () => {
	it('are read by column heading, with who chose what under its step', () => {
		const read = readStages([...STAGES].reverse());
		expect(read.stages.map((s) => [s.name, s.state, s.waiting])).toEqual([['Sources', 'In work', 0], ['Combine', 'Needs a person', 1], ['Check and issue', 'Not started', 0]]);
		expect(read.stages[1].operations).toEqual([DERIVE]);
		expect(read.findings).toEqual([{ stage: 'Combine', finding: 'Step 1 rests on what has changed', action: 'Do the step again', accepts: true }]);
		expect(read.steps[0].chosen.map((c) => [c.param, c.by, c.name])).toEqual([['Margin', 'PERSON', ''], ['Coverage', 'DEFAULT', ''], ['Records', 'APPROVED', 'A. Person']]);
	});

	it('are none for an event no derivation is started for', () => {
		expect(readStages(STAGES.slice(0, 2)).steps).toEqual([]);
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
		expect(runs).toEqual([{ op: DERIVE, params: { source: 'Flight 1', more: 'Flight 2', margin_db: 6, derivation: 'Record' } }]);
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
		expect(s.values).toMatchObject({ source: 'Other', source_class: '', environment: 'Life', event: 'Cruise' });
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
		expect(runs).toEqual([{ op: SCALE, params: { specification: 'Spec' }, preview: true }]);
	});

	it('opens Accept a Finding on the one that waits', async () => {
		const { s } = await make(project(...FULL, record('Record')));
		s.pickStage(1);
		expect(s.findings).toHaveLength(1);
		s.acceptFinding(s.findings[0].finding);
		expect(s.stage).toBe(2);
		expect(s.values).toMatchObject({ derivation: 'Record', finding: 'Step 1 rests on what has changed' });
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
