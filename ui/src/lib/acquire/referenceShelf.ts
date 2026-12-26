/**
 * Where the browser keeps a reference that came whole with a setup or a seed, so that a reloaded
 * screen has it again. A matrix over a dozen controls holds more numbers than the draft's own
 * storage takes, so it is kept in the browser's database, and the draft's storage keeps only which
 * one it is and the controls it is for (`HeldMark`). It is a cache, as the draft is: the project
 * is where a setup is saved.
 */
import type { MimoReference } from '$lib/protocol/mimo';

/** Which kept reference a draft holds, and the controls it was given for. */
export interface HeldMark {
	id: string;
	controls: string[];
}

export interface ReferenceShelf {
	get(slot: string): Promise<{ id: string; reference: MimoReference } | null>;
	put(slot: string, kept: { id: string; reference: MimoReference } | null): Promise<void>;
}

const DATABASE = 'hertzforge.acquire';
const STORE = 'references';

/** The browser's own shelf, or null where it has no database. */
export function browserShelf(): ReferenceShelf | null {
	if (typeof indexedDB === 'undefined') return null;
	const run = <T>(mode: IDBTransactionMode, ask: (s: IDBObjectStore) => IDBRequest<T>): Promise<T> =>
		new Promise((done, fail) => {
			const opening = indexedDB.open(DATABASE, 1);
			opening.onupgradeneeded = () => void opening.result.createObjectStore(STORE);
			opening.onerror = () => fail(opening.error);
			opening.onblocked = () => fail(new Error('the database is held by another window'));
			opening.onsuccess = () => {
				const db = opening.result;
				const t = db.transaction(STORE, mode);
				const asked = ask(t.objectStore(STORE));
				t.oncomplete = () => (db.close(), done(asked.result));
				t.onerror = t.onabort = () => (db.close(), fail(t.error));
			};
		});
	return {
		get: async (slot) => (await run('readonly', (s) => s.get(slot))) ?? null,
		put: async (slot, kept) => void (await run<unknown>('readwrite', (s): IDBRequest => (kept ? s.put(kept, slot) : s.delete(slot))))
	};
}

/** The mark in a kept draft's text, or null. */
export function markIn(raw: string | null, nameOfMark: string): HeldMark | null {
	try {
		const m = (JSON.parse(raw ?? '{}') as Record<string, unknown>)[nameOfMark] as Partial<HeldMark> | undefined;
		return m && typeof m.id === 'string' && Array.isArray(m.controls) ? { id: m.id, controls: m.controls.map(String) } : null;
	} catch {
		return null;
	}
}

/** The member of a kept draft that holds the mark. */
export const MARK = 'held_reference';

/** Put a reference on the shelf under a mark of its own. A shelf that refuses it loses only the reload. */
export function shelve(shelf: ReferenceShelf | null, slot: string, reference: MimoReference | null): string {
	const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
	void shelf?.put(slot, reference && { id, reference: JSON.parse(JSON.stringify(reference)) as MimoReference }).catch(() => {});
	return id;
}

/** The reference `mark` names, or null when the shelf no longer holds that one. */
export async function takeDown(shelf: ReferenceShelf | null, slot: string, mark: HeldMark): Promise<MimoReference | null> {
	const kept = await shelf?.get(slot).catch(() => null);
	return kept?.id === mark.id ? kept.reference : null;
}

/** What a draft says of a reference it held and the browser no longer has. */
export const LOST_REFERENCE = 'The reference that came with the setup is no longer held: open the setup or take the seed again, or give the reference here.';
export const READING_REFERENCE = 'Reading the reference that came with the setup.';
