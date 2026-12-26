/**
 * What a draft says of its reference: the title and the document a seed, a saved setup or a run
 * brought with it. Another reference given on the screen ends them, so no run is recorded as a test
 * to a specification whose reference it did not use; the one that was brought, taken up again,
 * brings them back. Words the operator typed since are the operator's, and stay.
 */

import type { SetupOrigin } from './setupFile';

/** The words that came with a reference, as they were when it did. */
export interface Brought {
	title: string;
	document: string;
	clause: string;
}

interface Worded {
	title: string;
	record: { document: string; clause: string };
}

/** The words `draft` holds of the reference it came with. */
export const broughtBy = (draft: Worded): Brought => ({ title: draft.title, document: draft.record.document, clause: draft.record.clause });

/** The title goes with the document only where it names it: one the operator chose stays. */
const named = (b: Brought) => !!b.document.trim() && b.title.includes(b.document.trim());

/** Another reference is given: what the draft still says of the one it came with is taken off, its title back to `blank`. */
export function endBrought(draft: Worded, b: Brought, blank: string): void {
	if (named(b) && draft.title === b.title) draft.title = blank;
	if (draft.record.document === b.document) {
		draft.record.document = '';
		if (draft.record.clause === b.clause) draft.record.clause = '';
	}
}

/** The reference that was brought is taken up again: its words come back where nothing was typed since. */
export function takeBrought(draft: Worded, b: Brought, blank: string): void {
	if (named(b) && draft.title === blank) draft.title = b.title;
	if (!draft.record.document && !draft.record.clause) {
		draft.record.document = b.document;
		draft.record.clause = b.clause;
	}
}

const SINCE = '; its reference was since replaced by ';

/**
 * `origin` once the reference it brought was replaced by `by`: the setup is the operator's own,
 * marked by what it was seeded from and by what took the reference's place, and the controls the
 * seed made still wait for their limits. An origin that names no specification is as it was.
 */
export function replacedOrigin(origin: SetupOrigin, by: string | null): SetupOrigin {
	if (!by) return origin;
	const from = origin.standing?.words ?? (origin.kind === 'seed' ? `Setup seeded from "${origin.object}"` : null);
	if (!from || from.includes(SINCE)) return origin;
	const { made_controls } = origin;
	return { kind: 'typed', standing: { state: 'marked', words: `${from.replace(/\.$/, '')}${SINCE}${by}.` }, ...(made_controls?.length ? { made_controls } : {}) };
}

/** The origin the screen's setup is headed by, with no origin where it has none. */
export const originNow = (origin: SetupOrigin | undefined, by: string | null): SetupOrigin | undefined => origin && replacedOrigin(origin, by);

/** The reference that took the place of the one brought: the file it is in, by its name, or the levels typed. */
export const replacedWords = (path: string | null): string => (path === null ? 'levels entered here' : `the reference imported here${path.trim() ? ` ("${path.trim().split(/[\\/]/).filter(Boolean).at(-1)}")` : ''}`);
