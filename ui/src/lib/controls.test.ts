/** One style of each shared control: a choice of a few, a switch, and the mark beside an error. */
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import NumberField from './acquire/NumberField.svelte';
import ParamForm from './forms/ParamForm.svelte';

const LIB = 'src/lib';
const COMPONENTS = readdirSync(LIB, { recursive: true, encoding: 'utf8' }).filter((f) => f.endsWith('.svelte')).map((f) => ({ file: f, text: readFileSync(join(LIB, f), 'utf8') }));

describe('a choice of a few, on every screen', () => {
	it('is the shared segmented control wherever short choices are offered in a frame', () => {
		expect(COMPONENTS.length).toBeGreaterThan(200);
		expect(COMPONENTS.filter(({ text }) => /class="seg"|^\s*\.seg\b/m.test(text)).map((c) => c.file)).toEqual([]);
	});
	it('says the choice in force by aria-checked, which the shared style reads', () => {
		const base = readFileSync(join(LIB, 'theme/base.css'), 'utf8');
		expect(base).toContain(".aq-seg button[aria-checked='true']");
		for (const { file, text } of COMPONENTS)
			for (const [, body] of text.matchAll(/class="aq-seg[^>]*role="radiogroup"[^>]*>([\s\S]*?)<\/(?:div|span)>/g))
				for (const button of body.split('<button').slice(1)) expect(button, file).toContain('aria-checked=');
	});
});

describe('the forms of Analysis and Acquire', () => {
	const params = [
		{ name: 'keep', label: 'Keep', type: 'boolean', default: false },
		{ name: 'rate', label: 'Rate', type: 'number', default: 1, min: 0, unit: 'Hz' },
		{ name: 'kind', label: 'Kind', type: 'enum', default: 'a', options: [{ value: 'a', label: 'One' }, { value: 'b', label: 'Two' }] }
	];
	const form = render(ParamForm as never, { props: { params, values: { keep: true, rate: -1, kind: 'a' }, showAllErrors: true } } as never).body;
	it('draw a switch and a choice with the shared styles', () => {
		expect(form).toMatch(/<label class="aq-switch/);
		expect(form).toMatch(/class="aq-seg/);
	});
	it('mark an error with one mark, never the triangle of a warning', () => {
		const field = render(NumberField as never, { props: { id: 'n', label: 'Rate', value: -1, errors: ['Too low.'] } } as never).body;
		for (const drawn of [form, field]) {
			expect(drawn).toContain('data-mark="error"');
			expect(drawn).not.toContain('data-mark="warning"');
		}
	});
});

describe('a box of several lines', () => {
	const base = readFileSync(join(LIB, 'theme/base.css'), 'utf8');
	it('is as tall as its rows, not one control tall', () => {
		const one = /\ntextarea\.field \{([^}]*)\}/.exec(base)?.[1];
		expect(one).toMatch(/height: auto;/);
		expect(one).toMatch(/resize: vertical;/);
	});
	it('opens eight lines tall where rows or a record are pasted into it', () => {
		const pasted = COMPONENTS.flatMap(({ file, text }) => [...text.matchAll(/<textarea[^>]*>/g)].map(([tag]) => ({ file, tag }))).filter(({ file, tag }) => file.startsWith('acquire') && /class="field (mono|table-text)|shaker record/i.test(tag));
		expect(pasted.length).toBeGreaterThan(10);
		for (const { file, tag } of pasted) expect(tag, file).toContain('rows="8"');
	});
});
