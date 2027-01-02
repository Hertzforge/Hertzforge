/**
 * The run that is live, whatever its test type: what the top bar shows of it and what the abort
 * key ends, from any workspace. The type of `RunStores` names every test type, so one that is
 * added and not listed here does not compile.
 */
import { STATE_WORDS } from '$lib/acquire/words';
import type { TestTypeId } from '$lib/acquire/testTypes.svelte';

export interface RunHost {
	actions: { stop: { visible: boolean; enabled: boolean; reason?: string | null }; abort: { enabled: boolean } };
	stop(): unknown;
	abort(): unknown;
	run?: { state: string } | null;
	stateWords?: Record<string, string>;
	frame?: unknown;
}

export type RunStores = Record<TestTypeId, RunHost>;

/** A series plays nothing itself: its test is the MIMO Random run, which is aborted there and once. */
export const SERIES_RUN: RunHost = { actions: { stop: { visible: false, enabled: false }, abort: { enabled: false } }, stop: () => undefined, abort: () => undefined };

/** The state of a run in words, in a line: "running". */
export const runState = (r: RunHost): string => {
	const state = r.run?.state ?? 'running';
	return (r.stateWords?.[state] ?? (STATE_WORDS as Record<string, string>)[state] ?? state).toLowerCase();
};

/** The level its test holds under full level, where its frames say one. */
export const runLevel = (r: RunHost): number | null => {
	const level = (r.frame as { level_db?: unknown } | null | undefined)?.level_db;
	return typeof level === 'number' ? level : null;
};

/** Whether a key is the abort key: Cmd or Ctrl and period. */
export const isAbortKey = (e: Pick<KeyboardEvent, 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey' | 'key' | 'code'>): boolean =>
	(e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && (e.key === '.' || e.code === 'Period');

/** Abort whichever run can be aborted. False when none can. */
export function abortAny(stores: RunStores): boolean {
	const host = Object.values(stores).find((s) => s.actions.abort.enabled);
	if (!host) return false;
	void host.abort();
	return true;
}
