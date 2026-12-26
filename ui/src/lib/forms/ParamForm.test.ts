/** The form of an operation's params, rendered: a field with a suggestion offers it, whatever its type. */
import { readFileSync } from 'node:fs';
import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';
import { readClasses, readShakers, writeClasses, writeShakers } from './told';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import type { ParamDescriptor } from '$lib/protocol/types';
import ParamForm from './ParamForm.svelte';
import { missingIn, readRows, writeRows } from './told';

const options = (n: number) => Array.from({ length: n }, (_, k) => ({ value: `way${k}`, label: `Way ${k}` }));
const field = (name: string, more: Record<string, unknown>) => ({ name, label: name, suggest: `project.suggest_${name}`, ...more }) as unknown as ParamDescriptor;
const FIELDS = [
	field('few', { type: 'enum', options: options(2), default: 'way0' }),
	field('many', { type: 'enum', options: options(9), default: 'way0' }),
	field('words', { type: 'string', default: '' }),
	field('size', { type: 'number', default: 1 })
];
const form = (props: Record<string, unknown>) =>
	render(ParamForm as never, { props: { params: FIELDS, values: { few: 'way1', many: 'way0', words: '', size: 1 }, ...props } as never }).body;
const button = (html: string, name: string) => html.split(`data-testid="param-${name}-suggest"`)[1]?.split('>')[1].split('<')[0];

describe('a field the service can suggest a value for', () => {
	it('has the button, a choice and a text as much as a number', () => {
		const html = form({ onsuggest: async () => null });
		expect(FIELDS.map((p) => button(html, p.name))).toEqual(['Suggest', 'Suggest', 'Suggest', 'Detect']);
	});

	it('says a field was worked in from its words, its list, its buttons and its arrow keys', () => {
		const source = readFileSync('src/lib/forms/ParamForm.svelte', 'utf8');
		const group = source.split('<div class="form {layout}"')[1].split('role="group"')[0];
		expect(['oninput={worked}', 'onclick={(e) => (worked(e)', 'onchange={(e) => (worked(e)'].filter((each) => !group.includes(each))).toEqual([]);
		expect(source.split('function step(')[1].slice(0, 90), 'an arrow key makes no input event').toContain('onedit?.(p.name)');
		expect(form({}).match(/data-param="\w+"/g)).toHaveLength(FIELDS.length);
	});

	it('says a value held that is not one of its choices, in the buttons and in the list', () => {
		const html = form({ values: { few: '7Z+', many: '7Z+', words: '', size: 1 } });
		const said = (name: string) => html.split(`data-testid="param-${name}-unlisted"`)[1]?.split('</p>')[0].split('>').slice(1).join('>');
		expect([said('few'), said('many')].map((each) => each?.replace(/<[^>]*>/g, ''))).toEqual(['Now 7Z+, which is not one of these.', 'Now 7Z+, which is not one of these.']);
		expect(form({})).not.toContain('-unlisted"');
	});

	it('has none where the form asks for no suggestion', () => {
		expect(form({})).not.toContain('-suggest"');
	});

	it('says under a choice why its value was suggested', () => {
		const html = form({ onsuggest: async () => null, notes: { few: { lead: 'Suggested.', text: 'Two drives, two controls.' } } });
		expect(html.split('data-testid="param-few-note"')[1]).toContain('Two drives, two controls.');
	});

	it('keeps the reason until the choice is changed', async () => {
		const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=none'));
		const a = app.analyze;
		app.analysis.request = vi.fn(async () => ({ value: 'way1', reason: 'Two drives, two controls.' })) as never;
		a.opId = 'project.fill';
		a.values = { 'project.fill': { few: 'way0' } };
		expect(await a.suggest(FIELDS[0])).toBe('way1');
		expect(a.notes).toEqual({});
		a.values = { 'project.fill': { few: 'way1' } };
		expect(a.notes.few.text).toBe('Two drives, two controls.');
		a.values = { 'project.fill': { few: 'way0' } };
		expect(a.notes).toEqual({});
	});
});

