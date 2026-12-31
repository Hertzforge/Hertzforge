/**
 * The edge that sizes a pane: dragged with the pointer, moved with the arrow keys (Shift for larger
 * steps), and a double-click for the default size. Every divider in the shell answers the same.
 */

import { tick } from 'svelte';

/** What an arrow key moves an edge by, in CSS pixels, and with Shift held. */
export const STEP = 16;
export const LONG_STEP = STEP * 4;

export interface Edge {
	/** Which way the edge moves: across for a pane beside others, up and down for one above or below. */
	across: boolean;
	/** Whether the pane grows as the edge moves right or down; false grows it to the left or up. */
	forward: boolean;
	/** The size now drawn; `node` is the edge. */
	from: (node: HTMLElement) => number;
	/** The size asked for, as the edge moves; `from` was asked once as the move began. */
	to: (size: number) => void;
	/** The edge was let go. */
	done?: () => void;
	/** The value a screen reader is told, set as the edge takes the focus and as it moves; without it the separator's own attribute stands. */
	value?: (node: HTMLElement) => number;
	/** Back to the default size. */
	reset: (node: HTMLElement) => void;
}

/** How far a key moves the edge, in the way the pane grows; null for a key that does not. */
export function keyStep(key: string, shift: boolean, across: boolean, forward: boolean): number | null {
	const ways: Record<string, number> = across ? { ArrowRight: 1, ArrowLeft: -1 } : { ArrowDown: 1, ArrowUp: -1 };
	const way = ways[key];
	if (way === undefined) return null;
	return way * (forward ? 1 : -1) * (shift ? LONG_STEP : STEP);
}

/** A Svelte action that makes `node`, a separator with its values, the edge of a pane. */
export function edge(node: HTMLElement, options: Edge) {
	let o = options;
	let stop: (() => void) | null = null;
	/** Told once what is drawn has followed the edge. */
	const tell = () => {
		if (o.value) void tick().then(() => node.setAttribute('aria-valuenow', String(Math.round(o.value!(node)))));
	};

	function down(e: PointerEvent) {
		if (e.button !== 0) return;
		e.preventDefault();
		node.focus();
		// the pointer is held: a frame it passes over (Simulate's) would keep it
		node.setPointerCapture?.(e.pointerId);
		const at = (ev: PointerEvent) => (o.across ? ev.clientX : ev.clientY);
		const start = at(e);
		const size = o.from(node);
		let moved = false;
		const move = (ev: PointerEvent) => {
			const by = at(ev) - start;
			if (!moved && Math.abs(by) < 2) return;
			moved = true;
			o.to(size + (o.forward ? by : -by));
		};
		const up = () => {
			node.removeEventListener('pointermove', move);
			node.removeEventListener('pointerup', up);
			node.removeEventListener('pointercancel', up);
			stop = null;
			if (moved) o.done?.();
			tell();
		};
		node.addEventListener('pointermove', move);
		node.addEventListener('pointerup', up);
		node.addEventListener('pointercancel', up);
		stop = up;
	}

	function key(e: KeyboardEvent) {
		if (e.altKey || e.metaKey || e.ctrlKey) return;
		const by = keyStep(e.key, e.shiftKey, o.across, o.forward);
		if (by === null) return;
		e.preventDefault();
		o.to(o.from(node) + by);
		o.done?.();
		tell();
	}

	const reset = () => o.reset(node);
	node.addEventListener('pointerdown', down);
	node.addEventListener('keydown', key);
	node.addEventListener('dblclick', reset);
	node.addEventListener('focus', tell);
	return {
		update: (next: Edge) => (o = next),
		destroy: () => {
			stop?.();
			node.removeEventListener('pointerdown', down);
			node.removeEventListener('keydown', key);
			node.removeEventListener('dblclick', reset);
			node.removeEventListener('focus', tell);
		}
	};
}
