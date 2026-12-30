import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { ReportPageData } from '$lib/protocol/types';
import ReportPage from './ReportPage.svelte';

const x = Float64Array.of(10, 20);
const spectrum = { view: 'spectrum', title: 'T', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'g', unit: 'g', scale: 'log' }, series: [{ name: 'Level 0', role: 'measured', x, y: x }] };
const page = (views: unknown[]) => ({ title: 'R', marking: '', blocks: [{ kind: 'figure', block: 0, label: 'Figure 1', caption: 'A response', views }] }) as unknown as ReportPageData;

describe('a figure of a report', () => {
	it('leaves a spectrum room for its legend and its caption', () => {
		const html = render(ReportPage, { props: { page: page([spectrum]) } }).body;
		expect(html).toContain('A response');
		// the plot has its own least height; the box round it, its readout and its legend has none
		expect(html).toMatch(/class="view [^"]*">/);
		expect(html).not.toMatch(/class="view [^"]*" style="height: ?300px/);
	});
});

it('says the marker of each line of a grid of small plots beside its pattern, and none where it has none', () => {
	const grid = { columns: [''], rows: [{ label: '', cells: [[{ view: 0, caption: '1Z+' }]] }] };
	const key = (panels: unknown[]) => {
		const at = page([spectrum]);
		Object.assign(at.blocks[0], { grid, panels });
		return render(ReportPage, { props: { page: at } }).body.split('data-testid="report-panel-lines"')[1].split('</p>')[0].replace(/<[^>]+>/g, '');
	};
	expect(key([['Measured in the lab test', '', 'circle'], ['Given by the map', 'dashed', 'square']])).toMatch(/Measured in the lab test, solid, circles\s*Given by the map, dashed, squares/);
	expect(key([['Level', '']])).toMatch(/Level, solid(?!,)/);
});

it('writes the title once where the first block begins with it, as a sheet handed on alone does', () => {
	const sheet = (html: string) => render(ReportPage, { props: { page: { title: 'Specification Sheet: A & B', marking: '', blocks: [{ kind: 'text', block: 0, label: '', caption: '', html }] } as unknown as ReportPageData } }).body;
	expect(sheet('<h2>Specification Sheet: <code style="font: inherit">A &amp; B</code></h2>')).not.toContain('<h1');
	// as the service draws it: inside the block's own boxes, a level down
	expect(sheet('<div id="part-1"><div class="tight"><h3>Specification Sheet: <code>A &amp; B</code></h3></div></div>')).not.toContain('<h1');
	expect(sheet('<h2>Another Heading</h2>')).toContain('<h1');
});
