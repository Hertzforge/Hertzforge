/**
 * The Specify workspace, rendered: its words, and what it offers. Everything it says by a color
 * it says in words, so the words are what is read here.
 */
import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';
import { readFileSync } from 'node:fs';
import { parse } from 'svelte/compiler';
import { readConfig } from '$lib/app/config';
import { RequestError } from '$lib/protocol/client.svelte';
import { AppState } from '$lib/app/state.svelte';
import type { Flow } from '$lib/app/specifyStages';
import type { LifeEvent, ProjectSummary, View } from '$lib/protocol/types';
import Specify from './Specify.svelte';

const table = (columns: string[], ...rows: string[][]) => ({ view: 'table', title: '', columns, rows }) as unknown as View;
const STAGES = [
	table(['Stage', 'State', 'Summary', 'Operations', 'Waiting', 'Opens on'], ['Sources', 'Done', '', '', '', ''], ['Screen', 'Needs a person', '', 'project.trim_data, project.screen_data', '2', 'project.screen_data'], ['Reduce', 'In work', '', '', '', ''], ['Check and issue', 'Not started', '', 'project.issue_derivation', '', '']),
	table(['Step', 'Stage', 'Done', 'Operation', 'Read', 'Made', 'Note'], ['1', 'Screen', 'Screen Data', 'project.screen_data', 'Flight', 'Flight Screened', '']),
	table(['Step', 'Parameter', 'Value', 'Chosen by', 'Name', 'Param'], ['1', 'Lowest frequency', '35', 'PERSON', '', 'f_low'], ['1', 'Window', 'hann', 'DEFAULT', '', 'window'])
];
const FINDINGS = [
	table(
		['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'],
		['Screen', 'Blocks issue', 'Spikes', 'It raises the level.', 'Mask it.', 'Yes', '1', 'Flight Screened', '1', 'Mask, Leave'],
		['Screen', 'Blocks issue', 'Changed in place', '', 'Do the step again', 'No', '1', '', '', ''],
		['Reduce', 'Note', 'Few averages', '', 'Use a longer record', 'Yes', '2', '', '', ''],
		['Check and issue', 'Blocks issue', 'An agent chose 2 values [0a1b2c3d]', 'An agent chose 2 values.', 'Approve them on issuing', 'No', '', '', '', '']
	)
];
const PLAN = [
	table(['Event', 'Specified as', 'Status', 'Needs'], ['Cruise', 'An autospectral density', 'Spec issued as revision B', '']),
	table(['Specification', 'Event', 'Revision', 'Now'], ['Spec', 'Cruise', 'A', 'Superseded by revision B'], ['Spec', 'Cruise', 'B', 'As issued'])
];
const STEP_OR_PERSON = [{ value: 'step', label: 'Go on in steps' }, { value: 'person', label: 'Stop for a person' }];
const term = (name: string, title: string, held: string, options: { value: string; label: string }[]) => ({ name, label: title, type: 'enum', default: held, options });
/** What `project.test_series` answers, for one signed in an earlier form of the file. */
const reading = (title: string, ...rows: [string, string, string][]) => ({ view: 'reading', title, rows: rows.map(([label, value, status]) => ({ label, value, unit: null, status })) }) as unknown as View;
const SERIES = [
	{ ...table(['Test', 'Module', 'Setup', 'Start', 'Recipes', 'Recipes not as named'], ['Vertical', 'Random', 'From Spec, 6398bb489b2c', 'Hold at each level', 'example.shape version 1', 'there is no recipe example.shape version 1'], ['Lateral', 'Not chosen', 'None: nobody has said which module runs it', 'Not said', 'None', '']), title: 'How Each Test Is Run' } as View,
	reading('Terms', ['On Drifted', 'Go on in steps (a default)', 'info'], ['On Compared Only', 'Stop for a person (agent helper)', 'info'], ['Run by', 'A runner (a person)', 'info']),
	{ ...table(['Test', 'Field', 'Value', 'Chosen by'], ['Vertical', 'Module', 'Random', 'Agent helper'], ['Vertical', 'Start', 'Not said', 'Nobody yet']), title: 'Who Chose Each Field' } as View,
	reading('Policy and Signatures', ['Policy', 'Policy: signed under an earlier format; sign again', 'warn'], ['Signed: Before measuring', 'A. Person, 2026-01-05: signed under an earlier format; sign again', 'warn'])
];
const ops = [
	{ id: 'project.apply_finding_action', title: 'Apply Action', params: [{ name: 'action', type: 'enum', options: [{ value: 'mask', label: 'Mask' }, { value: 'keep', label: 'Leave' }] }] },
	{ id: 'project.trim_data', title: 'Trim Data', summary: '', params: [] },
	{ id: 'project.screen_data', title: 'Screen Data', summary: '', params: [{ name: 'f_low', label: 'Lowest frequency', type: 'number', unit: 'Hz', default: 20 }, { name: 'window', label: 'Window', type: 'enum', default: 'hann', options: [{ value: 'hann', label: 'Hann window' }, { value: 'flat', label: 'Flat top window' }] }] },
	{ id: 'project.issue_derivation', title: 'Issue Revision', summary: '', params: [] },
	{ id: 'project.add_environment_event', title: 'Add Event', summary: '', params: [{ name: 'event', label: 'Event', type: 'string' }, { name: 'duration_s', label: 'Duration', type: 'number', unit: 's', min: 0, default: 0 }] },
	// as the service describes them (service/ops_specify_tailor.py)
	{ id: 'project.test_series', title: 'Test Series', summary: '', params: [] },
	{ id: 'project.new_test_series', title: 'Make Test Series', summary: '', params: [
		{ name: 'environment', label: 'Environment', type: 'enum', options_from: 'objects:environment' },
		term('on_drifted', 'After a check that reads Drifted', 'step', STEP_OR_PERSON),
		term('on_compared', 'After a check that reads Compared Only', 'step', STEP_OR_PERSON),
		term('run_by', 'Run by', 'person', [{ value: 'person', label: 'A person' }, { value: 'runner', label: 'A runner' }])
	] },
	{ id: 'project.sign_test_series', title: 'Sign Test Series', summary: '', previews: true, params: [{ name: 'by', label: 'Signed by', type: 'string' }] }
];
const event = (kind: LifeEvent['kind'], object: string, unit?: string) => ({ name: kind === 'random' ? 'Cruise' : kind, kind, duration_s: 60, occurrences: 1, location: '', form: 'an autospectral density', total_s: 60, needs: '', issued: [], sources: [{ object, class: 'field', label: 'HARDWARE', unit }] });

async function page(revision: string | null = null, shown = false, flow: Flow | null = null, then: (app: AppState) => void = () => {}, unit?: string, findings: View[] = FINDINGS) {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=none'));
	const answers: Record<string, View[]> = { 'project.derivation_stages': STAGES, 'project.open_findings': findings, 'project.plan_specifications': PLAN };
	app.analysis.request = vi.fn(async (_method: string, params: { op: string }) => ({ views: answers[params.op] ?? [] })) as never;
	app.catalog = { operations: ops } as never;
	app.project.summary = {
		title: 't', file: null, modified: false, active_geometry: null, links: [],
		objects: [
			{ name: 'Life', kind: 'environment', groups: [], events: [event('random', 'Flight', unit), event('random_and_tones', 'Flight'), event('shock', 'Drop'), event('replication', 'Drop')] },
			{ name: 'Flight', kind: 'time_history', records: 6, groups: [] },
			{ name: 'Drop', kind: 'time_history', records: 1, groups: [] },
			{ name: 'Record', kind: 'derivation_record', groups: [], derives: { environment: 'Life', event: 'Cruise', revision, accepted: [{ finding: 'Spikes at 3 s [0a1b2c3d]', by: 'J. Doe', text: 'a known door', at: '2026-12-23T10:00:00Z' }] } }
		]
	} as unknown as ProjectSummary;
	await app.specify.refresh();
	app.specify.pickStage(1);
	if (shown) {
		app.specify.result = { title: 'Screen Data, preview', views: [table(['What'], ['previewed'])] };
		app.analyze.shown = { title: 'Flight', views: [table(['What'], ['selected'])], note: '' } as never;
	}
	app.specify.flow = flow;
	then(app);
	const draw = (now: (app: AppState) => void = () => {}) => {
		now(app);
		return render(Specify as never, { props: { app } as never, transformError: (error: unknown) => error } as never).body.replace(/<!--[^]*?-->/g, '');
	};
	return Object.assign(draw, { app });
}
/** The page with its app, for what is done after it is first drawn. */
async function opened(...given: Parameters<typeof page>) {
	const html = await page(...given);
	return { app: html.app, html };
}
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
const part = (html: string, testid: string) => html.split(`data-testid="${testid}"`)[1] ?? '';

