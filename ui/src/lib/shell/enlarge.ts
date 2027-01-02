/**
 * Escape gives a plot that fills the page its place back. It is heard anywhere on the page, so it is
 * careful whose key it takes: not one a field, a plot's own cursor or a drag has used, and not one
 * meant for a menu or a question open over the plot.
 */
const OVER = '[role="dialog"], [role="alertdialog"], [role="menu"], dialog[open]';
const FIELD = 'input, select, textarea, [contenteditable="true"]';

/** Whether an Escape pressed on `target` is for something other than the enlarged plot `node`. */
export function escapeIsTaken(node: HTMLElement, target: EventTarget | null, page: ParentNode = document): boolean {
	if ((target as HTMLElement | null)?.closest?.(FIELD)) return true;
	return [...page.querySelectorAll<HTMLElement>(OVER)].some((each) => each !== node && each.getClientRects().length > 0);
}

export function escapeRestores(node: HTMLElement, options: { on: boolean; restore: () => void }) {
	let taken = false;
	// what is open is looked at before anyone hears the key: a menu closes on it, and is gone by the time it comes back up
	const before = (e: KeyboardEvent) => {
		if (e.key === 'Escape' && options.on) taken = escapeIsTaken(node, e.target);
	};
	const after = (e: KeyboardEvent) => {
		if (e.key !== 'Escape' || !options.on || taken || e.defaultPrevented) return;
		e.preventDefault();
		options.restore();
	};
	window.addEventListener('keydown', before, true);
	window.addEventListener('keydown', after);
	return {
		update: (next: typeof options) => void (options = next),
		destroy() {
			window.removeEventListener('keydown', before, true);
			window.removeEventListener('keydown', after);
		}
	};
}
