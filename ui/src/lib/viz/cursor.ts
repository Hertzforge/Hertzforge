/**
 * Linked cursors. Panes that share a `link` name share one cursor position on x: hover one and
 * the others draw the line and readout at the same x. Framework-free so uPlot hooks can drive it
 * synchronously and tests can exercise it without a DOM.
 */

export interface CursorState {
	/** x in data units, or null when no pane in the group is hovered. */
	x: number | null;
	/** Id of the pane the pointer is in. */
	source: string | null;
}

type Listener = (state: CursorState) => void;

export class CursorHub {
	private groups = new Map<string, CursorState>();
	private listeners = new Map<string, Set<Listener>>();

	get(group: string): CursorState {
		return this.groups.get(group) ?? { x: null, source: null };
	}

	/** Pane `source` moved the cursor to `x`. */
	set(group: string, x: number, source: string): void {
		if (!Number.isFinite(x)) return this.clear(group, source);
		const prev = this.groups.get(group);
		if (prev && prev.x === x && prev.source === source) return;
		this.emit(group, { x, source });
	}

	/** Pane `source` lost the pointer. Ignored if another pane has taken the cursor since. */
	clear(group: string, source: string): void {
		const prev = this.groups.get(group);
		if (!prev || prev.x === null || prev.source !== source) return;
		this.emit(group, { x: null, source: null });
	}

	subscribe(group: string, listener: Listener): () => void {
		let set = this.listeners.get(group);
		if (!set) this.listeners.set(group, (set = new Set()));
		set.add(listener);
		listener(this.get(group));
		return () => {
			set!.delete(listener);
			if (set!.size === 0) {
				this.listeners.delete(group);
				this.groups.delete(group);
			}
		};
	}

	private emit(group: string, state: CursorState): void {
		this.groups.set(group, state);
		for (const l of [...(this.listeners.get(group) ?? [])]) l(state);
	}
}

/** The shell's one hub. */
export const cursors = new CursorHub();

/**
 * Playback positions. A shape view playing measured motion sets its time here and a spectrum with
 * the same group draws it as a line; dragging the line sets it back, and the shape view seeks
 * there. Unlike the hover cursor the group is one result's, so two animations never drive each other.
 */
export const playheads = new CursorHub();

/** The playhead group of `link` within `scope` (a result), or the link alone outside one. */
export function playheadGroup(link: string, scope?: string): string {
	return scope ? `${scope}/${link}` : link;
}

/**
 * `x` held within the x the curves span: a line dragged or clicked past the first or last point
 * stops there, since nothing past them can be read.
 */
export function withinData(x: number, series: readonly { x: ArrayLike<number> }[]): number {
	let lo = Infinity;
	let hi = -Infinity;
	for (const s of series) {
		for (let i = 0; i < s.x.length; i++) {
			const v = s.x[i];
			if (!Number.isFinite(v)) continue;
			if (v < lo) lo = v;
			if (v > hi) hi = v;
		}
	}
	return lo <= hi ? Math.min(hi, Math.max(lo, x)) : x;
}
