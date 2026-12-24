import { describe, expect, it } from 'vitest';
import { TEST_TYPES, type TestTypeId } from '$lib/acquire/testTypes.svelte';
import { abortAny, isAbortKey, runLevel, runState, type RunHost, type RunStores } from './liveRun';

const host = (enabled: boolean, aborted: string[], id: string): RunHost => ({ actions: { abort: { enabled } }, abort: () => aborted.push(id) });
const stores = (live: TestTypeId | null, aborted: string[]) => Object.fromEntries(TEST_TYPES.map((t) => [t.id, host(t.id === live, aborted, t.id)])) as unknown as RunStores;

describe('the abort key and the top bar', () => {
	it.each(TEST_TYPES.map((t) => t.id))('aborts a live %s run and no other', (id) => {
		const aborted: string[] = [];
		expect(abortAny(stores(id, aborted))).toBe(true);
		expect(aborted).toEqual([id]);
	});

	it('does nothing when no run can be aborted', () => {
		const aborted: string[] = [];
		expect(abortAny(stores(null, aborted))).toBe(false);
		expect(aborted).toEqual([]);
	});

	it('is Cmd or Ctrl and period, and nothing near it', () => {
		const key = { metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, key: '.', code: 'Period' };
		expect([isAbortKey(key), isAbortKey({ ...key, metaKey: true }), isAbortKey({ ...key, ctrlKey: true }), isAbortKey({ ...key, ctrlKey: true, shiftKey: true })]).toEqual([false, true, true, false]);
	});

	it("says a run's state in its own test's words, and a level only where there is one", () => {
		const r = host(true, [], 'x');
		expect(runState({ ...r, run: { state: 'review' }, stateWords: { review: 'Held' } })).toBe('held');
		expect(runState({ ...r, run: { state: 'running' } })).toBe('running');
		expect([runLevel(r), runLevel({ ...r, frame: null }), runLevel({ ...r, frame: { level_db: -6 } })]).toEqual([null, null, -6]);
	});
});
