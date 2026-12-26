import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import type { ReadingView } from '$lib/protocol/types';
import ReadingPane from './ReadingPane.svelte';

const view: ReadingView = {
	view: 'reading',
	title: 'Result',
	rows: [
		{ label: 'Written to', value: 'the project', unit: null, status: 'info' },
		{ label: 'Plateau', value: 506.9, unit: 'g', status: 'info' },
		{ label: 'Check', value: 'over', unit: null, status: 'warn' }
	]
} as ReadingView;

describe('result cards', () => {
	const html = render(ReadingPane as never, { props: { view, layout: 'strip' } as never }).body;

	it('carry a mark only where there is a status to say, with its word', () => {
		expect(html.match(/class="mark /g)).toHaveLength(1);
		expect(html).toContain('>Warn</span>');
	});

	it('say what repeats in one card that counts it, and leave out nothing', () => {
		const note = (value: string, status = 'warn') => ({ label: 'Note', value, unit: null, status });
		const said = [note('the span is short here'), note('the floor is not stated'), { label: 'Check', value: 'over', unit: null, status: 'warn' }, note('the span is short here'), note('read as acceleration here', 'info')];
		const out = render(ReadingPane as never, { props: { view: { ...view, rows: said }, layout: 'strip' } as never }).body;
		expect(out.match(/data-testid="reading-row-Note"/g), 'one for each status').toHaveLength(2);
		const text = out.replace(/<!--.*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
		expect(text).toContain('Note, 2 of them the span is short here (2 times) the floor is not stated');
		expect(text).toContain('Check over');
		expect(text).toContain('read as acceleration here');
	});

	it('give a sentence the width of the strip, to be read as lines', () => {
		const wide = (value: string) => render(ReadingPane as never, { props: { view: { ...view, rows: [{ label: 'Note', value, unit: null, status: 'info' }] }, layout: 'strip' } as never }).body.includes(' several');
		expect([wide('the project'), wide('the span is too short for the lowest line asked for, which rests on one average')]).toEqual([false, true]);
	});

	it('set words as words and numbers as figures', () => {
		expect(html).toMatch(/class="value [^"]*num[^"]*"[^>]*>506\.9/);
		expect(html).not.toMatch(/class="value [^"]*num[^"]*"[^>]*>the project/);
	});
});
