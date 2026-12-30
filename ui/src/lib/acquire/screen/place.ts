/** Where a small window stands: by its button, on the screen, and never over Stop and Abort. */

export interface Box {
	left: number;
	top: number;
	right: number;
	bottom: number;
}

export const GAP = 4;
export const EDGE = 8;

/** What no menu covers, wherever it is drawn: the Stop and the Abort of a run. */
export const KEPT_CLEAR = '[data-ends]';

/** Where those stand on the page now. */
export const keptClear = (): Box[] => [...document.querySelectorAll(KEPT_CLEAR)].map((each) => each.getBoundingClientRect()).filter((each) => each.width && each.height);

const over = (a: Box, b: Box) => a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

/**
 * The corner of a box `w` by `h` that opens from `anchor`: under it, or over it where there is no
 * room (`up` the other way round), lined up with its left or its right (`end`). Where that would
 * cover any of `clear`, it stands beside what it would cover, then over or under it; only where none
 * of these is on the screen is it left as it was.
 */
export function placed(anchor: Box, w: number, h: number, view: { width: number; height: number }, clear: readonly Box[] = [], end = false, up = false): { left: number; top: number } {
	const within = (x: number, y: number) => ({ left: Math.max(EDGE, Math.min(view.width - w - EDGE, x)), top: Math.max(EDGE, Math.min(view.height - h - EDGE, y)) });
	let y = up ? anchor.top - h - GAP : anchor.bottom + GAP;
	if (!up && y + h > view.height - EDGE && anchor.top - h - GAP >= EDGE) y = anchor.top - h - GAP;
	if (up && y < EDGE && anchor.bottom + GAP + h <= view.height - EDGE) y = anchor.bottom + GAP;
	const first = within(end ? anchor.right - w : anchor.left, y);
	const free = (at: { left: number; top: number }) => !clear.some((c) => over({ ...at, right: at.left + w, bottom: at.top + h }, c));
	if (free(first)) return first;
	const covered = clear.filter((c) => over({ ...first, right: first.left + w, bottom: first.top + h }, c));
	const all = { left: Math.min(...covered.map((c) => c.left)), top: Math.min(...covered.map((c) => c.top)), right: Math.max(...covered.map((c) => c.right)), bottom: Math.max(...covered.map((c) => c.bottom)) };
	const others = [within(all.left - w - GAP, first.top), within(all.right + GAP, first.top), within(first.left, all.top - h - GAP), within(first.left, all.bottom + GAP)];
	return others.find(free) ?? first;
}

/** Under the header of a run screen, where a box that no button anchors stands. */
const UNDER = 96;

/**
 * Where a box `w` by `h` stands that stays open beside a live run: in the middle, or beside what it
 * would cover of `clear`; and how high it may be, which is less where no place is clear of them.
 */
export function beside(w: number, h: number, view: { width: number; height: number }, clear: readonly Box[]): { left: number; top: number; height: number } {
	const height = view.height - UNDER - EDGE;
	const high = Math.min(h, height);
	const left = Math.max(EDGE, (view.width - w) / 2);
	const at = placed({ left, top: UNDER, right: left + w, bottom: UNDER - GAP }, w, high, view, clear);
	if (!clear.some((c) => over({ ...at, right: at.left + w, bottom: at.top + high }, c))) return { ...at, height: Math.min(height, view.height - EDGE - at.top) };
	// the highest stretch of the window between those in its way
	let best = { left: at.left, top: EDGE, height: 0 };
	let top = EDGE;
	const ahead = clear.filter((c) => at.left < c.right && c.left < at.left + w).sort((a, b) => a.top - b.top);
	for (const c of [...ahead, { top: view.height - EDGE + GAP, bottom: 0 }]) {
		if (c.top - GAP - top > best.height) best = { left: at.left, top, height: c.top - GAP - top };
		top = Math.max(top, c.bottom + GAP);
	}
	return best;
}

/** Keeps a fixed box where `beside` puts it for as long as it is open, while the panes and the run beside it move; `on` false leaves it to its own style. */
export function standBeside(node: HTMLElement, on: boolean) {
	let timer: ReturnType<typeof setInterval> | undefined;
	const place = () => {
		const to = beside(node.offsetWidth, node.scrollHeight + node.offsetHeight - node.clientHeight, { width: window.innerWidth, height: window.innerHeight }, keptClear());
		// as `Popover`: an older WebKit holds fixed boxes in the workspace and not in the window
		const box = node.getBoundingClientRect();
		const now = getComputedStyle(node);
		const css = { transform: 'none', left: `${Math.round(to.left - (box.left - (parseFloat(now.left) || 0)))}px`, top: `${Math.round(to.top - (box.top - (parseFloat(now.top) || 0)))}px`, maxHeight: `${Math.round(to.height)}px` };
		for (const [key, value] of Object.entries(css)) if (node.style[key as 'left'] !== value) node.style[key as 'left'] = value;
	};
	const set = (now: boolean) => {
		clearInterval(timer);
		timer = undefined;
		for (const key of ['transform', 'left', 'top', 'maxHeight'] as const) node.style[key] = '';
		if (!now) return;
		node.style.transform = 'none';
		place();
		timer = setInterval(place, 200);
	};
	set(on);
	return { update: set, destroy: () => clearInterval(timer) };
}
