/**
 * The System ID page: the page of a closed-loop test's run that shows its system identification,
 * apart from the pages of the run itself, and when a window turns to it and back.
 *
 * Any test type takes it by giving its screen a `SysidPageSpec` (`ScreenHooks.sysid`) and its run
 * (`ScreenOptions.run`): the page is added to a layout kept without one, and the window
 * turns to it when identification starts and to the operator's own page when the test does.
 */

import type { ScreenLayout, ScreenPage } from './types';

/** The page's id where the screen adds it: one of its own, so no numbered page is ever taken for it. */
export const SYSID_PAGE_ID = 'pg-sysid';
export const SYSID_PAGE_NAME = 'System ID';

/** What a test type's screen says of its System ID page. */
export interface SysidPageSpec {
	/** The page added to a layout without one, for a page area `aspect` wide. */
	page(aspect: number): ScreenPage;
	/** A plot type drawn on no other page, for a test type whose own layouts already have a page for it. */
	quantity?: string;
}

/** What a run is doing, as far as the page shown goes; null is anything else, the end included. */
export type SysidStage = 'identifying' | 'review' | 'test' | null;

/** The layout's System ID page, or null. */
export function sysidPageOf(layout: ScreenLayout, spec: SysidPageSpec): ScreenPage | null {
	return (
		layout.pages.find((p) => p.id === SYSID_PAGE_ID) ??
		(spec.quantity ? layout.pages.find((p) => p.panels.some((x) => x.kind === 'plot' && x.plot.quantity === spec.quantity)) : undefined) ??
		null
	);
}

/**
 * The layout with a System ID page: as it is when it has one, else with the page after the
 * operator's own, which stay as they are. A card the new page holds leaves the dock.
 */
export function withSysidPage(layout: ScreenLayout, spec: SysidPageSpec, aspect: number): ScreenLayout {
	if (sysidPageOf(layout, spec)) return layout;
	const placed = new Set(layout.pages.flatMap((p) => p.panels.flatMap((x) => (x.kind === 'card' ? [x.card] : []))));
	const fresh = spec.page(aspect);
	const page = { ...fresh, panels: fresh.panels.filter((x) => x.kind === 'plot' || !placed.has(x.card)) };
	const held = new Set(page.panels.flatMap((x) => (x.kind === 'card' ? [x.card] : [])));
	return {
		...layout,
		pages: [...layout.pages, page],
		dock: { ...layout.dock, cards: layout.dock.cards.map((c) => (held.has(c.kind) ? { ...c, shown: false } : c)) }
	};
}

/**
 * Which page a window turns to as its run goes on. It turns once as each stage begins and never in
 * between, so a page the operator picks stays until the next one: to System ID as identification
 * begins and again as the hold for review does, and off it, to the page the operator had before, as
 * the test begins. A run that ends in identification turns nothing: the page shows why.
 */
export class SysidTurn {
	/** The run and stage last seen; undefined before the first look. */
	private seen: string | undefined;
	private before: string | null = null;

	/** The page to turn to now, or null to stay. */
	next(run: string | null, stage: SysidStage, layout: ScreenLayout, spec: SysidPageSpec, shown: string): string | null {
		const now = `${stage ?? ''}:${stage ? run : ''}`;
		const first = this.seen === undefined;
		if (now === this.seen) return null;
		this.seen = now;
		const sysid = sysidPageOf(layout, spec)?.id ?? null;
		if (!stage || !sysid) return null;
		if (stage !== 'test') {
			if (shown === sysid) return null;
			this.before = shown;
			return sysid;
		}
		// a window opened in the middle of a test stays on the page it opened on
		if (first || shown !== sysid) return null;
		const own = layout.pages.filter((p) => p.id !== sysid);
		return (own.find((p) => p.id === this.before) ?? own[0])?.id ?? null;
	}
}

/**
 * The phases of a test after its identification: a loop's, Mixed Mode's floor alone before its
 * other parts, and those of a test that fires pulses.
 */
const TEST_PHASES = ['floor_only', 'engaged', 'full_level', 'waiting', 'firing'];

/** The stage a run's state and phase stand for; the closed-loop test types name them alike. */
export function stageOf(run: { state: string; phase: string } | null | undefined): SysidStage {
	if (run?.state === 'review' && run.phase === 'awaiting_review') return 'review';
	if (run?.state !== 'running') return null;
	if (run.phase === 'sysid' || run.phase === 'coherence_gate') return 'identifying';
	return TEST_PHASES.includes(run.phase) ? 'test' : null;
}
