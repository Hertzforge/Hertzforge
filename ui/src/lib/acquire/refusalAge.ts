/**
 * A refusal is about the setup and the station as they stood: once either changes, it is old and
 * goes. One about a channel table changed under the screen stays: it says what to do with that
 * change.
 */
import type { Refusal } from './words';

const ABOUT_THE_CHANGE = new Set(['stale_revision']);

export class RefusalAge {
	private seen: Refusal | null = null;
	private at = '';

	/** Whether the refusal on show was made of another setup or table than `stamp` names. */
	old(refusal: Refusal | null, stamp: string): boolean {
		if (refusal !== this.seen) {
			this.seen = refusal;
			this.at = stamp;
		}
		return refusal !== null && this.at !== stamp && !ABOUT_THE_CHANGE.has(refusal.reason ?? '');
	}
}
