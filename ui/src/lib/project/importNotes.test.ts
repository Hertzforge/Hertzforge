import { render } from 'svelte/server';
import { expect, it } from 'vitest';
import ImportNotes from './ImportNotes.svelte';

const drawn = (n: number) => render(ImportNotes as never, { props: { project: { importNotes: Array.from({ length: n }, (_, i) => `file: note ${i + 1}`) } } as never }).body.replace(/<!--.*?-->/g, '');

it('keeps the first few in sight and folds the rest, with how many there are', () => {
	const [first, more] = drawn(9).split('<details');
	expect(first.match(/<li>/g)).toHaveLength(3);
	expect(more).toContain('6 more notes');
	expect(more.match(/<li>/g)).toHaveLength(6);
});
it('folds nothing where one line would be folded', () => {
	expect(drawn(4)).not.toContain('<details');
});
