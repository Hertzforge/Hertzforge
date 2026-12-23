/**
 * When a test's setup is checked again. The service judges a setup against the channel table it
 * holds and the station selected, so a check stands for all three: the draft, the table and the
 * station. Checking again only when the draft changed left the errors of the old table counted
 * after the table that cured them was applied, and they held back Apply Setup until a setting was
 * edited.
 */
import { untrack } from 'svelte';
import type { AcquireState } from './store.svelte';

/** A test's store, as far as its check goes. */
interface CheckedStore {
	readonly acq: AcquireState;
	/** The draft, as text. */
	readonly key: string;
	/** The draft the check was made of; empty when no check stands. */
	checkedKey: string;
	scheduleCheck(): void;
}

/**
 * Check the draft again when it, the applied table or the station changes. Called inside a store's
 * `watch`. `due` names any other reason a check is wanted.
 */
export function recheckOnChange(store: CheckedStore, drafts: boolean, due: () => boolean = () => false) {
	let judged: string | null = null;
	$effect(() => {
		const key = store.key;
		const now = store.acq.judgedAgainst;
		const other = due();
		untrack(() => {
			// The check in hand was made against the table or station before this one.
			if (judged !== null && now !== judged) store.checkedKey = '';
			judged = now;
			if (drafts && key && (other || key !== store.checkedKey)) store.scheduleCheck();
		});
	});
}
