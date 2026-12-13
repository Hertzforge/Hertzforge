/**
 * Reading a test type's state from the control service when the connection opens, tried again
 * when the read fails. A read can fail with nothing wrong but a slow first answer (2026-12-12,
 * Windows bench: the law catalog took longer than the request timeout at connect), and before
 * this the screen then stayed "Not Set Up" until the app was restarted.
 */

/** A store read from the control service, which says whether its last read failed. */
export interface Syncable {
	sync(): Promise<void>;
	readonly syncError: string | null;
}

export interface RetryTimers {
	set: (f: () => void, ms: number) => unknown;
	clear: (handle: unknown) => void;
}

const REAL_TIMERS: RetryTimers = {
	set: (f, ms) => setTimeout(f, ms),
	clear: (h) => clearTimeout(h as ReturnType<typeof setTimeout>)
};

/**
 * Read `store` now and, while its read fails and `isOpen()` holds, again after `firstMs`, then
 * after twice as long each time up to `mostMs`. Returns the stopper (call it when the connection
 * drops or the screen goes away); a read that succeeds stops the retries itself.
 */
export function syncWithRetry(store: Syncable, isOpen: () => boolean, firstMs = 2000, mostMs = 30000, timers: RetryTimers = REAL_TIMERS): () => void {
	let stopped = false;
	let handle: unknown;
	let wait = firstMs;
	const attempt = async () => {
		await store.sync();
		if (stopped || store.syncError === null || !isOpen()) return;
		handle = timers.set(() => void attempt(), wait);
		wait = Math.min(wait * 2, mostMs);
	};
	void attempt();
	return () => {
		stopped = true;
		if (handle !== undefined) timers.clear(handle);
	};
}
