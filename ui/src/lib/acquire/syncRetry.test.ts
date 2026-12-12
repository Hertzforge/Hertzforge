import { describe, expect, it } from 'vitest';
import { syncWithRetry, type RetryTimers, type Syncable } from './syncRetry';

/** A store whose reads fail `failures` times and then succeed. */
function store(failures: number): Syncable & { reads: number } {
	const s = {
		reads: 0,
		syncError: null as string | null,
		async sync() {
			s.reads += 1;
			s.syncError = s.reads <= failures ? 'laws.list got no response within 10 s.' : null;
		}
	};
	return s;
}

/** Timers run by hand: `fire()` runs the one pending, and the waits asked for are kept. */
function manualTimers() {
	let pending: (() => void) | null = null;
	const waits: number[] = [];
	const timers: RetryTimers = {
		set: (f, ms) => {
			pending = f;
			waits.push(ms);
			return 1;
		},
		clear: () => (pending = null)
	};
	return {
		timers,
		waits,
		get pending() {
			return pending !== null;
		},
		async fire() {
			const f = pending;
			pending = null;
			f?.();
			await Promise.resolve();
			await Promise.resolve();
		}
	};
}

const settle = async () => {
	await Promise.resolve();
	await Promise.resolve();
};

describe('syncWithRetry', () => {
	it('reads once and stops when the first read answers', async () => {
		const s = store(0);
		const t = manualTimers();
		syncWithRetry(s, () => true, 2000, 30000, t.timers);
		await settle();
		expect(s.reads).toBe(1);
		expect(t.pending).toBe(false);
	});

	it('tries again after a failed read, waiting twice as long each time up to the most', async () => {
		const s = store(5);
		const t = manualTimers();
		syncWithRetry(s, () => true, 2000, 10000, t.timers);
		await settle();
		for (let i = 0; i < 5; i++) await t.fire();
		expect(s.reads).toBe(6);
		expect(s.syncError).toBeNull();
		expect(t.waits).toEqual([2000, 4000, 8000, 10000, 10000]);
		expect(t.pending).toBe(false);
	});

	it('stops trying when the connection is no longer open', async () => {
		const s = store(10);
		const t = manualTimers();
		let open = true;
		syncWithRetry(s, () => open, 2000, 30000, t.timers);
		await settle();
		open = false;
		await t.fire();
		expect(s.reads).toBe(2);
		expect(t.pending).toBe(false);
	});

	it('stops trying when stopped', async () => {
		const s = store(10);
		const t = manualTimers();
		const stop = syncWithRetry(s, () => true, 2000, 30000, t.timers);
		await settle();
		expect(t.pending).toBe(true);
		stop();
		expect(t.pending).toBe(false);
		expect(s.reads).toBe(1);
	});
});
