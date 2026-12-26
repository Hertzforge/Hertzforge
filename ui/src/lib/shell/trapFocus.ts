/**
 * A box that is open keeps the keyboard: Tab goes round what is in it, Escape closes it, and the
 * focus goes back to what opened it when it goes. The first field takes the focus as it opens.
 */
const STOPS = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

/** The stop after `at` (or before it) among `count`, round the ends; one outside goes to an end. */
export function nextStop(at: number, count: number, back: boolean): number {
	if (count === 0) return -1;
	if (at < 0) return back ? count - 1 : 0;
	return (at + (back ? count - 1 : 1)) % count;
}

/** The focus on the first field of a box: as it opens, and again where an act turned off what held it. */
export function focusFirst(node: HTMLElement | null): void {
	node?.querySelector<HTMLElement>('[data-first]')?.focus();
}

export function trapFocus(node: HTMLElement, options: { close: () => void; opener?: HTMLElement | null; /** Escape and the return of the focus alone: Tab leaves, for a box beside live controls. */ loose?: boolean }) {
	const opener = options.opener ?? (document.activeElement as HTMLElement | null);
	const stops = () => [...node.querySelectorAll<HTMLElement>(STOPS)].filter((s) => s.offsetParent !== null);
	const first = node.querySelector<HTMLElement>('[data-first]') ?? stops()[0];
	first?.focus();
	const key = (e: KeyboardEvent) => {
		if (e.key === 'Escape') {
			e.preventDefault();
			e.stopPropagation();
			options.close();
		} else if (e.key === 'Tab' && !options.loose) {
			const all = stops();
			const to = nextStop(all.indexOf(document.activeElement as HTMLElement), all.length, e.shiftKey);
			e.preventDefault();
			all[to]?.focus();
		}
	};
	node.addEventListener('keydown', key);
	return {
		update: (next: typeof options) => (options = next),
		destroy() {
			node.removeEventListener('keydown', key);
			// not away from where the act that closed it has already gone
			const now = document.activeElement;
			if (!now || now === document.body || node.contains(now)) opener?.focus?.();
		}
	};
}
