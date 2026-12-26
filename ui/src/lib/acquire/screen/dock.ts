/**
 * The control dock as data: what changes it, and what the dock and the page tabs read of a screen.
 * A screen whose pages are grids of plots (`ScreenState`) and one whose pages are whole views (MIMO
 * Random's) keep the same dock, so its rules are here once. Each function changes the dock given.
 */

import { DOCK_SIZE } from './layout';
import type { CardKind, Dock } from './types';

/** What the dock draws from and changes. */
export interface DockHost {
	readonly dock: Dock;
	setDockSide(side: Dock['side']): void;
	setDockSize(px: number): void;
	setCardOpen(kind: CardKind, open: boolean): void;
	showCard(kind: CardKind, shown: boolean): void;
	moveCard(kind: CardKind, index: number): void;
}

/** A screen whose pages are whole views of a few kinds, for the page tabs. */
export interface ViewPagesHost {
	/** The kinds of page `+` offers. */
	readonly pageKinds: readonly { id: string; words: string }[];
	readonly pages: readonly { id: string; name: string }[];
	readonly page: { id: string; name: string };
	readonly layout: { rate: number };
	readonly error: string | null;
	readonly canAddPage: boolean;
	readonly canRemovePage: boolean;
	renaming: string | null;
	selectPage(id: string): void;
	addPage(kind: string): string | null;
	renamePage(id: string, name: string): boolean;
	removePage(id: string): boolean;
	movePage(id: string, by: -1 | 1): void;
	setRate(rate: number): void;
}

/** Put the dock on the right or at the bottom, or fold it to a rail (and open it again). */
export function setSide(d: Dock, side: Dock['side']): void {
	if (side === d.side) return;
	if (side === 'collapsed') {
		d.side = 'collapsed';
		return;
	}
	if (side !== d.restore) d.size = DOCK_SIZE[side].start;
	d.side = side;
	d.restore = side;
}

export function setSize(d: Dock, px: number): void {
	const b = DOCK_SIZE[d.restore];
	d.size = Math.round(Math.min(b.max, Math.max(b.min, px)));
}

export function cardOf(d: Dock, kind: CardKind) {
	return d.cards.find((c) => c.kind === kind) ?? null;
}

/** Move a card to `index` in the dock's order. */
export function moveCard(d: Dock, kind: CardKind, index: number): void {
	const i = d.cards.findIndex((c) => c.kind === kind);
	if (i < 0) return;
	const to = Math.max(0, Math.min(d.cards.length - 1, index));
	if (to === i) return;
	const [c] = d.cards.splice(i, 1);
	d.cards.splice(to, 0, c);
}

/** The card is in the dock and the dock is open: its title is in view, folded or not. */
export function inDock(d: Dock, kind: CardKind): boolean {
	return d.side !== 'collapsed' && !!cardOf(d, kind)?.shown;
}

/** Move a page one place earlier (-1) or later (+1) among the tabs. */
export function stepPage<P extends { id: string }>(pages: P[], id: string, by: -1 | 1): void {
	const i = pages.findIndex((p) => p.id === id);
	const j = i + by;
	if (i < 0 || j < 0 || j >= pages.length) return;
	[pages[i], pages[j]] = [pages[j], pages[i]];
}
