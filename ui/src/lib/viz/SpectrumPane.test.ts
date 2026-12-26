import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import SpectrumPane from './SpectrumPane.svelte';
import type { SpectrumView } from '$lib/protocol/types';

const view: SpectrumView = {
	view: 'spectrum',
	title: 'Levels',
	x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
	y: { label: 'Level', unit: 'g²/Hz', scale: 'log' },
	series: [
		{ name: 'Flight', role: 'measured', x: [10, 20, 40], y: [1, 2, 1] },
		{ name: 'Limit', role: 'reference', x: [10, 20, 40], y: [2, 4, 2] }
	]
} as unknown as SpectrumView;
const values = (html: string) => [...html.replace(/<!--[^]*?-->/g, '').matchAll(/<span class="val num[^"]*">([^<]*)<\/span>/g)].map((m) => m[1]);

describe('the legend of a spectrum', () => {
	it('has no mark beside a name while no cursor is on the plot', () => {
		const html = render(SpectrumPane as never, { props: { view } as never }).body;
		expect(html).toContain('Flight');
		expect(values(html)).toEqual(['', '']);
	});
});

describe('what a legend says of its curves', () => {
	const drawn = (n: number, role: string) => render(SpectrumPane as never, { props: { named: true, view: { ...view, series: Array.from({ length: n }, (_, i) => ({ ...view.series[0], role, name: `${i}X+` })) } } as never }).body;
	it('names a curve of a role it does not know, and prints no word of code for it', () => {
		const html = drawn(1, 'swept_result');
		expect(html).toContain('title="0X+, line, solid"');
		expect(html).toContain('class="name');
		expect(html).not.toContain('swept_result');
	});
	it('offers to list all only where some are not listed', () => {
		expect(drawn(24, 'reference')).not.toContain('spectrum-legend-all');
		expect(drawn(24, 'measured')).toContain('spectrum-legend-all');
	});
});

describe('a legend that names every curve', () => {
	const many = (n: number, crowd?: string) => ({
		view: { ...view, series: Array.from({ length: n }, (_, i) => ({ ...view.series[0], name: `${i}X+` })) },
		styles: Array.from({ length: n }, () => ({ dash: [], dashName: 'solid', crowd })),
		named: true
	});
	const text = (props: object) => render(SpectrumPane as never, { props: props as never }).body.replace(/<!--[^]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

	it('lists all of a few', () => {
		const said = text(many(12));
		for (let i = 0; i < 12; i++) expect(said).toContain(`${i}X+ solid`);
		expect(said).not.toContain('shown');
	});

	it('says how many of many it shows, with a way to all of them', () => {
		expect(text(many(20))).toContain('8 of 20 curves listed. List all');
	});

	it('lists the reference and the limits first, and never leaves them out of a shortened list', () => {
		const sources = many(20);
		const own = [{ ...view.series[1], name: 'Specification' }, { ...view.series[1], name: 'Alarm, upper', role: 'tolerance' }];
		const said = text({ ...sources, view: { ...sources.view, series: [...sources.view.series, ...own] } });
		expect(said).toContain('8 of 22 curves listed.');
		expect(said).toMatch(/Specification dashed Alarm, upper dashed 0X\+/);
	});

	it('groups curves that share a look, says they do, and offers each by name', () => {
		const said = text(many(24, 'FIELD, simulated'));
		expect(said).toContain('24 curves: FIELD, simulated solid');
		expect(said).toContain('24 curves share a look.');
		expect(said).toMatch(/Name a curve All curves 0X\+ .* 23X\+/);
	});

	it('is as it was in a pane that does not ask for it', () => {
		const said = text({ ...many(24), named: false });
		expect(said).not.toContain('Name a curve');
		expect(said).toContain('23X+ solid');
	});
});
