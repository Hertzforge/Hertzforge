import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import { bandedView, LINES_ALPHA } from './bandView';
import { PAIR_COLORS } from './roles';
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
	it('draws the marker a curve is sent with, and says it beside its pattern', () => {
		const series = [{ ...view.series[0], marker: 'circle' }, { ...view.series[1], dash: [7, 4], dash_name: 'dashed', marker: 'square' }];
		const html = render(SpectrumPane as never, { props: { named: true, view: { ...view, series } } as never }).body;
		expect(html).toMatch(/title="Flight, [^"]*solid, circles"/);
		expect(html).toMatch(/title="Limit, [^"]*dashed, squares"/);
	});
	it('offers to list all only where some are not listed', () => {
		expect(drawn(24, 'reference')).not.toContain('spectrum-legend-all');
		expect(drawn(24, 'measured')).toContain('spectrum-legend-all');
	});
});

describe('one density on its bands', () => {
	it('is drawn with its own lines faint behind it, and not as a comparison of two', () => {
		const lines = [10, 12, 14, 16];
		const density = { name: '101X+', role: 'measured', x: lines, y: [1, 9, 1, 1], shape: 'steps', edges: [9, 11, 13, 15, 17], octave: [[5, 1]] };
		const alone = { ...view, series: [density], octave: { default: 6, widths: [{ per_octave: 6, x: [10.6, 14.2], edges: [8.9, 12.6, 17.8] }] } } as unknown as SpectrumView;
		const drawn = bandedView(alone);
		expect(drawn.lines).toBe(1);
		const html = render(SpectrumPane as never, { props: { view: drawn.view, styles: [undefined, { alpha: LINES_ALPHA }] } as never }).body;
		// the legend lists the density alone, in its role's color and neither of a comparison's
		expect(html).toContain('101X+');
		expect(html).not.toContain('101X+ (lines)');
		expect(PAIR_COLORS.filter((c) => html.includes(c))).toEqual([]);
	});
});

describe('the menu of band widths', () => {
	it('says the width drawn changes no judgment, which a run may make on its lines or on bands', () => {
		const html = render(SpectrumPane as never, { props: { view, spacing: 'bands', onspacing: () => {}, bandWidths: [3, 6], bandWidth: 6, onbandwidth: () => {} } as never }).body;
		const said = /data-testid="spectrum-band-width"[^>]* title="([^"]*)"/.exec(html)?.[1];
		expect(said).toBe('The width of the bands drawn; it changes nothing the run is judged on');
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
