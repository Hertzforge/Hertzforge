import { expect, it } from 'vitest';
import { foldedNotes } from './importNotes';

it('says once what is said of several files, and names them', () => {
	const said = 'origin not stated: say it at Add Source.';
	expect(foldedNotes([`a.csv: ${said}`, 'c.csv: two channels', `b.csv: ${said}`, `d.csv: ${said}`, 'A partial file was removed.'])).toEqual([`a.csv, b.csv and d.csv: ${said}`, 'c.csv: two channels', 'A partial file was removed.']);
});
