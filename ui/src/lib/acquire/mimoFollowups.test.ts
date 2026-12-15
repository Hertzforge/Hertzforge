/**
 * Findings from driving the MIMO screens from the desktop app on an NI cDAQ loopback (HMI pass,
 * 2026-12-14): the default rates are ones an NI 9234 runs exactly, and New Run does not leave the
 * last run's plots on MIMO Sine and MIMO Mixed.
 */
import { describe, expect, it } from 'vitest';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { View } from '$lib/protocol/types';
import { defaultMimoSetup } from './mimo/mimoSetup';
import { defaultMmixSetup } from './mimomixed/mmixSetup';
import { MmixViewsState } from './mimomixed/mmixViews.svelte';
import { MsineViewsState } from './mimosine/msineViews.svelte';

/** An NI 9234 runs 51200 Hz over a whole number from 1 to 31. */
const onNiGrid = (fs: number) => Number.isInteger(51200 / fs) && 51200 / fs <= 31;

describe('MIMO default rates', () => {
	it('are ones the NI 9234 runs exactly, so a first NI run is not refused at Start', () => {
		expect(onNiGrid(defaultMimoSetup().estimation.fs_hz)).toBe(true);
		expect(onNiGrid(defaultMmixSetup().estimation.fs_hz)).toBe(true);
	});
});

const control = { status: 'open', on: () => () => {}, request: async () => ({}) } as unknown as ServiceClient;
const opts = { setupTitle: () => null, showing: () => false, storage: null, session: null, events: null };
const view = { view: 'table', title: 'Controls', columns: [], rows: [] } as unknown as View;

describe('New Run on MIMO Sine and MIMO Mixed', () => {
	for (const [name, make] of [
		['MIMO Sine', (run: () => string | null | undefined) => new MsineViewsState(control, opts, run)],
		['MIMO Mixed', (run: () => string | null | undefined) => new MmixViewsState(control, opts, run)]
	] as const) {
		it(`${name} draws a frame only while it is the current run's`, () => {
			let run: string | null | undefined = 'r-1';
			const screen = make(() => run);
			const frame = (run_id: string) => ({ run_id, plots: [{ id: 'pl-1', quantity: 'control', views: [view] }] });
			(screen as unknown as { data: unknown }).data = frame('r-1');
			expect(screen.views('pl-1')).toEqual([view]);
			run = null;
			expect(screen.views('pl-1')).toEqual([]);
			run = 'r-2';
			expect(screen.views('pl-1')).toEqual([]);
			(screen as unknown as { data: unknown }).data = frame('r-2');
			expect(screen.views('pl-1')).toEqual([view]);
		});
	}
});
