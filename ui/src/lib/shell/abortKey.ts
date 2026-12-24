/**
 * The abort key, Cmd or Ctrl and period, for a run live in any module. Every screen that shows the
 * key is a screen of one of these stores; the test holds the list to the screens.
 */

interface Runs {
	actions: { abort: { enabled: boolean } };
	abort(): unknown;
}

/** The stores whose run the key aborts. One run has the station at a time. */
export const ABORTS = [
	'acquire',
	'shock',
	'srs',
	'sine',
	'mixed',
	'twr',
	'explorer',
	'recorder',
	'playback',
	'modalTest',
	'mimo',
	'mimoShock',
	'mimoSine',
	'mimoMixed',
	'mimoTwr'
] as const;

export type Aborts = Record<(typeof ABORTS)[number], Runs>;

export function isAbortKey(e: Pick<KeyboardEvent, 'metaKey' | 'ctrlKey' | 'altKey' | 'shiftKey' | 'key' | 'code'>): boolean {
	return (e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && (e.key === '.' || e.code === 'Period');
}

/** The live run's store, or null with none live. */
export function runToAbort(app: Aborts): Runs | null {
	for (const name of ABORTS) if (app[name].actions.abort.enabled) return app[name];
	return null;
}
