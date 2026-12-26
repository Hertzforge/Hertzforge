/**
 * Which verb of a row the pointer or the keyboard focus is on, and why that verb cannot run. The
 * reason is read from the live state each time, so the words change as the run does.
 */
import { getContext, setContext } from 'svelte';
import type { ActionState } from '../actions';

const KEY = Symbol('verb-hint');

export class VerbHint {
	#verb = $state.raw<(() => ActionState) | null>(null);

	show(verb: () => ActionState): void {
		this.#verb = verb;
	}

	/** Leave a verb; another one shown since stays. */
	leave(verb: () => ActionState): void {
		if (this.#verb === verb) this.#verb = null;
	}

	get words(): string | null {
		const s = this.#verb?.();
		return s && s.visible && !s.enabled ? s.reason : null;
	}
}

export const provideVerbHint = (hint: VerbHint): VerbHint => setContext(KEY, hint);
export const verbHint = (): VerbHint => getContext<VerbHint>(KEY);
