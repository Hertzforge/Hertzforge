/**
 * What the run controls say of the project: the test the run is in, and what became of the run once
 * it ended. The run controls are given a test's store and no more, so the window's project answers
 * for it here, as `acquireTable` does for the channel table; a page with no project says nothing.
 */

/** A line beside the run's controls; `again` offers to add the run now. */
export interface RunTold {
	tone: 'pass' | 'warn';
	text: string;
	again?: { label: string; act: () => void };
}

export interface RunInProject {
	/** Which test of the project the screen of this store works in; null for a store of no test. */
	testLine(store: object): string | null;
	/** What became of the run on that screen; null while there is nothing to say. */
	runLine(store: object): RunTold | null;
}

let latest: RunInProject | null = null;
export const setRunInProject = (now: RunInProject | null): void => void (latest = now);
export const runInProject = (): RunInProject | null => latest;
