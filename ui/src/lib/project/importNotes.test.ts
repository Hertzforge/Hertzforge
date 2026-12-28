import { render } from 'svelte/server';
import { expect, it } from 'vitest';
import ImportNotes from './ImportNotes.svelte';
import { foldedNotes } from './importNotes';

it('says once what is said of several files, and names them', () => {
	const said = 'origin not stated: say it at Add Source.';
	expect(foldedNotes([`a.csv: ${said}`, 'c.csv: two channels', `b.csv: ${said}`, `d.csv: ${said}`, 'A partial file was removed.'])).toEqual([`a.csv, b.csv and d.csv: ${said}`, 'c.csv: two channels', 'A partial file was removed.']);
});

const drawn = (n: number) => render(ImportNotes as never, { props: { project: { importNotes: Array.from({ length: n }, (_, i) => `file: note ${i + 1}`) } } as never }).body.replace(/<!--.*?-->/g, '');

it('keeps the first few in sight and folds the rest, with how many there are', () => {
	const [first, more] = drawn(9).split('<details');
	expect(first.match(/<li>/g)).toHaveLength(2);
	expect(more).toContain('7 more notes');
	expect(more.match(/<li>/g)).toHaveLength(7);
});
it('folds nothing where one line would be folded', () => {
	expect(drawn(3)).not.toContain('<details');
});
