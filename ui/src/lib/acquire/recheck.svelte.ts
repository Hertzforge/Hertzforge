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
	/** A check is under way. */
	readonly checking: boolean;
	scheduleCheck(): void;
}

/** How long after a check that got no answer the first new one is asked for, and the longest wait, ms. */
export const ASK_AGAIN_MS = 2000;
const ASK_AGAIN_MAX_MS = 30_000;

/**
 * Ask again when a check ends with no answer: the service was too busy to reply in time. Without
 * this the setup had no verdict, and Apply Setup waited, until a setting was edited. Each further
 * try waits twice as long. Called inside a store's `watch`; `answered` says whether the draft as it
 * stands has its verdict.
 */
export function askAgainUnanswered(store: { readonly checking: boolean }, answered: () => boolean, ask: () => void) {
	let asked = false;
	let wait = ASK_AGAIN_MS;
	$effect(() => {
		if (store.checking) {
			asked = true;
			return;
		}
		if (!asked) return;
		asked = false;
		if (untrack(answered)) {
			wait = ASK_AGAIN_MS;
			return;
		}
		const timer = setTimeout(ask, wait);
		wait = Math.min(2 * wait, ASK_AGAIN_MAX_MS);
		return () => clearTimeout(timer);
	});
}

/**
 * Check the draft again when it, the applied table or the station changes. Called inside a store's
 * `watch`. `due` names any other reason a check is wanted.
 */
export function recheckOnChange(store: CheckedStore, drafts: boolean, due: () => boolean = () => false) {
	askAgainUnanswered(
		store,
		() => !drafts || !store.key || store.checkedKey === store.key,
		() => store.scheduleCheck()
	);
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
