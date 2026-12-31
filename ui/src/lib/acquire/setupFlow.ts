/**
 * What stands between a setup and its run, in one place for every test screen: why Proceed to Run
 * waits, the footer's one line, and why Start waits once the setup is on the service. The footer,
 * the state chip and the run's verbs read the same answer, so none says ready while another holds.
 */
import type { ActionId, ActionState, SetupStatus } from './actions';
import { TABLE_RESTORED_WAIT } from './actions';
import { readyNote } from './words';

/** A setup section's tab: its name and what is wrong in it. */
export interface FlowTab {
	label: string;
	errors: number;
	warnings: number;
}

/** What a test's store says of the run ahead. */
export interface FlowHost {
	isLive: boolean;
	isController: boolean;
	busy: string | null;
	run: { state: string } | null;
	setupStatus: SetupStatus;
	actions: Record<ActionId, ActionState>;
	primary: ActionId | null;
	/** All that holds Start beside the setup itself, where the test can say it before Start; the screen lists it. */
	startNeeds?: string[];
	/** Whether the service is reading the setup now, the setup as drafted, and the one its last answer was for. */
	checking?: boolean;
	key?: string;
	checkedKey?: string | null;
}

/** What the window's channel table and seed bar say of it. */
export interface FlowStation {
	/** Why a run waits on a seed not yet taken. */
	seedAwaited: string | null;
	/** The service holds a channel table nobody has applied. */
	restored: unknown;
}

export interface FlowNote {
	tone: 'info' | 'warn' | 'pass';
	text: string;
}