describe('a field of a physical quantity', () => {
	const params = [field('accel', { type: 'number', unit: 'g', reads: 'a bare number is in g', suggest: undefined })];
	const html = (value: unknown, readAs: Record<string, string> = { accel: 'No unit typed: read as g.' }) => render(ParamForm as never, { props: { params, values: { accel: value }, readAs, showAllErrors: true } as never }).body;

	it('shows a unit typed after the number, in place of its own, and what a bare number is read in', () => {
		const typed = html('100 m/s^2');
		expect(typed).toContain('value="100 m/s^2"');
		expect(typed).toContain('inputmode="text"');
		expect(typed).toContain('aria-invalid="false"');
		expect(typed).not.toContain('<span class="unit');
		expect(html(100)).toContain('<span class="unit');
		expect(html(100).split('data-testid="param-accel-reads"')[1]).toContain('No unit typed: read as g.');
	});

	it('says under the field what the number typed is read in, with its unit or without', () => {
		const note = (value: unknown) => html(value).split('data-testid="param-accel-reads"')[1].split('</p>')[0];
		expect(note('100 m/s^2')).toContain('Read in m/s^2, as typed.');
		expect(note('100 m/s^2')).not.toContain('No unit typed');
		expect(note(100)).toContain('No unit typed: read as g.');
	});

	it('takes no unit where the form does not ask for one', () => {
		expect(html('100 m/s^2', {})).toContain('Enter a number.');
	});
});

describe('a field that asks for one thing a line', () => {
	const box = (label: string, value = '') => render(ParamForm as never, { props: { params: [field('text', { label, type: 'string', suggest: undefined })], values: { text: value } } as never }).body;

	it('has several lines', () => {
		expect(render(ParamForm as never, { props: { params: [{ name: 'p', label: 'Conditions', type: 'string', multiline: true }], values: {} } as never }).body).toContain('<textarea');
		for (const label of ['Breakpoints: "Hz, level" per line', 'Pass conditions, one a line', 'Events, a line each (blank: all)']) expect(box(label), label).toContain('<textarea');
		expect(box('Reason')).not.toContain('<textarea');
	});

	it('keeps the lines of a value that has them', () => {
		expect(box('With', 'Flight 1\nFlight 2')).toMatch(/<textarea[^>]*>Flight 1\nFlight 2</);
	});
});

describe('a param of names and values', () => {
	const param = (structured: string) => [{ name: 'held', label: 'Held', type: 'string', default: '', multiline: true, structured }, { name: 'who', label: 'Who', type: 'string', default: '', structured: 'json_object' }] as unknown as ParamDescriptor[];
	it('has a row for each, with a name and a value, and no text to write them in', () => {
		const html = form({ params: param('name_value').slice(0, 1), values: { held: 'Run 1: 3 dB\nBay: 2: 1' } });
		expect(html.match(/data-testid="param-held-row"/g)).toHaveLength(2);
		for (const value of ['Run 1', '3 dB', 'Bay: 2']) expect(html).toContain(`value="${value}"`);
		expect(html).not.toContain('<textarea');
	});

	it('has who chose a value in its row, and no field of its own for it', () => {
		const html = form({ params: param('json_object'), values: { held: 'Window: hann', who: 'Window: default' }, choosers: { held: 'who' } });
		expect(html).toContain('Who chose value 1');
		expect(html).toMatch(/<option value="default" selected/);
		expect(html).not.toContain('data-testid="param-who"');
	});

	it('starts on an empty row', () => {
		expect(form({ params: param('json_object').slice(0, 1), values: { held: '' } }).match(/data-testid="param-held-row"/g)).toHaveLength(1);
	});
});

describe('what a choice rests on', () => {
	const rests = (help: string) => render(ParamForm as never, { props: { params: [{ name: 'preset', label: 'Margin', type: 'enum', default: 'free', options: [{ value: 'free', label: 'Own value' }, { value: 'std', label: 'A standard margin', help }] }], values: { preset: 'std' } } as never }).body;

	it('is said under it once it is chosen, and folded where it is long', () => {
		expect(rests('Table 1.').split('data-testid="param-preset-help"')[1]).toMatch(/^[^>]*>Table 1\./);
		expect(rests('Table 1. '.repeat(60))).toMatch(/<details[^>]*param-preset-help[^>]*><summary[^>]*>What this rests on/);
		expect(render(ParamForm as never, { props: { params: FIELDS, values: { few: 'way1', many: 'way0', words: '', size: 1 } } as never }).body).not.toContain('-help"');
	});
});

describe('a switch of the form', () => {
	it('keeps its hidden box inside itself, so that pressing it moves no page', () => {
		// a box placed absolutely with no placed parent hangs from the page: the browser scrolls the
		// window to it when it takes the focus, and the workspace is gone from sight
		const source = readFileSync(new URL('../theme/base.css', import.meta.url), 'utf8');
		expect(source).toMatch(/\.aq-switch input \{[^}]*position: absolute/);
		expect(source).toMatch(/\.aq-switch \{[^}]*position: relative/);
	});
});

