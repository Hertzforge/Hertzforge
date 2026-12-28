import { describe, expect, it } from 'vitest';
import { broughtBy, endBrought, replacedOrigin, replacedWords, takeBrought } from './brought';
import { originWords, type SetupOrigin } from './setupFile';

const draft = () => ({ title: 'Flight Life, revision A', record: { document: 'Flight Life', clause: 'revision A' } });

describe('a reference that takes the place of the one a setup brought', () => {
	it('ends the title and the document that came with it, and they come back with it', () => {
		const d = draft();
		const b = broughtBy(d);
		endBrought(d, b, 'MIMO Random');
		expect(d).toEqual({ title: 'MIMO Random', record: { document: '', clause: '' } });
		takeBrought(d, b, 'MIMO Random');
		expect(d).toEqual(draft());
	});

	it('leaves what the operator typed since, and a title that names no document', () => {
		const d = draft();
		const b = broughtBy(d);
		d.title = 'Corner check';
		d.record = { document: 'Another', clause: '2' };
		endBrought(d, b, 'MIMO Random');
		expect(d).toEqual({ title: 'Corner check', record: { document: 'Another', clause: '2' } });
		takeBrought(d, b, 'MIMO Random');
		expect(d.record.document).toBe('Another');
		const own = { title: 'Bracket', record: { document: 'Flight Life', clause: '' } };
		endBrought(own, broughtBy(own), 'MIMO Random');
		expect(own).toEqual({ title: 'Bracket', record: { document: '', clause: '' } });
	});

	it('is said of the origin, once, and the controls the seed made still wait for limits', () => {
		const seed: SetupOrigin = { kind: 'seed', object: 'Flight Life', checksum: 'ab', made_controls: [3], standing: { state: 'issued', words: 'Setup seeded from "Flight Life", revision A, as issued.' } };
		expect(replacedOrigin(seed, null)).toBe(seed);
		const now = replacedOrigin(seed, replacedWords('/data/table6'));
		const said = 'Setup seeded from "Flight Life", revision A, as issued; its reference was since replaced by the reference imported here ("table6").';
		expect(now).toEqual({ kind: 'typed', made_controls: [3], standing: { state: 'marked', words: said } });
		expect(originWords(now, false)).toBe(said);
		expect(replacedOrigin(now, 'levels entered here')).toBe(now);
		const typed: SetupOrigin = { kind: 'typed' };
		expect(replacedOrigin(typed, 'x')).toBe(typed);
	});
});
