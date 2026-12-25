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
