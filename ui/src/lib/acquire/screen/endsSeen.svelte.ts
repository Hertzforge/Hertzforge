/**
 * Whether the Stop and Abort a run screen draws for itself (its Run card, or its run bar) are in
 * sight. A card can be folded, dragged under others, scrolled out of its dock or cut off by a low
 * window; the header line has Stop and Abort whenever these are not whole on the screen.
 *
 * What is asked is what the page shows, by the browser's own measure, and not what the layout says:
 * the layout knows the card is in the dock, and not that the dock is scrolled past it.
 */
export class EndsSeen {
	private seen = $state.raw<ReadonlyMap<Element, boolean>>(new Map());
	private heard = false;

	/** Until a screen has drawn its own, they are taken to be in sight: the header does not flash them. */
	get now(): boolean {
		const seen = this.seen;
		return !this.heard || [...seen.values()].some(Boolean);
	}

	say(node: Element, seen: boolean | null): void {
		this.heard = true;
		if (seen !== null && this.seen.get(node) === seen) return;
		const next = new Map(this.seen);
		if (seen === null) next.delete(node);
		else next.set(node, seen);
		this.seen = next;
	}

	/** On what holds a screen's own Stop and Abort (`use:`). */
	watch = (node: HTMLElement) => {
		this.say(node, true);
		if (typeof IntersectionObserver === 'undefined') return { destroy: () => this.say(node, null) };
		// nothing in it yet is nothing out of sight: a run that has not started has no Stop
		const eye = new IntersectionObserver((all) => this.say(node, !node.childElementCount || all.at(-1)!.intersectionRatio > 0.97), { threshold: [0, 0.5, 0.97, 1] });
		eye.observe(node);
		return {
			destroy: () => {
				eye.disconnect();
				this.say(node, null);
			}
		};
	};
}

/** This window's. One run screen is on show at a time. */
export const endsSeen = new EndsSeen();
