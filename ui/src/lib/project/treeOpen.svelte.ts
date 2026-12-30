/**
 * Which tests and runs of the tree are open: a test until it is closed, a run once it is opened.
 * Kept for the page and not by the tree, which is drawn anew when its pane is.
 */
class TreeOpen {
	/** Tests closed and runs opened: what a person has changed. */
	private changed = $state.raw<ReadonlySet<string>>(new Set());

	private opensItself(key: string): boolean {
		return !key.startsWith('run:');
	}
	isOpen = (key: string): boolean => this.changed.has(key) !== this.opensItself(key);

	set(key: string, open: boolean): void {
		if (this.isOpen(key) === open) return;
		const next = new Set(this.changed);
		if (next.has(key)) next.delete(key);
		else next.add(key);
		this.changed = next;
	}
	toggle(key: string): void {
		this.set(key, !this.isOpen(key));
	}
	/** Open what a row stands in, so that it is seen. */
	reveal(under: readonly string[]): void {
		for (const key of under) this.set(key, true);
	}
}

export const treeOpen = new TreeOpen();
