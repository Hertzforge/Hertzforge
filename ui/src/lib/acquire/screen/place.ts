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
