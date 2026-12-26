/** The lists a cell's or a line's words hold, drawn as lists: every item whole, its numbers at the shell's precision. */
import { readFileSync } from 'node:fs';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { TableView } from '$lib/protocol/types';
import CellText from './CellText.svelte';
import { cellParts } from './cellText';
import TablePane from './TablePane.svelte';

const names = Array.from({ length: 24 }, (_, i) => `${4000 + i}X+`);
const listed = (all: string[]) => `[${all.map((n) => `'${n}'`).join(', ')}]`;
const text = (html: string) => html.replace(/<!--[^]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
const drawn = (words: string) => text(render(CellText as never, { props: { text: words } as never }).body);

describe('the words of a cell', () => {
	it('stay as they are where they hold no list', () => {
		for (const words of ['Descent 1 was changed', 'Level [g²/Hz]', 'Step 1 [0a1b2c3d]', 'row [3] of it', '']) expect(cellParts(words)).toEqual(words ? [{ kind: 'words', text: words }] : []);
	});

	it('give the breakpoints of a profile as rows, at four figures', () => {
		const said = drawn('[{"freq_hz": 20.0, "psd_g2_hz": 0.0013260919419851784}, {"freq_hz": 149.6235656094433, "psd_g2_hz": 0.001087170129930923}]');
		expect(said).toBe('Frequency [Hz] Density [g²/Hz] 20 0.001326 149.6 0.001087');
		expect(drawn('[3.0, 3.0]')).toBe('3, 3');
	});

	it('give records whose members are not all the same as rows too, blank where one has no such member', () => {
		const said = '[{"freq_hz": 20, "psd_g2_hz": 0.01}, {"freq_hz": 80, "slope_db_oct": 3}]';
		expect(cellParts(said)).toEqual([{ kind: 'rows', columns: ['Frequency [Hz]', 'Density [g²/Hz]', 'Slope [dB/octave]'], rows: [['20', '0.01', ''], ['80', '', '3']] }]);
	});

	it('say what differs between two lists, and hold both to their last name', () => {
		const now = ['4999X+', ...names.slice(1)];
		const said = drawn(`Record differs: was ${listed(names)} and is ${listed(now)}`);
		expect(said).toMatch(/^Record differs: was .* and is .* Differs in 1 of 24: 4000X\+, now 4999X\+$/);
		expect(said.split('24 items').length - 1).toBe(2);
		for (const name of new Set([...names, ...now])) expect(said).toContain(name);
		expect(said).not.toMatch(/[[\]']/);
	});

	it('are drawn so in a table that fits its width, and as sent in any other', () => {
		const view = { view: 'table', title: 'Fills', columns: ['Setting', 'Value'], rows: [['alarm', '[3.0, 3.0]']] } as unknown as TableView;
		const pane = (fit: boolean) => text(render(TablePane as never, { props: { view, fit } as never }).body);
		expect(pane(true)).toContain('alarm 3, 3');
		expect(pane(false)).toContain('[3.0, 3.0]');
	});
});

describe('a number with its unit', () => {
	it('stays on one line, and words do not', () => {
		const cells = ['4.31 in/s', '-0.12 g\u00b2/Hz', '1.2e+03 lbf', '86 %', '2 of 3 shakers were given a limit', 'Peak force'];
		const view = { view: 'table', title: 'Asked', columns: ['Cell'], rows: cells.map((cell) => [cell]) } as unknown as TableView;
		const html = render(TablePane as never, { props: { view, fit: true } as never }).body;
		const held = [...html.matchAll(/<td data-r="(\d+)"[^>]*class="([^"]*)"/g)].filter(([, , names]) => /\b(amount|num)\b/.test(names)).map(([, r]) => +r);
		expect(held).toEqual([0, 1, 2, 3]);
		expect(readFileSync(new URL('./TablePane.svelte', import.meta.url), 'utf8')).toMatch(/\n\ttd\.amount \{\s*white-space: nowrap;/);
	});
});

describe('a table of many columns of words', () => {
	const columns = ['Order', 'Test', 'Event', 'Specification', 'Axis or configuration', 'Levels, in order', 'Event lasts [s]', 'Controls', 'Not said yet'];
	const rows = [['1', 'Descent Limit Profile with Margin', 'Descent', 'Descent Limit Profile with Margin, revision A', '', '', '1200', '113Z+', 'the axis or configuration; the levels']];
	const pane = (more: Record<string, unknown>, rest = {}) => render(TablePane as never, { props: { view: { view: 'table', title: 'Series', columns, rows, ...rest }, ...more } as never }).body;

	it('stacks each row, a line for each heading, with a dash where there is nothing', () => {
		const said = text(pane({ fit: true }).split('data-testid="table-stacked"')[1]);
		expect(said).toContain('Order 1 Test Descent Limit Profile with Margin Event Descent Specification Descent Limit Profile with Margin, revision A Axis or configuration - Levels, in order - Event lasts [s] 1200 Controls 113Z+ Not said yet the axis or configuration; the levels');
		expect(said).not.toContain('Left blank');
	});

	it('stays a table where it is not asked to fit, and where its cells are numbers', () => {
		expect(pane({})).not.toContain('table-stacked');
		expect(pane({ fit: true }, { rows: [columns.map(() => '1.5')] })).not.toContain('table-stacked');
	});
});