describe('the Specify workspace on the page', () => {
	it('says in words that a source\'s origin is not stated, and nothing where it is', async () => {
		const drawn = await page();
		expect(drawn()).not.toContain('source-unstated');
		const said = drawn((app) => {
			(app.project.summary!.objects[0] as unknown as { events: LifeEvent[] }).events[0].sources[0].label = null;
		});
		expect(text('<' + part(said, 'source-Flight').split('</button>')[0])).toContain('origin not stated');
	});

	it('says that what is issued and the record are being read, or could not be, and not that there is none', async () => {
		const drawn = await page();
		const unread = (error: string | null) => drawn((app) => Object.assign(app.specify, { read: { ...app.specify['read'], stages: [], steps: [], findings: [] }, planned: [], stagesError: error }));
		const [reading, failed] = [unread(null), unread('The connection closed')];
		for (const html of [reading, failed]) for (const pane of ['record', 'will-issue']) expect(text(part(html, pane))).not.toMatch(/No step yet|nothing/);
		expect(text(part(reading, 'record'))).toContain('Reading the record.');
		expect(text(part(reading, 'will-issue'))).toContain('being read');
		expect(text(part(failed, 'record'))).toContain('The record could not be read.');
		expect(text(part(failed, 'will-issue'))).toContain('could not be read');
	});

	it('names the unit a source was measured on where it is stated', async () => {
		const html = (await page())();
		expect(text(html)).not.toContain('Unit ');
		const app = await page(null, false, null, undefined, 'V7');
		expect(text(app())).toContain('Unit V7');
	});

	it('gives each finding its severity as a word, what clears it, and what it takes', async () => {
		const html = (await page())();
		const box = text(part(html, 'findings').split('</section>')[0]);
		expect(box).toMatch(/Blocks issue Spikes\. It raises the level\. What clears it: Mask it\. Mask Leave Accept/);
		// one that accepting would not settle is not offered it
		expect(box).toMatch(/Changed in place\. What clears it: Do the step again\. Do Step 1 Again Show Step 1/);
		expect(box).toMatch(/Reduce Note Few averages\. What clears it: Use a longer record\. Accept/);
	});

	describe('gives what a screen could not settle its words and its way on', () => {
		// as the service writes each row (core/specify_findings.py)
		const way = (action: string, step = '2') => `${action} and do step ${step} again, or accept it as it is`;
		const NEW: [string, string, string][] = [
			['Gaps filled with a straight line (Flight Screened, 1Z+): 0.33 % of the channel', way('Leave out every frame the marked samples touch'), 'Leave out every frame the marked samples touch'],
			['Losses follow the level (Flight Screened, 1Z+, 2Z+): 2.54 dB low over the whole band, or more, against 1 dB', way('Add records to the set'), 'Add records to the set'],
			['Drift between channels not determined (Flight Screened, 2Z+)', way('Keep the levels and drop the cross terms', '3'), 'drop the cross terms'],
			['Skew between channels not determined (Flight Screened, 2Z+)', way('Keep the levels and drop the cross terms'), 'drop the cross terms'],
			['Part not rigid (Table)', 'Set the lowest and highest frequency so that the reference leaves out the lines where the rigid misfit at the gauges is over its limit', 'the rigid misfit at the gauges is over its limit'],
			['Curve short of the band (Tail)', 'Set the band the limit is taken over to one every source covers', 'one every source covers'],
			['Curve with a hole (Tail)', 'Set the band the limit is taken over to one side of the missing band', 'one side of the missing band'],
			['Margin below zero (Margin)', 'Accept it by name', 'Accept it by name']
		];
		for (const [finding, action, said] of NEW)
			it(finding.split(' (')[0], async () => {
				const rows = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'], ['Reduce', 'Needs a look', finding, '', action, 'Yes', '2', '', '', '']);
				const box = text(part((await page(null, false, null, undefined, undefined, [rows]))(), 'findings').split('</section>')[0]);
				expect(box).toContain(`Needs a look ${finding}`);
				expect(box).toContain('What clears it:');
				expect(box).toContain(said);
				expect(box).toContain('Accept');
				expect(box).not.toMatch(/NaN|null|undefined/);
			});

		it('says that the size of a skew is not determined where the record is shown, and leaves no blank', async () => {
			const found = table(['Finding', 'What', 'Channel', 'Measured', 'Default action'], ['1', 'Skew between channels not determined', '2Z+', 'Not determined', 'Leave']);
			const html = (await page(null, false, null, (app) => (app.specify.result = { title: 'Screen Data', views: [found] })))();
			expect(text(part(html, 'specify-result').split('</section>')[0])).toMatch(/Skew between channels not determined 2Z\+ Not determined Leave/);
		});
	});

	it('asks for the preview in the words the preview then uses', () => {
		const source = readFileSync('src/lib/workspaces/Specify.svelte', 'utf8');
		expect(source).toContain('Preview it first: it gives the rigid misfit at the gauges.');
		expect(source).not.toMatch(/moves? as a rigid table/);
	});

	it('offers nothing on the findings of an issued derivation', async () => {
		const html = (await page('A'))();
		expect(html).toContain('data-testid="finding"');
		expect(html).not.toContain('finding-accept');
		const list = text(part(html, 'findings').split('</section>')[0]);
		// what nobody settled is still said after the issue, with nothing to press and no way out
		expect(list).toContain('Findings Left Open at the Issue');
		expect(list).not.toMatch(/Leave|Accept|What clears it/);
	});

	it('counts the findings that block an issue at each stage, and not the notes', async () => {
		const html = (await page())();
		expect(text(part(html, 'stages').split('</ol>')[0]).replace(/.*>/, '')).toMatch(/Sources Done ! Screen Blocked by 2 3 Reduce In work/);
	});

	it('folds the notes past the first few, and counts what is folded', async () => {
		const notes = (n: number): View => ({ view: 'reading', title: 'Notes', rows: Array.from({ length: n }, (_, k) => ({ label: 'Note', value: `Record ${k + 1} was read as it is`, unit: null, status: 'warn' })) }) as unknown as View;
		const { app, html } = await opened(null, true);
		app.specify.result = { title: 'Shock Limit', views: [notes(20)] };
		const [shown, folded] = part(html(), 'specify-result').split('</section></div>')[0].split('data-testid="more-notes"');
		expect(text(shown)).toContain('Record 5 was');
		expect(text(shown)).not.toContain('Record 6 was');
		expect(text(folded)).toMatch(/15 more notes/);
		expect(text(shown)).toContain('Note, 5 of 20');
		expect(text(folded)).toContain('Note, 15 of 20');
		app.specify.result = { title: 'Shock Limit', views: [notes(6)] };
		expect(html()).not.toContain('data-testid="more-notes"');
	});

	it('draws no report on the page of an event, whichever event it was opened from', async () => {
		const { app, html } = await opened(null, true);
		app.project.summary = { ...app.project.summary!, objects: [...app.project.summary!.objects, { name: 'Sheet', kind: 'report', groups: [] }] } as ProjectSummary;
		app.project.selection = { objects: ['Sheet'], records: {} } as never;
		app.analyze.shown = { title: 'Sheet', views: [table(['Blocks'], ['63'])], note: '' } as never;
		expect(html()).not.toContain('data-testid="specify-views"');
	});

	it('shows a preview and the object selected, each under its name', async () => {
		const html = (await page(null, true))();
		expect(text(part(html, 'specify-result').split('</section>')[0])).toMatch(/Screen Data, preview.*previewed/);
		expect(text(part(html, 'specify-views').split('</section>')[0])).toMatch(/Flight.*selected/);
	});

	it('says of every event its status, its revisions, and what superseded one', async () => {
		const words = text(part((await page())(), 'will-issue'));
		expect(words).toContain('Spec issued as revision B Spec, revision B Spec, revision A, superseded by revision B');
		expect(words).toContain('nothing yet');
	});

	it('names every kind of event, and how many channels when there are several', async () => {
		const html = (await page())();
		const heads = ['Cruise', 'random_and_tones', 'shock', 'replication'].map((name) => text(part(html, `event-${name}`).split('</button>')[0]));
		expect(heads[0]).toContain('random · 6 channels · 60 s');
		expect(heads[1]).toContain('random + tones · 6 channels · 60 s');
		expect(heads[2]).toContain('shock · 60 s');
		expect(heads[3]).toContain('replication · 60 s');
	});

	it('offers to run every stage of an open derivation, and lists what ran, where it stopped and the finding', async () => {
		const flow: Flow = { preview: false, sentence: 'Ran 1 step and stopped at Screen.', ran: [{ stage: 'Screen', done: 'Screen Data', made: 'Flight Screened', because: 'Suggested so.' }], stopped: 'Screen', why: 'A finding blocks the issue.', supplies: 'Mask it.', finding: 'Spikes', found: [], unread: 'Model: added by a person.' };
		const html = (await page(null, false, flow))();
		expect(html).toContain('data-testid="run-all"');
		const said = text(part(html, 'flow').split('</section>')[0]);
		expect(said).toMatch(/Ran 1 step and stopped at Screen\. Ran Screen : Screen Data made Flight Screened ?\. Suggested so\. Stopped Screen : A finding blocks the issue\./);
		// the finding is in the list alone, and this leads to it
		expect(said).toMatch(/Spikes\. Show It in the List.*Not read: Model/);
		// a choice no rule makes has no finding to open: it says what a person supplies
		const choice = text(part((await page(null, false, { ...flow, preview: true, finding: '', supplies: 'The margin.' }))(), 'flow').split('</section>')[0]);
		expect(choice).toMatch(/Would run Screen.*Would stop Screen.*A person supplies: The margin\./);
		expect((await page('A'))()).not.toContain('data-testid="run-all"');
	});

	it('lists the findings of one kind as one, with how many and where, that opens to each', async () => {
		const row = (id: string, finding: string, kind = '') => ['Screen', 'Blocks issue', finding, '', 'Look at it', 'Yes', '1', kind, id];
		const of = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Of this kind', 'Id'], row('a', 'Skew (run 2, 1Z+): 0.4 ms', '2 at 2 channels: run 2 at 1Z+, 2Z+'), row('b', 'Spikes (run 2, 1Z+)'), row('c', 'Skew (run 2, 2Z+): 0.5 ms'));
		const list = part((await page(null, false, null, () => {}, undefined, [of]))(), 'findings');
		expect(list.split('data-testid="finding-kind"')).toHaveLength(2);
		const kind = part(list, 'finding-kind').split('</details>')[0];
		expect(text('<' + kind.split('</summary>')[0])).toBe('Blocks issue Skew: 2 at 2 channels: run 2 at 1Z+, 2Z+');
		// closed until it is opened, a member with all a finding has
		expect(kind.split('<summary')[0]).not.toContain('open');
		expect(kind.split('data-testid="finding"')).toHaveLength(3);
		expect(kind.split('data-testid="finding-accept"')).toHaveLength(3);
		expect(text('<' + part(list, 'kind-accept').split('</button>')[0])).toBe('Accept All 2');
		expect(list.split('data-testid="finding"')).toHaveLength(4);
	});

	it('lists the steps of a finding that is of several, each with its own button, and its words with their units', async () => {
		const of = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Id', 'Shown'], ['Screen', 'Blocks issue', 'Low by 0.4', '', 'Do steps 1 and 7 again, or accept it', 'Yes', '1', 'a1', 'Low by 0.4 dB']);
		const html = (await page(null, false, null, () => {}, undefined, [of]))();
		const said = text('<' + part(html, 'finding').split('</form>')[0]);
		expect(said).toContain('Low by 0.4 dB.');
		expect(said).toContain('What clears it: Do each of these steps again, or accept it.');
		const steps = part(html, 'finding-steps').split('</ul>')[0].split('<li').slice(1).map((li) => text('<li' + li));
		expect(steps).toEqual(['Step 1, Screen: Screen Data made Flight Screened Do Step 1 Again', 'Step 7']);
	});

	it('says in the steps of a finding, as in the record, that a step changed what it read', async () => {
		const of = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Id'], ['Screen', 'Blocks issue', 'Low by 0.4', '', 'Do steps 1 and 7 again', 'Yes', '1', 'a1']);
		const html = (await page(null, false, null, () => {}, undefined, [of]))((app) => {
			const [first, ...rest] = app.specify.steps;
			vi.spyOn(app.specify, 'steps', 'get').mockReturnValue([{ ...first, reads: first.makes }, ...rest]);
		});
		expect(text('<' + part(html, 'finding-steps').split('</ul>')[0])).toContain('Step 1, Screen: Screen Data changed Flight Screened');
	});

	it('says of what a step made and was issued since that it was, in the record and in a finding', async () => {
		const of = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Id'], ['Screen', 'Blocks issue', 'Low by 0.4', '', 'Do steps 1 and 7 again', 'Yes', '1', 'a1']);
		const html = (await page(null, false, null, () => {}, undefined, [of]))((app) => {
			vi.spyOn(app.specify, 'planned', 'get').mockReturnValue([{ event: 'Cruise', issued: [{ object: 'Flight Screened' }] }] as never);
		});
		expect(text('<' + part(html, 'finding-steps').split('</ul>')[0])).toContain('Screen Data made what was issued as Flight Screened');
		expect(text('<' + part(html, 'record-step').split('</tr>')[0])).toContain('Screen Data made what was issued as Flight Screened');
	});

	it('says of a stale step that it is stale, links to both steps, and offers it again where the issue is blocked', async () => {
		const of = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Steps'], ['Screen', 'Blocks issue', 'Step 1 is stale: it rests on Flight (0a1b2c3d), which step 7 replaced with Flight (2) (4d5e6f70)', '', 'Do step 1 again from Flight (2)', 'No', '1', '1, 7']);
		const draw = await page(null, false, null, () => {}, undefined, [of]);
		const html = draw();
		expect(text(part(html, 'stage-2').split('</button>')[0])).toContain('Step 1 stale');
		expect(text(part(html, 'record-step').split('</tr>')[0])).toMatch(/! STALE.*It rests on Flight, which step 7 replaced with Flight \(2\)\./);
		const links = part(html, 'stale-steps').split('</ul>')[0].split('<button').slice(1).map((b) => text('<button' + b.split('</button>')[0]));
		expect(links).toEqual(['Step 1', 'Step 7']);
		const issue = draw((app) => app.specify.pickStage(3));
		const blockers = text(part(issue, 'issue-blockers').split('</section>')[0]);
		expect(blockers).toContain('This cannot be issued yet: 1 finding blocks it, at another stage');
		expect(blockers).toContain('Show What Blocks It');
		expect(text(part(issue, 'findings').split('</section>')[0])).toMatch(/What blocks the issue .*Do Step 1 Again/);
		// once, and not beside the form too
		expect(issue.split('data-testid="finding"')).toHaveLength(2);
		expect(text(part(issue, 'will-issue-product').split('</p>')[0])).toContain('No step has made a specification yet');
	});

	it('says of a derivation already issued that it is, in place of what would be issued, and does not run it', async () => {
		const draw = await page('A');
		const html = draw((app) => app.specify.openOp('project.issue_derivation'));
		expect(text(part(html, 'issued-already').split('</p>')[0])).toContain('Record is already issued, as revision A. To issue a change, start the next revision at Sources.');
		expect(html).not.toContain('will-issue-product');
		expect(html.split('data-testid="specify-apply"')[1].split('>')[0]).toContain('disabled');
	});

	it('says that the stages are being read again once the project has changed, and not that they stand as before', async () => {
		const draw = await page();
		expect(text(part(draw(), 'stage-1').split('</button>')[0])).toContain('Sources Done');
		const html = draw((app) => (app.project.summary = { ...app.project.summary! }));
		expect(text(part(html, 'stage-1').split('</button>')[0])).toContain('Sources Reading');
		expect(html).toContain('aria-busy="true"');
	});

	it('sends a finding of another derivation there, and offers no step here, which would clear nothing', async () => {
		const of = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Steps'], ['Screen', 'Blocks issue', 'Other, which made Flight, has something open', '', 'Settle it there', 'No', '1', '1']);
		const html = await page(null, false, null, (app) => {
			const summary = app.project.summary!;
			app.project.summary = { ...summary, objects: [...summary.objects, { name: 'Other', kind: 'derivation_record', groups: [], derives: { environment: 'Life', event: 'Drop', revision: null } }] } as never;
		}, undefined, [of]);
		const row = part(html(), 'finding').split('</li>')[0];
		expect(text(row)).toContain('Open Other');
		expect(row).not.toContain('Do Step 1 Again');
	});

	it('says why a stale step that cannot be done again here cannot, and what is left to do', async () => {
		const of = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Steps'], ['Screen', 'Blocks issue', 'Step 1 is stale: it rests on Flight (0a1b2c3d), which step 7 replaced with Flight (2) (4d5e6f70)', '', 'Do step 1 again from Flight (2)', 'Yes', '1', '1, 7']);
		const draw = await page(null, false, null, () => {}, undefined, [of]);
		expect(draw()).not.toContain('not-again');
		const html = draw((app) => {
			const s = app.specify;
			const steps = s.steps.map((one) => (one.number === '1' ? { ...one, notAgain: 'it was recorded by hand' } : one));
			Object.defineProperty(s, 'steps', { get: () => steps });
		});
		expect(text('<' + part(html, 'not-again').split('</p>')[0])).toContain('Step 1 cannot be done again here. It was recorded by hand. Accept the finding with your reason, or start the next revision without it.');
	});

	it('offers the sheet of each specification issued, in words, at the issue and on an issued revision', async () => {
		const draw = await page();
		expect(draw()).not.toContain('make-sheet-here');
		const at = draw((app) => app.specify.pickStage(3));
		expect(text('<' + part(at, 'sheet').split('</section>')[0])).toMatch(/Spec, revision B Make Specification Sheet Tests for It Spec, revision A, superseded by revision B Make Specification Sheet Tests for It One page .*opens in Report/);
		expect(at.split('data-testid="make-sheet-here"')).toHaveLength(3);
		// each button makes the sheet of the revision beside it, by the object that revision is
		expect(readFileSync(new URL('./Specify.svelte', import.meta.url), 'utf8')).toContain('s.makeSheet(each.object)');
		expect((await page('A'))()).toContain('make-sheet-here');
	});

	it('offers to rename a channel beside the refusal of two of one name, and shows what to know of a step', async () => {
		const draw = await page();
		const html = draw((app) => {
			app.catalog = { operations: [...ops, { id: 'project.rename_dof', title: 'Rename DOF', params: [] }] } as never;
			app.specify.runError = 'Flight: records 1, 2 are all named 101X+; Channels of one name are not averaged into one.';
			const read = app.specify['read'];
			app.specify['read'] = { ...read, steps: [{ ...read.steps[0], facts: [{ fact: 'Ends held', said: 'Held flat from 24 to 20 Hz' }], byHand: true, notAgain: 'It was recorded by hand, and nothing runs it' }] };
		});
		expect(text('<' + part(html, 'specify-error').split('</section>')[0])).toContain('Rename Record 2');
		const row = text(part(html, 'record-step').split('</tr>')[0]);
		expect(row).toContain('Ends held: Held flat from 24 to 20 Hz.');
		expect(row).toContain('◇ Recorded by hand. It cannot be done again: nothing runs it');
	});

	it('says beside Apply which fields kept it from running, and that the record is being read while a run\'s steps are not in it yet', async () => {
		const drawn = await page();
		expect(drawn()).not.toContain('specify-stopped');
		const html = drawn((app) => {
			app.specify.openOp('project.add_environment_event');
			app.specify.tried = true;
		});
		expect(text('<' + part(html, 'specify-stopped').split('</p>')[0])).toMatch(/Nothing was run\. Put right first: .*Duration/);
		const settling = drawn((app) => {
			app.specify['read'] = { ...app.specify['read'], steps: [] };
			app.project.summary = { ...app.project.summary! };
		});
		expect(text(part(settling, 'record'))).toContain('Reading the record.');
		expect(text(part(drawn((app) => (app.specify.opId = null)), 'operation-picker'))).toContain('Reading what is offered');
	});

	it('says what the service said of the files brought in', async () => {
		const html = (await page(null, false, null, (app) => (app.project.importNotes = ['Flight: origin not stated'])))();
		expect(text(part(html, 'import-notes').split('</div>')[0])).toContain('Flight: origin not stated');
	});

	it('opens a stage on the operation needed next, listed before the others', async () => {
		const html = (await page())();
		expect(text(part(html, 'form-title').split('</h3>')[0])).toMatch(/Screen Data$/);
		expect(part(html, 'operation-picker').split('</select>')[0]).toMatch(/label="Usual here"><option value="project.screen_data".*label="Also here"><option value="project.trim_data"/);
	});

	it('says a form holds the values of the step done again, and marks those a person chose', async () => {
		const html = (await page(null, false, null, (app) => app.specify.doAgain(app.specify.allFindings[1])))();
		expect(text(part(html, 'again').split('</p>')[0])).toContain('the values step 1 was run with');
		expect(part(html, 'param-f_low').split('/>')[0]).toContain('value="35"');
		expect(text(part(html, 'param-f_low-note').split('</p>')[0])).toContain('A person chose this.');
		expect(html).not.toContain('param-window-note');
	});

	it('leads from values an agent chose to the form that approves them, and says each thing once', async () => {
		const html = (await page())();
		const all = part(html, 'findings');
		expect(all).toContain('data-testid="finding-approve"');
		expect(text(all)).toContain('Blocks issue An agent chose 2 values. What clears it');
	});

	it('keeps who accepted a finding, and why', async () => {
		expect(text(part((await page())(), 'accepted').split('</section>')[0])).toMatch(/ACCEPTED Spikes at 3 s\. By J\. Doe ,.*: a known door/);
	});

	it('gives the values of a step in the words and units of its form', async () => {
		const words = text(part((await page())(), 'record').split('</table>')[0]);
		expect(words).toMatch(/PERSON Lowest frequency: 35 Hz/);
		expect(words).toMatch(/DEFAULT Window: Hann window/);
	});

	it('gives each class of source a line pattern beside its word', async () => {
		const html = (await page(null, false, null, (app) => {
			const events = app.project.summary!.objects[0].events!;
			(['field', 'lab', 'model', 'table'] as const).forEach((each, i) => (events[i].sources[0].class = each));
			app.project.summary = { ...app.project.summary! };
		}))();
		const tags = html.split('data-testid="source-class">').slice(1, 5).map((tag) => tag.split('</span>')[0]);
		expect(tags.map(text)).toEqual(['FIELD', 'LAB', 'MODEL', 'TABLE']);
		expect(new Set(tags.map((tag) => tag.match(/stroke-dasharray="[^"]*"/)?.[0] ?? 'solid')).size).toBe(4);
	});

	it('draws a source in the pattern of its class, with its class and that it is simulated in words', async () => {
		const html = (await page(null, false, null, (app) => {
			const source = app.project.summary!.objects[0].events![0].sources[0];
			[source.class, source.label] = ['model', 'SIM'];
			app.project.summary = { ...app.project.summary! };
			const plot = { view: 'spectrum', title: 'PSD', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' }, series: [{ name: 'Flight, 101Z+', role: 'measured', x: Float64Array.of(1, 2), y: Float64Array.of(1, 2) }] };
			app.specify.result = { title: 'Combine', views: [plot as unknown as View] };
		}))();
		const said = text(part(html, 'specify-result').split('</section>')[0]);
		expect(said).toContain('Flight, 101Z+: MODEL prediction, simulated');
		expect(said).toContain('dotted');
	});

	it('is one stop of the Tab key in the stage list, on the stage that is open', async () => {
		const list = part((await page())(), 'stages').split('</ol>')[0];
		expect(list.match(/tabindex="0"/g)).toHaveLength(1);
		expect(list.split('data-testid="stage-2"')[1].split('>')[0]).toContain('tabindex="0"');
	});

	it('says at the field that an event needs a name and a duration above zero', async () => {
		const html = (await page(null, false, null, (app) => {
			app.specify.openAtSources('project.add_environment_event');
			app.specify.tried = true;
		}))();
		expect(text(html)).toContain('Give the event a name.');
		expect(text(html)).toContain('Enter more than 0 s.');
		expect(text(html)).not.toContain('0 s or more');
	});

	it('says in a line that a table came out empty', async () => {
		const html = (await page(null, false, null, (app) => (app.specify.result = { title: 'Screen Data', views: [{ ...table(['What']), title: 'Spikes' } as View] })))();
		expect(text(part(html, 'view-empty').split('</p>')[0])).toMatch(/Spikes: none\.$/);
	});

	it('puts a value under its label at full width where the two do not fit side by side, and fills a legend a column at a time', () => {
		const css = (file: string) => readFileSync(new URL(`../${file}`, import.meta.url), 'utf8').replace(/\s+/g, ' ');
		const page = css('workspaces/Specify.svelte');
		expect(page).toContain('<div><dt>{row.label}</dt><dd>');
		expect(page).toMatch(/\.understood dl > div \{ display: flex; flex-wrap: wrap;/);
		// `anywhere` would let a narrow column break every word
		expect(page).toMatch(/\.understood dd \{[^}]*overflow-wrap: break-word;/);
		expect(css('viz/SpectrumPane.svelte')).toMatch(/\.named \.legend \{[^}]*display: block; columns: 270px;/);
	});
	it('says what each value was understood as beside the form, above Apply', async () => {
		const html = (await page(null, false, null, (app) => {
			(app.specify as unknown as { heard: unknown }).heard = { rows: [{ label: 'Lowest frequency', value: '35 Hz', status: 'info' }], preview: true, of: JSON.stringify([app.specify.opId, app.specify.values, app.specify.picked]) };
		}))();
		const said = html.indexOf('data-testid="understood"');
		expect(text(part(html, 'understood').split('</section>')[0])).toContain('Values as understood Lowest frequency 35 Hz Apply runs with these.');
		expect(said).toBeGreaterThan(html.indexOf('param-f_low'));
		expect(said).toBeLessThan(html.indexOf('data-testid="specify-apply"'));
	});

	it('says in words that an object selected is simulated, a source of the event or not', async () => {
		const pick = (source: string) => (app: AppState) => {
			app.project.summary!.objects.push({ name: 'Matrix', kind: 'psd', records: 4, source, groups: [] } as never);
			app.project.selection = { ...app.project.selection, objects: ['Matrix'], records: {} };
		};
		expect(text(part((await page(null, true, null, pick('SIM')))(), 'selected-mark').slice(1).split('</span>')[0])).toBe('simulated');
		expect((await page(null, true, null, pick('HARDWARE')))()).not.toContain('selected-mark');
	});

	it('shows the terms of a series at their defaults, and sends none nobody changed', async () => {
		const { app, html } = await opened();
		app.specify.openOp('project.new_test_series', { environment: 'Life' });
		const page = html();
		expect(text(page)).toMatch(/After a check that reads Drifted.*Go on in steps.*Stop for a person.*After a check that reads Compared Only.*Run by.*A person.*A runner/);
		expect(app.specify.values).toMatchObject({ on_drifted: 'step', on_compared: 'step', run_by: 'person' });
		const sent = async () => {
			const calls = vi.mocked(app.analysis.request).mock.calls as unknown as [string, { op: string; params: Record<string, unknown> }][];
			calls.length = 0;
			await app.specify.run();
			return calls.find(([, each]) => each?.op === 'project.new_test_series')?.[1].params;
		};
		// one left alone is not sent, so the service records it as a default
		expect(await sent()).toEqual({ environment: 'Life' });
		app.specify.openOp('project.new_test_series', { environment: 'Life', run_by: 'runner' });
		expect(await sent()).toEqual({ environment: 'Life', run_by: 'runner' });
	});

	it('says of a series how each test is run, its terms, and that it is to be signed again', async () => {
		const { app, html } = await opened();
		app.specify.result = { title: 'Test Series', views: SERIES };
		const said = part(html(), 'specify-result').split('</section>').slice(0, 5).join('');
		expect(text(said)).toMatch(/How Each Test Is Run.*Vertical Random From Spec, 6398bb489b2c Hold at each level example\.shape version 1 there is no recipe example\.shape version 1/);
		expect(text(said)).toMatch(/Lateral Not chosen None: nobody has said which module runs it/);
		expect(text(said)).toMatch(/Drifted Go on in steps \(a default\).*Compared Only Stop for a person \(agent helper\).*Run by A runner \(a person\)/);
		// in words and with a mark that says a word, not by color alone
		for (const label of ['Policy', 'Signed: Before measuring'])
			expect(text(part(said, `reading-row-${label}`).split('</div>')[0])).toMatch(/signed under an earlier format; sign again Warn$/);
	});

	it('previews a signature, with who chose each term and field in words, and signs nothing by it', async () => {
		const { app, html } = await opened();
		const request = vi.fn(async (_method: string, _params: Record<string, unknown>) => ({ views: SERIES }));
		app.analysis.request = request as never;
		app.specify.openOp('project.sign_test_series', { by: 'A. Person' });
		expect(app.specify.canPreview).toBe(true);
		await app.specify.run(true);
		expect(request.mock.calls.filter(([, each]) => each.op === 'project.sign_test_series').map(([, each]) => each)).toEqual([
			{ op: 'project.sign_test_series', params: { by: 'A. Person' }, derivation: { built_for: 'Record', open: 'Record' }, preview: true }
		]);
		const said = text(part(html(), 'specify-result'));
		expect(said).toMatch(/Sign Test Series, preview/);
		expect(said).toMatch(/Who Chose Each Field.*Vertical Module Random Agent helper.*Vertical Start Not said Nobody yet/);
		// the form stays, to be signed or not
		expect(app.specify.opId).toBe('project.sign_test_series');
	});

	it('shows each hash a signature covers whole, in the monospace face', async () => {
		const { app, html } = await opened();
		const hash = '0123456789abcdef'.repeat(4);
		app.analysis.request = vi.fn(async () => ({ views: [table(['Test', 'What', 'SHA-256'], ['Vertical', 'Setup', hash], ['Vertical', 'Setup from', `From Spec, ${hash}`])] })) as never;
		app.specify.openOp('project.sign_test_series', { by: 'A. Person' });
		await app.specify.run(true);
		const said = part(html(), 'specify-result');
		expect(hash).toHaveLength(64);
		expect(text(said).split(hash)).toHaveLength(3);
		expect(said.match(/<td[^>]*class="[^"]*\bhash\b/g)).toHaveLength(2);
	});

	it('cuts nothing of what a person signs: each label whole, each table with its headings beside its cells', async () => {
		const { app, html } = await opened();
		const phases = ['Signed: the series and its policy, before the article is measured', 'Signed: the exact tailored setups, before the article is tested'];
		const wide = Array.from({ length: 16 }, (_, k) => `Heading ${k + 1}`);
		const many = Array.from({ length: 400 }, (_, k) => [`Test ${k + 1}`, 'Name']);
		const views = [
			{ ...table(wide, wide.map((each) => `${each} said`)), title: 'Clean Series, for Life' } as View,
			table(['Test', 'Field'], ...many),
			reading('Policy and Signatures', [phases[0]!, 'A. Person', 'info'], [phases[1]!, 'Not signed', 'warn'])
		];
		app.analysis.request = vi.fn(async () => ({ views })) as never;
		app.specify.openOp('project.sign_test_series', { by: 'A. Person' });
		await app.specify.run(true);
		const said = part(html(), 'specify-result');
		for (const phase of phases) expect(said).toMatch(new RegExp(`<dt[^>]*>${phase}</dt>`));
		// what the styles that cut or scroll are keyed to is off, and what wraps and stacks is on
		expect(said.match(/class="reading strip[^"]*\buncut\b/g)).toHaveLength(1);
		expect(said.match(/class="scroll[^"]*\buncut\b/g)).toHaveLength(2);
		expect(said).not.toMatch(/class="scroll[^"]*\blong\b/);
		expect(said).toMatch(/class="scroll[^"]*\bstacked\b/);
		for (const each of wide) expect(said).toContain(`data-label="${each}"`);
		// every row is drawn, none left to scroll to
		expect(said).toContain('Test 400');
		// another result is drawn as before
		app.specify.openOp('project.test_series', {});
		await app.specify.run();
		expect(part(html(), 'specify-result')).not.toMatch(/\buncut\b/);
	});

	it('draws two findings with the same words, and opens the words of acceptance on the one clicked', async () => {
		const twice = [table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'], ...['1', '1'].map((step) => ['Screen', 'Blocks issue', 'Rests on a mapping', '', 'State it.', 'Yes', step, '', '', '']))];
		const draw = await page(null, false, null, undefined, undefined, twice);
		const html = draw((app) => app.specify.startAccept(app.specify.allFindings[1]));
		const list = part(html, 'findings').split('</section>')[0];
		expect(list.split('Rests on a mapping.').length - 1).toBe(2);
		expect(new Set(draw.app.specify.allFindings.map((f) => f.id)).size).toBe(2);
	});

	it('says a matrix is being read in place of the stack of its curves, and draws the stack where it could not be', async () => {
		const stack = { view: 'waterfall', title: 'Stack' } as unknown as View;
		const of = async (state: 'reading' | 'failed') =>
			text(part((await page(null, true, null, (app) => {
				app.project.selection = { ...app.project.selection, objects: ['Flight'], records: {} };
				app.analyze.shown = { title: 'Flight', views: [stack, table(['What'], ['selected'])], note: '' } as never;
				app.specify.matrixRead = { name: 'Flight', state };
			}))(), 'specify-views').split('</section>')[0]);
		expect(await of('reading')).toMatch(/Reading the matrix.*selected/);
		expect(await of('failed')).toContain('The matrix could not be read, so its records are drawn as a stack.');
	});

	it('keeps the workspace when one view cannot be drawn, and says so in its place', async () => {
		const broken = { view: 'reading', title: 'Broken', rows: [null] } as unknown as View;
		const html = (await page(null, false, null, (app) => (app.specify.result = { title: 'Combine', views: [broken, table(['What'], ['still drawn'])] })))();
		const result = text(part(html, 'specify-result').split('</section>')[0]);
		expect(result).toContain('This part could not be drawn.');
		expect(result).toContain('still drawn');
		expect(html).toContain('data-testid="stages"');
		expect(html).toContain('data-testid="record"');
	});
});

describe('a long account of an operation', () => {
	it('is its first sentence, with the rest folded, and nothing of it lost', async () => {
		const rest = 'It reads every source. '.repeat(14).trim();
		const html = (await page(null, false, null, (app) => { app.catalog = { operations: ops.map((op) => (op.id === 'project.screen_data' ? { ...op, summary: `Finds what is wrong in a record. ${rest}` } : op)) } as never; app.specify.openOp('project.screen_data'); }))();
		expect(html).toMatch(/<p[^>]*>Finds what is wrong in a record\.<\/p>/);
		expect(text(html.split('More about this')[1].split('</details>')[0])).toBe(rest);
	});
});

describe('a long note of a step in the record', () => {
	it('is its first sentence, with the rest folded, and a short one is whole', async () => {
		const rest = 'Event 1 rose over its background. '.repeat(9).trim();
		const noted = (note: string) => page(null, false, null, (app) => { app.specify['read'] = { ...app.specify['read'], steps: app.specify['read'].steps.map((step) => ({ ...step, note })) }; });
		const html = part((await noted(`1 of 1 event proposed is marked. ${rest}`))(), 'record-step').split('</tr>')[0];
		expect(html).toMatch(/<p class="muted unbroken[^"]*">1 of 1 event proposed is marked\.<\/p>/);
		expect(text(html.split('More about this step')[1].split('</details>')[0])).toBe(rest);
		expect((await noted('Twelve points.'))()).not.toContain('step-note-more');
	});
});

describe('a finding on the page', () => {
	it('is drawn once, wherever the stage on show is', async () => {
		for (const stage of [1, 6]) {
			const html = (await page(null, false, null, (app) => app.specify.pickStage(stage)))();
			expect(html.split('data-testid="finding"')).toHaveLength(FINDINGS[0].view === 'table' ? FINDINGS[0].rows.length + 1 : 0);
		}
	});

	it('says what accepting it does, asks who and why by name, and takes neither blank', async () => {
		const html = (await page(null, false, null, (app) => app.specify.startAccept(app.specify.allFindings[0])))();
		const form = part(html, 'accept-form').split('</form>')[0];
		expect(text(form)).toMatch(/Accept changes no data: .*Accepted by .*Why /);
		expect(form.match(/<label/g)!.length).toBeGreaterThanOrEqual(2);
	});

	it('names every channel a finding is of, from a table of today or one with none of the later columns', async () => {
		const channels = Array.from({ length: 24 }, (_, k) => `${101 + k}X+`).join(', ');
		const row = ['Screen', 'Blocks issue', `Missing values: 30 samples of ${channels}`, '', 'Fill them', 'No', '1', 'Flight 1', '2', ''];
		const columns = ['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'];
		for (const [head, cells] of [[columns, row], [[...columns, 'Why it cannot be accepted', 'Offers', 'Steps', 'Id', 'Shown'], [...row, '', '', '1', 'a', '']]]) {
			const html = (await page(null, false, null, () => {}, undefined, [table(head, cells)]))();
			expect(text(part(html, 'finding'))).toContain(channels);
			expect(html).not.toContain('finding-why-not');
			expect(html).not.toContain('finding-answer');
			expect(html).not.toContain('data-testid="superseded"');
		}
	});

	it('offers to accept only what a person can, and says why where nobody can', async () => {
		const rows = [['Shape', 'Blocks issue', 'Step 2 has old inputs', '', 'Do step 1 again', 'No', '1', '', '', '', 'Only doing the step again settles it.'], ['Shape', 'Blocks issue', 'Spikes', '', 'Mask it', 'Yes', '1', '', '', '', '']];
		const html = (await page(null, false, null, () => {}, undefined, [table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions', 'Why it cannot be accepted'], ...rows)]))();
		const [, barred, open] = html.split('data-testid="finding"');
		expect(text(barred)).toContain('Nobody can accept this. Only doing the step again settles it.');
		expect(barred).not.toContain('finding-accept');
		expect(open).toContain('finding-accept');
		expect(open).not.toContain('finding-why-not');
	});

	it('is one of several of its kind: they are folded under the first, with their count', async () => {
		const rows = [1, 2, 3].map((n) => ['Reduce', 'Note', `Few averages in ${n}13Z+`, '', 'Use a longer record', 'Yes', '1', '', '', '']);
		const html = (await page(null, false, null, () => {}, undefined, [table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'], ...rows)]))();
		expect(text(html)).toContain('2 more of this kind');
	});
});

describe('the lists Specify draws', () => {
	/** Every pane a Specify view can come to, and the workspace. */
	const FILES = ['workspaces/Specify.svelte', 'forms/ParamForm.svelte', ...['SpectrumPane', 'SpecMatrix', 'TablePane', 'ReadingPane', 'CoherenceMapPane', 'BarsPane', 'MatrixPane', 'MatrixGrid', 'WaterfallPane', 'ImagePane', 'ViewRenderer'].map((name) => `viz/${name}.svelte`)];
	/** The keys that are no position, each with what makes it one of a kind. */
	const ONE_OF_A_KIND = new Set([
		'each.id', 'one.id', 'first.id', // a finding's identity, which counts repeats
		'life.name', 'record.name', // names of objects, one of each in a project
		'op.id', 'group.heading', 'act.value', // the catalog's ids and values, and headings written here
		'by', 'role', 'kind', 'turn', 'q.value', // written here, each once, and a view's own choices
		'p.name', // an operation's params
		'e.index', 'r', 'n.id', 'n', // positions, a note's own id, the band widths written here
		't', 'v', '`${cell.r}-${cell.c}`' // ticks and cells, by where they stand
	]);
	it.each(FILES)('%s keys no list by words that can repeat', (file) => {
		const source = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8');
		const bad: string[] = [];
		const walk = (node: unknown): void => {
			if (!node || typeof node !== 'object') return;
			if (Array.isArray(node)) return node.forEach(walk);
			const each = node as { type?: string; index?: string; key?: { start: number; end: number } };
			if (each.type === 'EachBlock' && each.key) {
				const key = source.slice(each.key.start, each.key.end);
				if (key !== each.index && key !== `span.first + ${each.index}` && !ONE_OF_A_KIND.has(key)) bad.push(key);
			}
			for (const [name, child] of Object.entries(node)) if (name !== 'metadata') walk(child);
		};
		walk(parse(source, { modern: true }).fragment);
		expect(bad).toEqual([]);
	});
});

describe('what is done to the steps, on the page', () => {
	const acts = ['bring_up_to_date', 'undo_last_step', 'remove_derivation_step', 'withdraw_acceptance'].map((id) => ({ id: `project.${id}`, title: id, summary: '', params: [] }));
	const able = (app: AppState) => {
		app.catalog = { operations: [...ops, ...acts] } as never;
		app.specify['read'] = { ...app.specify['read'], toRun: [{ step: '3', operation: 'Reduce Data', why: '' }, { step: '4', operation: 'Add a Step', why: 'it was recorded by hand' }], left: [{ was: '2', became: 'Removed', what: 'Trim Data', by: 'A. Person', at: '' }] };
	};

	it('has a button for each that says in words what it does, where the derivation is open', async () => {
		const html = (await page(null, false, null, able))();
		for (const each of ['undo-last', 'bring-up-to-date', 'step-remove-1', 'withdraw']) expect(html, each).toContain(`data-testid="${each}"`);
		expect(text('<' + part(html, 'bring-up').split('</section>')[0])).toMatch(/Bring Up to Date: Runs 2 Steps Again Which steps .*Step 4 needs a person: It was recorded by hand\./);
		const open = (app: AppState) => (able(app), Object.defineProperty(app.analysis, 'isOpen', { get: () => true }));
		expect((await page(null, false, null, open))(), 'the service runs none while one needs a person').toMatch(/<button[^>]*data-testid="bring-up-to-date"[^>]* disabled/);
		const all = (await page(null, false, null, (app) => { open(app); app.specify['read'] = { ...app.specify['read'], toRun: [{ step: '3', operation: 'Reduce Data', why: '' }] }; }))();
		expect(text('<' + part(all, 'bring-up').split('</section>')[0])).toContain('Bring Up to Date: Runs 1 Step Again Which step');
		expect(all).not.toMatch(/<button[^>]*data-testid="bring-up-to-date"[^>]* disabled/);
		expect(text('<' + part(html, 'no-longer').split('</details>')[0])).toContain('1 entry no longer in the record Removed Step 2, Trim Data. By A. Person');
		const issued = (await page('A', false, null, able))();
		for (const each of ['undo-last', 'bring-up-to-date', 'step-remove-1', 'withdraw']) expect(issued, each).not.toContain(`data-testid="${each}"`);
	});

	it('has what Undo will take back on its button and in its title, and Undo alone without it', async () => {
		const shown = async (undoes: string) => {
			const html = (await page(null, false, null, (app) => (able(app), (app.specify['read'] = { ...app.specify['read'], undoes }))))();
			return html.match(/<button[^>]*data-testid="undo-last"[^>]*title="([^":]*):[^>]*>([^<]*)<\/button>/)?.slice(1);
		};
		expect(await shown('Bring Up to Date (5 steps)')).toEqual(['Take back Bring Up to Date (5 steps)', 'Undo Bring Up to Date (5 steps)']);
		expect(await shown('')).toEqual(['Take back the last step', 'Undo']);
	});

	it('names everyone who accepted a finding, and asks whose acceptance is withdrawn only of several', async () => {
		const accepted = (...names: string[]) => page(null, false, null, (app) => {
			able(app);
			const objects = app.project.summary!.objects.map((o) => (o.derives ? { ...o, derives: { ...o.derives, accepted: names.map((by) => ({ finding: 'Spikes', by, text: 'known', at: '2026-12-23T10:00:00Z' })) } } : o));
			app.project.summary = { ...app.project.summary!, objects };
			app.specify.startWithdraw('Spikes');
		});
		const both = (await accepted('J. Doe', 'R. Roe'))();
		expect(part(both, 'accepted-by').split('</ul>')[0].match(/<li/g)).toHaveLength(2);
		expect(text('<' + part(both, 'withdraw-whose').split('</fieldset>')[0])).toContain('Whose acceptance is withdrawn R. Roe J. Doe');
		expect((await accepted('J. Doe'))()).not.toContain('withdraw-whose');
	});

	it('lists what the sheet assumes where it is signed: how many records, who added a line, and what can be taken back', async () => {
		const LINES = 'project.sheet_assumptions';
		const drawn = await page(null, false, null, (app) => {
			able(app);
			app.catalog = { operations: [...app.catalog!.operations, ...[LINES, 'project.add_assumption', 'project.take_back_assumption'].map((id) => ({ id, title: id, params: [] }))] } as never;
			app.specify['read'] = { ...app.specify['read'], stages: app.specify['read'].stages.map((each) => ({ ...each, operations: [...each.operations, 'project.issue_derivation'] })) };
			app.analysis.request = vi.fn(async () => ({ views: [table(['What It Says', 'Kind', 'Said by', 'At', 'Records', 'Number'], ['One structure stands for all.', 'Assumption', 'Hertzforge', '', '4', ''], ['The bay was empty.', 'Known difference', 'Agent helper', '2026-12-30 10:00', '', '1'])] })) as never;
		});
		expect(drawn()).not.toContain('sheet-lines');
		await drawn.app.specify.readLines();
		const panel = part(drawn(), 'sheet-lines');
		expect(text('<' + panel.split('</section>')[0])).toMatch(/Assumptions and Known Differences 1 assumption, 1 known difference .*1 line the findings say Assumption One structure stands for all\. Of 4 records\. Added by Hand Known difference The bay was empty\. Added by an agent, helper, 2026-12-30 10:00\. Take Back Add a Line/);
		expect(panel.match(/data-testid="line-take-back"/g)).toHaveLength(1);
		// neither a blank line nor one of nobody is sent
		const s = drawn.app.specify;
		s.openLine('add');
		s.by = '';
		expect(await s.settleLine()).toBe(false);
		expect(part(drawn(), 'line-form')).toContain('Write the line, one sentence.');
		s.lineSays = 'The fixture is stiff.';
		expect(await s.settleLine()).toBe(false);
		expect(part(drawn(), 'line-form')).toContain('Give the name of the person who adds it.');
		s.by = 'J. Doe';
		s.lineKnown = true;
		expect(await s.settleLine()).toBe(true);
		expect(vi.mocked(drawn.app.analysis.request).mock.calls.find(([, sent]) => (sent as { op: string }).op === 'project.add_assumption')![1]).toMatchObject({ params: { derivation: 'Record', text: 'The fixture is stiff.', kind: 'known_difference', by: 'J. Doe' } });
		s.openLine('1');
		expect(await s.settleLine()).toBe(true);
		expect(vi.mocked(drawn.app.analysis.request).mock.calls.find(([, sent]) => (sent as { op: string }).op === 'project.take_back_assumption')![1]).toMatchObject({ params: { line: '1', by: 'J. Doe' } });
	});

	it('asks before a step is taken out, and says what goes with it', async () => {
		const html = (await page(null, false, null, (app) => { able(app); app.specify.removing = '1'; }))();
		expect(text('<' + part(html, 'remove-ask').split('</div>')[0])).toContain('Remove step 1? Flight Screened leaves the project, and what rests on it is stale.');
	});
});

describe('what is said of a form and its result, on the page', () => {
	it('makes a new environment from the list of them, though there is one', async () => {
		const picker = part((await page())(), 'environment-picker').split('</select>')[0];
		expect(picker).toContain('New Environment');
	});

	it('says the title of the environment where the service lists one, and nothing where it does not', async () => {
		const called = (title?: string) => page(null, false, null, (app) => { app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.map((o) => (o.kind === 'environment' ? { ...o, title } : o)) }; });
		expect(text('<' + part((await called('Ten years on the wing'))(), 'environment-title').split('</p>')[0])).toContain('Ten years on the wing');
		expect((await called())()).not.toContain('environment-title');
	});

	it("says what a component's environment rests on, and the route each mapped source came by", async () => {
		const mapped = (more: object, source: object) => page(null, false, null, (app) => { app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.map((o) => (o.kind === 'environment' ? { ...o, ...more, events: o.events!.map((e) => ({ ...e, sources: e.sources.map((each) => ({ ...each, ...source })) })) } : o)) }; });
		const html = (await mapped({ rests_on: { environment: 'System Life', component: 'Bench', map: 'Box to Bench' } }, { reached: 'reached by a rigid-body map 20 to 60 Hz' }))();
		expect(text('<' + part(html, 'environment-rests').split('</p>')[0])).toContain('Rests on the environment System Life, the component Bench and the map Box to Bench');
		expect(text('<' + part(html, 'source-reached').split('</span>')[0])).toContain('Reached by a rigid-body map 20 to 60 Hz');
		const plain = (await mapped({}, {}))();
		expect(plain).not.toContain('environment-rests');
		expect(plain).not.toContain('source-reached');
	});

	it('says a value the app picked is a default, in words', async () => {
		const SHAPE = { id: 'project.shape', title: 'Shape', summary: '', params: [{ name: 'data', label: 'Data', type: 'enum', options_from: 'objects:time_history' }] };
		const html = (await page(null, false, null, (app) => { app.catalog = { operations: [...ops, SHAPE] } as never; app.specify.openOp(SHAPE.id); }))();
		expect(html).toMatch(/id="specify-project-shape-data-note"[^>]*>.*?DEFAULT\..*?Picked by the app and not by you/s);
	});

	it('goes to the test with the specification that was issued to it, and says the units of an answer that kept its own', async () => {
		const html = (await page('B', false, null, (app) => { app.units.name = 'SI'; app.specify.result = { title: 'Issue to Random', views: [], module: 'random', issued: 'Spec', units: 'in-slinch-lbf-s' }; }))();
		expect(text('<' + part(html, 'specify-result').split('</section>')[0])).toMatch(/Shown in US, the units it was run in\. Open Random With This/);
		expect(readFileSync(new URL('./Specify.svelte', import.meta.url), 'utf8')).toContain('app.testFrom.open(issued, module)');
	});

	it('says how far a run has got in words beside the bar, with a Cancel', async () => {
		const running = (total: number) => page(null, false, null, (app) => { app.specify.openOp('project.screen_data'); app.specify.running = true; app.specify.progress = { done: 1, total }; });
		expect(text('<' + part((await running(4))(), 'specify-progress').split('</div>')[0])).toMatch(/25% Cancel/);
		expect(text('<' + part((await running(-1))(), 'specify-progress').split('</div>')[0])).toMatch(/Working Cancel/);
	});

	it('says how far a suggestion has got the same way, with its own Cancel', async () => {
		const html = (await page(null, false, null, (app) => { app.specify.openOp('project.screen_data'); app.specify.suggesting = true; app.specify.progress = { done: 1, total: 4 }; }))();
		expect(text('<' + part(html, 'specify-progress').split('</div>')[0])).toMatch(/25% Cancel/);
		expect(html).toContain('Stop working out the suggestion: the form is left as it was');
	});
});

describe('what stands between the form and its buttons', () => {
	const offers = [{ name: 'f_low', label: 'Lowest frequency', value: 35, shown: '35 Hz', now: '20 Hz', reason: 'The records reach no lower.' }];

	it('folds, and what is suggested is named and taken with its words folded', async () => {
		const html = (await page(null, false, null, (app) => (app.specify.offers = offers)))();
		const strip = part(html, 'suggestions').split('</section>')[0];
		const folded = strip.split('</summary>')[0];
		expect(text(`<${folded}`)).toContain('Suggested: Lowest frequency 35 Hz');
		// what a press does is outside what folds
		expect(strip.split('</details>')[1]).toContain('data-testid="take-suggested"');
		expect(text(`<${strip}`)).toContain('The records reach no lower.');
	});

	it('folds what the values were understood as', async () => {
		const drawn = await page();
		drawn.app.specify['heard'] = { rows: [{ label: 'Lowest frequency', value: '35', unit: 'Hz', status: 'info' }], preview: true, of: drawn.app.specify['asked']() } as never;
		const strip = part(drawn(), 'understood').split('</section>')[0];
		expect(strip).toMatch(/<summary[^>]*>Values as understood<\/summary>/);
	});

	it('says what is suggested while it is worked out without disabling the button pressed, which would drop the focus', async () => {
		const html = (await page(null, false, null, (app) => {
			Object.assign(app.specify.op!.params[0], { suggest: 'project.suggest_low' });
			app.specify.suggesting = true;
		}))();
		const button = html.match(/<button[^>]*data-testid="specify-suggest"[^>]*>/)![0];
		expect(button).toContain('aria-disabled="true"');
		expect(button).not.toMatch(/ disabled/);
	});

	it('keeps the buttons that start a long run in the way of the Tab key while it runs', async () => {
		const html = (await page(null, false, null, (app) => Object.assign(app.specify, { running: true }) && (app.analysis.status = 'open')))();
		for (const each of ['run-all', 'run-all-preview']) {
			const button = html.match(new RegExp(`<button[^>]*data-testid="${each}"[^>]*>`))![0];
			expect(button).toContain('aria-disabled="true"');
			expect(button).not.toMatch(/ disabled/);
		}
	});
});

describe('the words of the page', () => {
	it('names the step a run of several is at, beside its bar', async () => {
		const html = (await page(null, false, null, (app) => Object.assign(app.specify, { running: true, progress: { done: 40, total: 300, doing: 'Step 4, Reduce Data (1 of 3)' } })))();
		expect(text(part(html, 'specify-progress').split('</button>')[0])).toMatch(/13% Step 4, Reduce Data \(1 of 3\)/);
	});

	it('does not count an empty table twice', async () => {
		const empty = (title: string) => ({ view: 'table', title, columns: ['A'], rows: [] }) as unknown as View;
		const html = (await page(null, false, null, (app) => (app.specify.result = { title: 'Bring Up to Date', views: [empty('0 steps'), empty('Still open'), empty('Ascent Derivation, open, 0 steps')] })))();
		expect(text(part(html, 'specify-result').split('</section>')[0])).toMatch(/No steps\. Still open: none\. Ascent Derivation, open: no steps yet\./);
	});

	it('heads what is issued and what is to be with one word for both', async () => {
		const html = (await page())();
		expect(text(part(html, 'will-issue').split('</header>')[0])).toContain('What This Environment Issues');
		expect(html).not.toContain('environment will issue');
	});

	it('does not offer Accept on steps that are stale, and says no way it is not offering', async () => {
		const found = 'Step 1 is stale: it rests on Flight (0a1b2c3d), which step 2 replaced with Flight 2 (4d5e6f70)';
		const rows = table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Record', 'Number', 'Allowed actions'], ['Screen', 'Blocks issue', found, '', 'Do the step again', 'Yes', '1', '', '', '']);
		const box = part((await page(null, false, null, undefined, undefined, [rows]))(), 'findings').split('</section>')[0];
		expect(box).toContain('data-testid="stale-steps"');
		expect(box).not.toContain('data-testid="finding-accept"');
	});

	it('says the units a result is in by the name the top bar has for them', async () => {
		const html = (await page(null, true, null, (app) => {
			app.units.name = 'm-kg-N-s';
			app.specify.result!.units = 'in-slinch-lbf-s (g)';
		}))();
		expect(text(part(html, 'result-units').split('</p>')[0])).toContain('Shown in US, acceleration in g, the units it was run in.');
	});
});

describe('a button beside the stages that opens a form', () => {
	it('takes the keyboard to the form it opened', () => {
		const source = readFileSync(new URL('./Specify.svelte', import.meta.url), 'utf8');
		for (const id of ['add-event', 'add-source', 'new-environment', 'next-revision']) {
			expect(new RegExp(`data-testid="${id}"[^\\n]*onclick=\\{\\(\\) => openForm\\('project\\.`).test(source), id).toBe(true);
		}
	});
	it('does the same where a step is done again', () => {
		const source = readFileSync(new URL('./Specify.svelte', import.meta.url), 'utf8');
		const presses = [...source.matchAll(/onclick=\{\(\) => ([^}]*s\.do(?:Step)?Again\([^}]*)\}/g)].map((m) => m[1]);
		expect(presses).toHaveLength(3);
		for (const press of presses) expect(press).toContain('void toForm(');
	});
});

describe('what waits for a press on the page', () => {
	const refusal = (reason: string, words: string, detail = {}) => new RequestError('refused', words, 'op.run', reason as never, detail);
	it('asks in the foot before a step is replaced, with a button for each answer', async () => {
		const { app, html } = await opened();
		app.specify.openOp('project.screen_data');
		app.specify['refuse'](refusal('replaces_step', 'Step 1 was done before. Run it again and replace step 1?', { step: 1 }));
		Object.assign(app.specify, { replaces: '1' });
		const box = text('<' + part(html(), 'replace-step').split('</div>')[0]);
		expect(box).toMatch(/^<> Run It Again and Replace Step 1 Leave It as It Is$/);
	});
	it('puts the focus on the answer that changes nothing, so a second Enter replaces no step', () => {
		const source = readFileSync(new URL('./Specify.svelte', import.meta.url), 'utf8');
		expect(source).toContain(`'[data-testid="specify-error"] .acts .ghost'`);
		expect(source.match(/btn ghost sm" onclick=\{leaveAsk\}>Leave It as It Is/g)).toHaveLength(2);
	});
	it('offers the way to bring a changed file in again, by its whole path', async () => {
		const { app, html } = await opened();
		app.specify.pickStage(0);
		Object.assign(app.specify, { read: { ...app.specify['read'], changedFiles: [{ source: 'Flight', file: '/data/flight1.unv', todo: 'Import the file again' }] } });
		const box = part(html(), 'changed-files').split('</section>')[0];
		expect(text('<' + box)).toMatch(/Flight: \/data\/flight1\.unv.*Import It Again/);
		// and where it is issued, and beside what would run, which is of the file as it was
		app.specify.pickStage(app.specify.stages.findIndex((each) => each.name === 'Check and issue'));
		expect(html()).toContain('data-testid="changed-files"');
		app.specify.flow = { preview: true, sentence: 'Nothing was run.', ran: [], stopped: 'Check and issue', why: '', supplies: '', finding: '', found: [], unread: '' } as Flow;
		expect(text('<' + part(html(), 'flow-changed').split('</p>')[0])).toContain('Flight has changed on disk since it was imported');
	});
	it('marks a changed file in the list of stages, in words', async () => {
		const { app, html } = await opened();
		const stage = () => text('<' + part(html(), 'stage-1').split('</button>')[0]);
		expect(stage()).toContain('Done');
		Object.assign(app.specify, { read: { ...app.specify['read'], changedFiles: [{ source: 'Flight', file: '/data/flight1.unv', todo: 'Import the file again' }] } });
		expect(stage()).toContain('1 file changed on disk');
		expect(stage()).not.toContain('Done');
	});
	it('says on its row that a source is not in the project', async () => {
		const { app, html } = await opened();
		expect(html()).not.toContain('source-missing');
		app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.filter((each) => each.name !== 'Flight') };
		expect(text('<' + part(html(), 'source-Flight').split('</button>')[0])).toContain('Not in the project');
	});
	it('does not send a finding that only says what a step did back to that step', async () => {
		const { app, html } = await opened();
		const read = app.specify['read'];
		const only = (action: string) => Object.assign(app.specify, { read: { ...read, findings: [{ ...read.findings[0], actions: [], action }] } });
		only('Do step 1 again');
		expect(part(html(), 'findings')).toContain('Do Step 1 Again</button>');
		only('Nothing to do: the data do not fill those bands');
		expect(part(html(), 'findings')).not.toContain('Do Step 1 Again</button>');
	});
	it('folds the acceptances that count no longer, and keeps the others in sight', async () => {
		const { app, html } = await opened();
		const held = [{ finding: 'Old', by: 'J. Doe', text: '', at: '2026-12-23T10:00:00Z', void: 'It was of revision A' }, { finding: 'New', by: 'J. Doe', text: '', at: '2026-12-24T10:00:00Z' }];
		app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.map((each) => (each.derives ? { ...each, derives: { ...each.derives, accepted: held } } : each)) };
		const [before, folded] = part(html(), 'accepted').split('</section>')[0].split('data-testid="accepted-void"');
		expect(text(before)).toContain('ACCEPTED New');
		expect(text(before)).not.toContain('VOID Old');
		expect(text('<' + folded)).toMatch(/1 acceptance no longer counted.*VOID Old/);
	});
	it('puts what was selected away when another stage is picked, and shows it once it is picked again', async () => {
		const { app, html } = await opened(null, true);
		app.project.selection = { ...app.project.selection, objects: ['Flight'], records: {} };
		app.specify.result = null;
		expect(html()).toContain('data-testid="specify-views"');
		app.specify.pickStage(0);
		expect(html()).not.toContain('data-testid="specify-views"');
		expect(app.project.selection.objects).toEqual(['Flight']);
		app.specify.showObject('Flight');
		expect(html()).toContain('data-testid="specify-views"');
	});
	it('says what will be issued, and marks a tolerance nobody chose', async () => {
		const { app, html } = await opened();
		const at = app.specify.stages.findIndex((each) => each.name === 'Check and issue');
		app.specify.pickStage(at);
		Object.assign(app.specify, { read: { ...app.specify['read'], toIssue: [{ specification: 'Ascent Limit', name: 'Cruise Random', revision: 'A', level: '', duration: '' }, { specification: 'Spec', name: 'Cruise Random', revision: 'A', level: '6.1 g rms', duration: '60 s' }], tolerance: [{ specification: 'Spec', band: 'Alarm', about: '±3 dB', by: 'Default' }, { specification: 'Spec', band: 'Abort', about: '±5 dB', by: 'A. Person' }, { specification: 'Ascent Limit', band: 'Alarm', about: '±2 dB', by: 'Person' }] } });
		const said = text('<' + part(html(), 'to-issue').split('</section>')[0]);
		expect(said).toContain('Cruise Random , revision A, from Spec. Overall level: 6.1 g rms. Time on test: 60 s.');
		expect(said).toMatch(/Alarm ±3 dB\. DEFAULT\. Nobody chose it/);
		expect(said, 'two of one name are told apart').toContain('Cruise Random , revision A, from Ascent Limit.');
		expect(said).toMatch(/Abort ±5 dB\. Chosen by A\. Person/);
		expect(said).toContain('Alarm ±2 dB. Chosen by a person who gave no name.');
	});
	it('does not say that nobody can accept what is only not offered', async () => {
		const stale: View[] = [table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step', 'Why it cannot be accepted'], ['Reduce', 'Blocks issue', 'Changed in place', '', 'Bring everything up to date', 'No', '1', 'Accept is not offered: Bring Up to Date runs these steps again, which settles it.'])];
		const { html } = await opened(null, false, null, () => {}, undefined, stale);
		const box = text(part(html(), 'finding-why-not').split('</p>')[0]);
		expect(box).not.toContain('Nobody can accept');
		expect(box).toContain('Accept is not offered: Bring Up to Date runs these steps again');
	});
	it('holds Apply and Preview while the stages are read, and says so', async () => {
		const { app, html } = await opened();
		app.specify.openOp('project.screen_data');
		Object.defineProperty(app.specify, 'waitsForStages', { get: () => true });
		const drawn = html();
		expect(drawn.split('data-testid="specify-apply"')[1].split('>')[0]).toContain('aria-disabled="true"');
		expect(text(drawn)).toContain('Reading the stages: the sources this form opens with may change.');
	});
	it('shows the question an import asks, which the tree of another workspace would show', async () => {
		const { app, html } = await opened();
		app.project.question = { file: 'flight1.unv', ask: { param: 'replaces', title: 'A newer version of a file in this project', question: 'Flight came from it.', label: '', value: 1, answer: 'Import', choices: [{ value: 1, label: 'Replace Flight' }, { value: 2, label: 'Bring It In Beside' }] } };
		expect(text(html())).toContain('Bring It In Beside');
	});
	it('gives each finding of a limit, a sweep, a check and a drift its severity in words, its words and what clears it', async () => {
		// as the service titles them (core/specify_findings.py)
		const titles = ['Event takes up most of its record', 'Event too short for the lowest frequency asked', 'Limit under the least a standard accepts', 'Limit does not cover the band asked for', 'Response under the noise at an end of the sweep', 'No check was made', 'Drift between channels'];
		const { html } = await opened(null, false, null, () => {}, undefined, [table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step'], ...titles.map((title) => ['Combine', 'Needs a look', `${title} (Flight, 1Z+): 20 to 100 Hz`, 'It may be low.', 'Accept it as it is', 'Yes', '1']))]);
		const said = text(part(html(), 'findings').split('</section>')[0]);
		for (const title of titles) expect(said).toMatch(new RegExp(`Needs a look ${title} \\(Flight, 1Z\\+\\): 20 to 100.Hz\\.? It may be low\\. What clears it: Accept it as it is\\. .*?Accept`));
	});
});

describe('what the page says of revisions, replications and results', () => {
	it('counts every finding that blocks the issue, as the list beside it does', async () => {
		const found: View[] = [table(['Stage', 'Matters', 'Finding', 'Effect', 'What clears it', 'Can be accepted', 'Step'], ['Check and issue', 'Blocks issue', 'No check was made', '', '', 'Yes', ''], ['Screen', 'Blocks issue', 'Spikes', '', '', 'Yes', '1'])];
		const { app, html } = await opened(null, false, null, () => {}, undefined, found);
		app.specify.pickStage(app.specify.stages.findIndex((each) => each.name === 'Check and issue'));
		expect(text(part(html(), 'issue-blockers').split('</section>')[0])).toContain('This cannot be issued yet: 2 findings block it, 1 of them at another stage');
	});
	it('says of a step taken out what leaves the project, and what was issued and stays', async () => {
		const { app, html } = await opened(null, false, null, (app) => { app.catalog = { operations: [...ops, { id: 'project.remove_derivation_step', title: 'Remove Step', params: [] }] } as never; app.specify.removing = '1'; });
		app.specify.planned = [{ ...app.specify.planned[0], event: 'Cruise', issued: [{ specification: 'Flight Screened', revision: 'A', now: '', object: 'Flight Screened' }] }] as never;
		const said = text('<' + part(html(), 'remove-ask').split('</div>')[0]);
		expect(said).not.toContain('leaves the project');
		expect(said).toContain('Remove step 1? Flight Screened stays: it was issued. What rests on it is stale.');
	});
	it('names the revision in work and not the name of its record alone', async () => {
		const { app, html } = await opened();
		app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.map((each) => (each.derives ? { ...each, name: 'Truck Climb Derivation (2)' } : each)) };
		Object.assign(app.specify, { read: { ...app.specify['read'], toIssue: [{ specification: 'X', name: 'X', revision: 'C', level: '', duration: '' }] } });
		expect(text(part(html(), 'record-shown').split('</')[0])).toContain('Truck Climb, revision C in work');
	});
	it('starts a derivation from the note that says nothing is recorded', async () => {
		const { app, html } = await opened();
		Object.defineProperty(app.specify, 'unrecorded', { get: () => 'No derivation is started for this event.' });
		expect(text(part(html(), 'unrecorded').split('</p>')[0])).toContain('Start Next Revision');
		app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.filter((each) => !each.derives) };
		expect(text(part(html(), 'unrecorded').split('</p>')[0])).toMatch(/No derivation is started for this event\. Start a Derivation/);
	});
	it('says of a result that is out of date that it is', async () => {
		const { app, html } = await opened(null, false, null, (app) => { app.specify.result = { title: 'What It Issues', views: [table(['Now'], ['As issued'])] }; });
		expect(html()).not.toContain('result-old');
		Object.defineProperty(app.specify, 'resultOld', { get: () => true });
		expect(text('<' + part(html(), 'result-old').split('</p>')[0])).toContain('The project has changed since this was run.');
	});
	it('says what will be issued in the reading, and leaves the form in reach under the stages', async () => {
		const { app, html } = await opened();
		app.specify.pickStage(app.specify.stages.findIndex((each) => each.name === 'Check and issue'));
		Object.assign(app.specify, { read: { ...app.specify['read'], toIssue: [{ specification: 'X', name: 'X', revision: 'B', level: '', duration: '' }] } });
		expect(html().indexOf('data-testid="to-issue"')).toBeGreaterThan(html().indexOf('aria-label="The reading"'));
	});
	it('says how a revision differs from the one before, in the words of its sheet', async () => {
		const { app, html } = await opened();
		const change = (words: string) => { app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.map((each) => ('events' in each ? { ...each, events: (each.events as LifeEvent[]).map((one) => ({ ...one, change: { before: 'A', words } })) } : each)) } as never; };
		change('the overall level is 1.2 dB higher and the time on test is as it was');
		const said = 'Against revision A: The overall level is 1.2 dB higher and the time on test is as it was.';
		expect(text(part(html(), 'will-issue').split('</section>')[0])).toContain(said);
		app.specify.pickStage(app.specify.stages.findIndex((each) => each.name === 'Check and issue'));
		// what is to be issued is held against the one in force, and not the last issue against the one before it
		Object.assign(app.specify, { read: { ...app.specify['read'], toIssue: [{ specification: 'X', name: 'X', revision: 'C', level: '', duration: '', against: 'Against revision B: overall level -3.81 dB' }] } });
		const asked = text(part(html(), 'to-issue').split('</section>')[0]);
		expect(asked).toContain('Against revision B: overall level -3.81 dB');
		expect(asked).not.toContain(said);
	});
	const issuedAs = (revision: string, at: string, superseded_by: string | null) => ({ name: revision === 'A' ? 'Spec' : 'Spec Revision B', kind: 'specification', groups: [], issued: [{ environment: 'Life', specification: 'Spec', event: 'Cruise', revision, derivation: 'Record', superseded_by, at: `${at}T12:00:00+00:00`, label: `Spec, revision ${revision}, ${at}, ${superseded_by ? `superseded by ${superseded_by}` : 'in force'}` }] });
	it('lists each revision by letter, date and standing, the one in force first', async () => {
		const { app, html } = await opened('B');
		app.project.summary = { ...app.project.summary!, objects: [...app.project.summary!.objects, issuedAs('A', '2026-03-04', 'B'), issuedAs('B', '2026-03-05', null)] } as never;
		const said = text(part(html(), 'will-issue').split('</section>')[0]);
		expect(said).toMatch(/Spec, revision B, 2026-03-05 \d\d:\d\d [^,]+, in force .*Spec, revision A, 2026-03-04 \d\d:\d\d [^,]+, superseded by B/);
		app.specify.pickStage(app.specify.stages.findIndex((each) => each.name === 'Check and issue'));
		expect(text(part(html(), 'sheet').split('</section>')[0])).toMatch(/Spec, revision B, 2026-03-05 \d\d:\d\d [^,]+, in force .*Spec, revision A, 2026-03-04 \d\d:\d\d [^,]+, superseded by B/);
	});
	it('says under a comparison why it has no table of differences', async () => {
		const { html } = await opened(null, false, null, (app) => { app.specify.result = { title: 'Compare Revisions', views: [reading('Revision B against A', ['What changed', 'x', 'info'])] }; });
		expect(text(part(html(), 'comparison-lacks').split('</p>')[0])).toContain('The two are not drawn together');
	});
	it('shows of an issue both names, then the counts, the controls of one revision alone and the bands', async () => {
		const spectrum = { view: 'spectrum', title: 'Revision B against A', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' }, series: [] } as unknown as View;
		const { html } = await opened(null, false, null, (app) => {
			app.specify.result = { title: 'Issue Revision', views: [
				reading('To Look At', ['Name differs', 'Signed as A. Person, and the person at this station is B. Okafor. Both names are kept', 'warn']),
				reading('Revision B against A', ['What changed', '1 control is taken out, and 3 shocks are 6', 'info']), spectrum,
				{ ...table(['Control', 'In'], ['2Z+', 'Revision A, and not B']), title: 'Controls in one revision only' },
				{ ...table(['Channel', 'Band'], ['1Z+', '20 to 22 Hz']), title: 'Difference by band' }] };
		});
		const said = text(part(html(), 'specify-result'));
		const at = ['Name differs', 'Both names are kept', '3 shocks are 6', 'Controls in one revision only', 'Revision A, and not B', 'Difference by band'].map((each) => said.indexOf(each));
		expect(at.every((each) => each >= 0), String(at)).toBe(true);
		expect(at).toEqual(at.toSorted((a, b) => a - b));
	});
	it('says of an acceptance whose data changed that it no longer holds, and not that it is accepted', async () => {
		const { app, html } = await opened();
		app.project.summary = { ...app.project.summary!, objects: app.project.summary!.objects.map((each) => (each.derives ? { ...each, derives: { ...each.derives, accepted: [{ finding: 'Spikes', by: 'J. Doe', text: 'a known door', at: '2026-12-23T10:00:00Z', void: 'No longer holds: the data changed' }] } } : each)) };
		const said = text(part(html(), 'accepted').split('</section>')[0]);
		expect(said).toContain('VOID Spikes');
		expect(said).toContain('No longer holds: the data changed.');
		expect(said).not.toContain('ACCEPTED');
		expect(said).not.toContain('Withdraw');
	});
	it('keeps the sheets beside the form and not over it', async () => {
		const { app, html } = await opened('A');
		app.specify.pickStage(app.specify.stages.findIndex((each) => each.name === 'Check and issue'));
		const drawn = html();
		if (drawn.includes('data-testid="sheet"')) expect(drawn.indexOf('data-testid="form-title"')).toBeLessThan(drawn.indexOf('data-testid="sheet"'));
		else expect.fail('no sheet on show');
	});
});
