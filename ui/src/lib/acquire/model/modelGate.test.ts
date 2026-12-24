/** Mixed Mode's and TWR's run bars wait for a stored model as its card says: Start, Proceed and Apply Setup. */
import { describe, expect, it } from 'vitest';
import { mixedBarActions } from '../mixed/mixedVerbs';
import { twrBarActions, twrPrimary } from '../twr/twrVerbs';
import { NO_MODEL, type ModelGate } from './storedModel.svelte';

const ctx = (state: string, model: ModelGate) => ({ connected: true, controller: true, run: { state }, setup: 'applied', setupErrors: 0, busy: null, pending: null, model }) as never;
const BARS = [
	['Mixed Mode', (state: string, model: ModelGate) => mixedBarActions(ctx(state, model))],
	['TWR', (state: string, model: ModelGate) => twrBarActions(ctx(state, model))]
] as const;

describe.each(BARS)('the run bar of %s', (_, bar) => {
	it('holds Start until the model is loaded', () => {
		expect(bar('configured', NO_MODEL).start.enabled).toBe(true);
		const start = bar('configured', { ...NO_MODEL, startWhy: 'Load the stored model first.' }).start;
		expect([start.enabled, start.reason]).toEqual([false, 'Load the stored model first.']);
	});

	it('holds Proceed until the check is answered, and leaves Stop and Abort', () => {
		expect(bar('review', NO_MODEL).proceed.enabled).toBe(true);
		const held = bar('review', { ...NO_MODEL, proceedWhy: 'The run holds for the check.' });
		expect([held.proceed.enabled, held.proceed.reason]).toEqual([false, 'The run holds for the check.']);
		expect(held.stop.enabled && held.abort.enabled).toBe(true);
	});

	it('lets the setup be applied again to take a held model off', () => {
		expect(bar('configured', NO_MODEL).apply.enabled).toBe(false);
		expect(bar('configured', { ...NO_MODEL, remove: true }).apply.enabled).toBe(true);
	});
});

it('leads TWR to Apply Setup while a model waits to be taken off', () => {
	expect(twrPrimary(ctx('configured', NO_MODEL))).toBe('start');
	expect(twrPrimary(ctx('configured', { ...NO_MODEL, remove: true }))).toBe('apply');
});
