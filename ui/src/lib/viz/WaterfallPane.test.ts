import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import WaterfallPane from './WaterfallPane.svelte';
import { OVER_STAGE } from './copyImage';

// the pane's teardown runs on the server too
globalThis.cancelAnimationFrame ??= () => {};

const view = {
	view: 'waterfall',
	title: 'Level',
	records: ['Requirement', 'Abort, high'],
	x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
	z: { label: 'Amplitude', unit: 'g', scale: 'lin' },
	offsets: [0, 2, 4],
	x_range: [5, 500],
	x_values: [5, 500, 5, 500],
	z_values: [1, 2, 3, 4],
	tones: ['reference', 'abort'],
	zones: [{ kind: 'abort', side: 'upper', station: 0, x: [5, 500], from: [1, 2], to: [4, 4] }]
};

describe('the key of a 3-D view', () => {
	it('lies under the stage and not over its axes', () => {
		const html = render(WaterfallPane as never, { props: { view, onparams: () => {} } as never }).body.replace(/<!--.*?-->/gs, '');
		const from = html.indexOf('<div class="stage');
		const key = html.indexOf('data-testid="waterfall-key"');
		expect(from).toBeGreaterThan(-1);
		expect(key).toBeGreaterThan(from);
		const between = html.slice(from, html.lastIndexOf('<', key));
		// every box opened with the stage is closed before the key begins
		expect(between.match(/<div\b/g)?.length).toBe(between.match(/<\/div>/g)?.length);
	});
});

describe('the note of what is not drawn', () => {
	it('names the Quantity control only where there is one', () => {
		const some = { ...view, note: 'Not drawn: units undefined (1 record). Choose it under Quantity.' };
		const drawn = (onparams?: () => void) => render(WaterfallPane as never, { props: { view: some, onparams } as never }).body;
		expect(drawn(() => {})).toContain('Choose it under Quantity.');
		expect(drawn()).toContain('Not drawn: units undefined (1 record).');
		expect(drawn()).not.toContain('under Quantity');
	});
});

describe('a copy of a 3-D view', () => {
	it('takes the words that say what a shaded span is, with the axes and the key', () => {
		const marked = { ...view, regions: [{ kind: 'segment', x0: 0.03, x1: 0.2465, label: 'Event 1, marked' }] };
		const html = render(WaterfallPane as never, { props: { view: marked, onparams: () => {} } as never }).body;
		const box = /<p class="([a-z]+)[^>]*data-testid="waterfall-marked"/.exec(html);
		expect(box, 'the span is said').not.toBeNull();
		expect(OVER_STAGE.split(', ')).toContain(`.${box![1]}`);
		for (const over of ['key', 'overlay']) expect(OVER_STAGE.split(', ')).toContain(`.${over}`);
	});
});