/** "Fix the 8 errors on Channels first.", or null when no section has one. */
export function errorsFirst(tabs: FlowTab[]): string | null {
	const wrong = tabs.filter((t) => t.errors > 0);
	const n = wrong.reduce((sum, t) => sum + t.errors, 0);
	if (!n) return null;
	const names = wrong.map((t) => t.label);
	return `Fix the ${n === 1 ? 'error' : `${n} errors`} on ${names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`} first.`;
}

/** Why Proceed to Run waits, or null. An observer only looks, so it never waits. */
export function proceedHold(h: FlowHost, tabs: FlowTab[], station: FlowStation | null, own: string | null = null): string | null {
	if (!h.isController || h.isLive) return null;
	if (station?.seedAwaited) return station.seedAwaited;
	if (h.setupStatus === 'applied') return null;
	const wrong = own ?? errorsFirst(tabs);
	return wrong ?? (h.actions.apply.enabled ? null : h.actions.apply.reason);
}

/** Whether going to the run sends the setup on the screen first. Run in the header (`fresh` false) leaves a setup the service holds and this screen has not read as it is. */
export const appliesFirst = (h: Pick<FlowHost, 'isController' | 'isLive' | 'setupStatus' | 'actions'>, fresh: boolean): boolean =>
	h.isController && !h.isLive && h.setupStatus !== 'applied' && (fresh || h.setupStatus !== 'unread') && h.actions.apply.enabled;

/** Why Run in the header waits, or null: as Proceed to Run, but a run the service holds can be looked at whatever the draft lacks. */
export const runHold = (h: FlowHost, tabs: FlowTab[], station: FlowStation | null, own: string | null = null): string | null =>
	h.setupStatus === 'unread' ? (h.isController && !h.isLive ? (station?.seedAwaited ?? null) : null) : proceedHold(h, tabs, station, own);

/** Whether Proceed to Run opens on a new run: the last one ended and its setup still stands. The stopped run is behind Run in the header until then, and its recording stays. */
export const opensNew = (h: FlowHost): boolean => h.isController && h.run?.state === 'finished' && h.setupStatus === 'applied' && h.actions.reset.visible && h.actions.reset.enabled;

/** Why the run cannot start though the service holds the setup, or null. */
export function startHold(h: Pick<FlowHost, 'isController' | 'busy' | 'run' | 'actions'>): string | null {
	if (!h.isController || h.busy || (h.run?.state !== 'configured' && h.run?.state !== 'armed')) return null;
	const held = [h.actions.start, h.actions.arm].find((a) => a.visible);
	return held && !held.enabled ? held.reason : null;
}

/** How many things hold a verb, where the screen lists them. */
export const heldWords = (n: number, verb = 'Start'): string => `${n} things hold ${verb}, each listed with what to do.`;

/** What holds Start, every thing of it: the footer is always on show, and the Summary that lists them can be folded. */
const startWaits = (needs: string[]): string => (needs.length > 1 ? `Start waits for ${needs.length} things: ${needs.map((n, i) => `${i + 1}. ${n}`).join(' ')}` : `Start waits: ${needs[0]}`);

/** How many things stand before a run: the errors of every section, and what the start still needs or the setup lacks beside them. */
export const standing = (tabs: FlowTab[], startNeeds: number, missing: string | null): number => tabs.reduce((n, t) => n + t.errors, 0) + (startNeeds || (missing ? 1 : 0));

/** The setup footer's one line. `missing` is what the setup lacks beyond its fields: a stored model not loaded. */
export function flowNoteOf(h: FlowHost, tabs: FlowTab[], station: FlowStation | null, hold: string | null, liveNote = 'The run is live; the setup is locked until it ends.', missing: string | null = null): FlowNote {
	if (h.isLive) return { tone: 'info', text: liveNote };
	if (!h.isController) return { tone: 'info', text: 'Observing: the run the service holds is shown.' };
	// the errors come first; what holds Start beside them is named with them
	if (hold) return { tone: 'warn', text: h.startNeeds?.length && hold === errorsFirst(tabs) ? `${hold} ${startWaits(h.startNeeds)}` : hold };
	if (h.setupStatus === 'applied') {
		const waits = errorsFirst(tabs) ?? startHold(h);
		const needs = h.startNeeds ?? [];
		if (waits && waits === errorsFirst(tabs)) return { tone: 'warn', text: `The service holds this setup. ${needs.length ? `${waits} ${startWaits(needs)}` : `Start waits: ${waits}`}` };
		if (waits) return { tone: 'warn', text: `The service holds this setup. ${startWaits(needs.length > 1 ? needs : [waits])}` };
		if (missing) return { tone: 'warn', text: readyNote(tabs, missing) };
		return opensNew(h) ? { tone: 'pass', text: 'The service holds this setup. Proceed to Run opens a new run; Run, above, shows the last one until then.' } : { tone: 'pass', text: 'The service holds this setup.' };
	}
	if (h.setupStatus === 'unread') return { tone: 'warn', text: 'The service holds a setup this screen has not read back. Proceed to Run applies this one in its place; Run, above, shows the one it holds.' };
	// the setup may be complete and the station not: nothing arms on a table nobody has applied
	const needs = errorsFirst(tabs) ? [] : (h.startNeeds ?? []);
	if (needs.length > 1) return { tone: 'warn', text: `Proceed to Run applies the setup. ${startWaits(needs)}` };
	if (station?.restored) return { tone: 'warn', text: `Proceed to Run applies the setup. Start waits: ${TABLE_RESTORED_WAIT}` };
	if (needs.length) return { tone: 'warn', text: `Proceed to Run applies the setup. ${startWaits(needs)}` };
	if (missing) return { tone: 'warn', text: readyNote(tabs, missing) };
	// nothing is said to be complete before the service has read it as it stands
	if (!errorsFirst(tabs)) {
		if (h.checking) return { tone: 'info', text: 'The control service is checking this setup. Proceed to Run applies it.' };
		if (h.checkedKey !== undefined && h.checkedKey !== h.key) return { tone: 'info', text: 'The control service has not checked this setup yet. Proceed to Run applies it, and it is checked then.' };
	}
	return { tone: 'info', text: readyNote(tabs) };
}