describe('what a field says before it is run', () => {
	const formWith = (props: Record<string, unknown>) => {
		const app = new AppState(readConfig(''));
		const { body } = render(ParamForm, { props: { app, params: FIELDS, values: { few: 'way0', many: 'way0', words: '', size: 1 }, ...props } as never });
		return body.replace(/<!--.*?-->/g, '');
	};

	it('says in a word which field is needed, to a reader of the screen too', () => {
		const html = formWith({ required: ['words'] });
		expect(html.match(/-required"/g)).toHaveLength(1);
		expect(html).toMatch(/data-testid="param-words-required"[^>]*>needed</);
		expect(html).toContain('aria-required="true"');
		expect(formWith({})).not.toContain('-required"');
	});

	it('says beside a field that may be blank when it is needed, and marks it once it is', () => {
		const params = [{ name: 'order', label: 'Order', type: 'enum', default: '', options: [{ value: '', label: 'As the document has it' }], required_when: 'two documents meet' }];
		expect(formWith({ params, values: { order: '' } }).replace(/<[^>]+>/g, '')).toContain('Needed when two documents meet.');
		const marked = formWith({ params, values: { order: '' }, required: ['order'] });
		expect(marked).toContain('param-order-required');
		expect(marked).not.toContain('Needed when');
		expect(formWith({ params, values: { order: '' }, problems: { order: 'Say which.' }, showAllErrors: true }), 'the refusal says it').not.toContain('Needed when');
	});

	it('gives a field to each value of a row, and says which may be blank and which is missing', () => {
		const columns = [{ label: 'Band, "250-400"', unit: 'Hz' }, { label: 'Deepest', unit: 'dB' }, { label: 'Basis', optional: true }];
		const params = [{ name: 'notch_bands', label: 'Notch bands', type: 'string', multiline: true, default: '', columns }];
		const html = formWith({ params, values: { notch_bands: '250-400; 6; standard\n500-600; 3' } });
		expect(html.match(/data-testid="param-notch_bands-row"/g)).toHaveLength(2);
		expect(html).toContain('aria-label="Deepest, row 2"');
		expect(html.replace(/<[^>]+>/g, '')).toContain('may be blank');
		expect(readRows('250-400; 6', 3)).toEqual([['250-400', '6', '']]);
		expect(writeRows([['250-400', '6', ''], ['', '', '']])).toBe('250-400; 6');
		expect(missingIn(columns, '250-400; 6\n500-600')).toBe('Row 2 has no Deepest: fill it in.');
	});

	it('gives a motion its level as a choice, with a field only for one that is entered', () => {
		const params = [{ name: 'level_rx', label: 'Level of RX (blank: from the data; "zero"; or a level)', type: 'string', default: '' }];
		expect(formWith({ params, values: { level_rx: '' } })).not.toContain('param-level_rx-level');
		expect(formWith({ params, values: { level_rx: '' } }).replace(/<[^>]+>/g, ' ')).not.toContain('(blank');
		const readAs = { level_rx: 'A bare level is in g²/Hz.' };
		expect(formWith({ params, readAs, values: { level_rx: '' } })).not.toContain('A bare level');
		expect(formWith({ params, readAs, values: { level_rx: '0.01' } })).toContain('A bare level');
		expect(formWith({ params, values: { level_rx: 'zero' } })).not.toContain('param-level_rx-level');
		expect(formWith({ params, values: { level_rx: '20: 0.01; 2000: 0.02' } })).toMatch(/data-testid="param-level_rx-level"[^>]*value="20: 0.01; 2000: 0.02"/);
	});

	it('tells the choices apart by what each assumes, needs and is for, before one is chosen', () => {
		const option = (value: string) => ({ value, label: `Way ${value}`, assumes: `A ${value}`, needs: `N ${value}`, use_when: `U ${value}` });
		const params = [{ name: 'cross', label: 'Cross terms', type: 'enum', options: [option('a'), option('b')] }];
		const words = formWith({ params, values: {} }).replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
		expect(words).toMatch(/Compare the 2 ways Way a Choose Assumes A a Needs N a Use it when U a Way b Choose Assumes A b/);
		expect(formWith({ params, values: {} })).toMatch(/<details class="compare[^>]*open/);
		const wrong = formWith({ params, values: {}, showAllErrors: true });
		expect(wrong.indexOf('Choose one of the options.'), 'what is wrong is said before the comparison').toBeLessThan(wrong.indexOf('class="compare'));
		expect(wrong).toContain('Choose one of the options.');
		const chosen = formWith({ params, values: { cross: 'b' } });
		expect(chosen).toContain('param-cross-rests');
		expect(chosen).not.toMatch(/<details class="compare[^>]*open/);
	});

	it('sets a few ways that each say what they hold beside each other, whole, and names the default in words', () => {
		const help = (of: string) => `${of} holds this much and costs that much. `.repeat(9).trim();
		const params = [{ name: 'rule', label: 'The profile holds', type: 'enum', default: 'mean', options: [{ value: 'mean', label: 'Mean', help: help('Mean') }, { value: 'steps', label: 'Steps', help: help('Steps') }] }];
		const html = formWith({ params, values: { rule: 'steps' } });
		const words = html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
		expect(words).toContain(`Mean the program's default ${help('Mean')}`);
		expect(words).toContain(`Steps ${help('Steps')}`);
		expect(words.match(/the program's default/g)).toHaveLength(1);
		expect(html).not.toContain('<details');
		expect(html).toMatch(/data-testid="param-rule-steps"[^>]*checked/);
		// a short word on each stays under a plain choice
		expect(formWith({ params: [{ ...params[0], options: params[0].options.map((o) => ({ ...o, help: 'Short.' })) }], values: { rule: 'mean' } })).not.toContain('class="readings');
	});

	it('marks what is picked of a list whose entries have a space in them', () => {
		const options = ['Axis', 'Control law'].map((value) => ({ value, label: value }));
		const html = formWith({ params: [{ name: 'clear', label: 'Clear', type: 'string', default: '' }], values: { clear: 'Control law' }, choices: { clear: { many: true, heading: 'Fields', options } } });
		expect(html.match(/aria-pressed="(true|false)"/g)).toEqual(['aria-pressed="false"', 'aria-pressed="true"']);
	});

	it('shows what is offered beside its field, to be taken by hand', () => {
		const html = formWith({ offers: { words: '20 to 2000 Hz' }, ontake: () => {} });
		expect(html).toMatch(/data-testid="param-words-offer"[\s\S]*?20 to 2000 Hz[\s\S]*?Use this/);
	});

	it('gives each field its name, and the note, the reason it is empty and what is wrong as its description', () => {
		const html = formWith({ params: [{ name: 'spec', label: 'Specification', type: 'enum', options: [], options_from: 'objects:specification', issued: true }, { name: 'by', label: 'By', type: 'string' }, { name: 'how', label: 'How', type: 'enum', default: 'a', options: [{ value: 'a', label: 'A' }, { value: 'b', label: 'B' }] }], values: { how: 'a' }, notes: { by: { text: 'Who signs.' } }, problems: { by: 'By is needed.' }, showAllErrors: true });
		expect(html).toMatch(/id="param-spec-none"[^>]*>[^<]*issued/i);
		const all = new Set([...html.matchAll(/\sid="([^"]+)"/g)].map((m) => m[1]));
		for (const [, ids] of html.matchAll(/aria-(?:describedby|labelledby)="([^"]+)"/g)) for (const id of ids.split(' ')) expect(all.has(id), id).toBe(true);
		expect(/<(?:input|textarea)[^>]*data-testid="param-by"[^>]*>/.exec(html)?.[0]).toMatch(/aria-describedby="[^"]*pf-by-note pf-by-err"/);
	});

	it('asks the class of each tone in a row, picked and not typed', () => {
		const text = '142.3: sine; 0.31 kHz: not a tone';
		expect(readClasses(text)).toEqual([['142.3', 'sine'], ['0.31 kHz', 'not a tone']]);
		expect(writeClasses(readClasses(text)!)).toBe(text);
		// a row begun is still a row; a word that is no class is left as text
		expect([readClasses('142.3: '), readClasses('142.3: loud'), readClasses('')]).toEqual([[['142.3', '']], null, []]);
		const params = [{ name: 'classes', label: 'Classes', type: 'string', default: '' }];
		expect(formWith({ params, values: { classes: text } }).match(/<option value="not a tone"/g)).toHaveLength(2);
		expect(formWith({ params, values: { classes: '142.3: loud' } })).toMatch(/<input[^>]*value="142.3: loud"/);
	});

	it('asks the limits of each shaker in a row of fields, and keeps a text it cannot read as text', () => {
		const line = '24X+: drive 50 N, stroke 25 mm, moving mass 20 kg, table 101X+';
		expect(readShakers(`${line}\n25X+: force 500 N`)).toEqual([['24X+', '50 N', '25 mm', '', '', '20 kg', '101X+'], ['25X+', '', '', '', '500 N', '', '']]);
		expect(writeShakers(readShakers(line)!)).toBe(line);
		expect([readShakers('24X+ drive 50 N'), readShakers('24X+: thrust 5 N'), readShakers('')]).toEqual([null, null, []]);
		const params = [{ name: 'shakers', label: 'Limits by shaker', type: 'string', default: '', multiline: true }];
		const html = formWith({ params, values: { shakers: line }, readAs: { shakers: 'one shaker to a line' } });
		expect(html).not.toMatch(/one shaker to a line/i);
		expect(html).toMatch(/aria-label="Moving mass, as &quot;20 kg&quot;, row 1"[^>]*value="20 kg"/);
		expect(formWith({ params, values: { shakers: 'as I typed it' } })).toMatch(/<textarea[^>]*data-testid="param-shakers"/);
	});
});

describe('a choice a person has to make', () => {
	const cross = { name: 'cross', label: 'Cross terms', type: 'enum', options: options(9) } as unknown as ParamDescriptor;
	const open = (props: Record<string, unknown>) => render(ParamForm as never, { props: { params: [cross], values: {}, ...props } as never }).body;

	it('says to choose one, and is no error until the form is run', () => {
		expect(open({})).toContain('Choose one</option>');
		expect(open({})).not.toContain('Choose one of the options.');
		expect(open({ showAllErrors: true })).toContain('Choose one of the options.');
	});

	it('keeps its warning sign whole beside a long refusal', () => {
		const source = readFileSync('src/lib/forms/ParamForm.svelte', 'utf8');
		expect(source.split('	.err :global(svg) {')[1]?.split('}')[0]).toContain('flex: none');
	});

	it('carries what the service refused of it, touched or not', () => {
		const html = open({ values: { cross: 'way1' }, refusals: { cross: 'State the FRFs as well.' } });
		expect(html).toContain('State the FRFs as well.');
		expect(html).toMatch(/<select[^>]*aria-invalid="true"/);
	});
});

describe('the unit a bare number is read in', () => {
	const said = (value: number) => render(ParamForm as never, { props: { params: [field('low', { type: 'number', unit: 'Hz', default: 20, reads: 'a bare number is in Hz', suggest: undefined })], values: { low: value }, readAs: { low: 'No unit typed: read as Hz.' } } as never }).body.includes('No unit typed');
	it('is said once in a form, under the first bare number typed', () => {
		const three = ['a', 'b', 'c'].map((name) => field(name, { type: 'number', unit: name === 'c' ? 's' : 'Hz', default: 20, reads: 'a bare number', suggest: undefined }));
		const html = render(ParamForm as never, { props: { params: three, values: { a: 20, b: 25, c: 26 }, readAs: { a: 'No unit typed: read as Hz.', b: 'No unit typed: read as Hz.', c: 'No unit typed: read as s.' } } as never }).body;
		expect(html.match(/No unit typed/g)).toHaveLength(1);
		expect(html.split('data-testid="param-b-reads"')[1]).toContain('No unit typed: read as Hz.');
	});
	it('is said once a bare number is typed, and not under a field as it opened, where the unit stands in it', () => {
		expect(said(20)).toBe(false);
		expect(said(25)).toBe(true);
	});
});

describe('a field that names channels', () => {
	const CHANNELS = { many: true, heading: 'Channels', options: [{ value: '1Z+', label: '1Z+' }, { value: '2Z+', label: '2Z+' }] };
	it('offers all of a list at one press, and none of a choice of one', () => {
		const props = (many: boolean) => ({ params: [{ name: 'records', label: 'Records', type: 'string', default: '', multiline: true }], values: { records: '1Z+' }, choices: { records: { ...CHANNELS, many } } });
		expect(form(props(true))).toContain('data-testid="param-records-all"');
		expect(form(props(false))).not.toContain('data-testid="param-records-all"');
	});
	it('says that blank is all of them', () => {
		const html = form({ params: [{ name: 'dofs', label: 'Channels', type: 'string', default: '', offers: 'source.dofs' }], values: { dofs: '' }, choices: { dofs: CHANNELS } });
		expect(html).toContain('placeholder="All"');
	});
	it('offers the names in each cell of a pair, which can still be typed', () => {
		const html = form({ params: [{ name: 'shared', label: 'Channels with one signal', type: 'string', default: '', multiline: true, columns: [{ label: 'Channel' }, { label: 'Same as' }] }], values: { shared: '1Z+; 2Z+' }, choices: { shared: { ...CHANNELS, many: false } } });
		const list = /<input[^>]* list="([^"]+)"/.exec(html)?.[1];
		expect(html).toContain(`<datalist id="${list}">`);
		expect(html.match(/<option value="[12]Z\+"/g)).toHaveLength(2);
		expect(html, 'the names are not listed a second time under the rows').not.toContain('shared-choices');
	});
});
