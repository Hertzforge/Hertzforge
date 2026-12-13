/**
 * The MIMO TWR run screen draws only the current run's data: after New Run the last run's frame is
 * not drawn until the next run sends its own (the loopback bench, 2026-12-13).
 */
import { describe, expect, it } from 'vitest';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { MimoTwrData } from '$lib/protocol/mimoTwr';
import type { View } from '$lib/protocol/types';
import { MtwrViewsState } from './mtwrViews.svelte';

const control = { status: 'open', on: () => () => {}, request: async () => ({}) } as unknown as ServiceClient;
const opts = { setupTitle: () => null, showing: () => false, storage: null, session: null, events: null };
const view = { view: 'table', title: 'Plays', columns: [], rows: [] } as unknown as View;
const frame = (run_id: string | null) => ({ run_id, plots: [{ id: 'pl-1', quantity: 'plays', views: [view] }] }) as unknown as MimoTwrData;

describe('the MIMO TWR run screen', () => {
	it("draws a frame only while it is the current run's", () => {
		let run: string | null | undefined = 'mimo-twr-0001';
		const screen = new MtwrViewsState(control, opts, () => run);
		screen.data = frame('mimo-twr-0001');
		expect(screen.views('pl-1')).toEqual([view]);
		// New Run: the service reports no run yet, then the next run; the old frame is not drawn.
		run = null;
		expect(screen.views('pl-1')).toEqual([]);
		run = 'mimo-twr-0002';
		expect(screen.views('pl-1')).toEqual([]);
		screen.data = frame('mimo-twr-0002');
		expect(screen.views('pl-1')).toEqual([view]);
		// Before the run state has been read, the frame is drawn as it came.
		run = undefined;
		screen.data = frame('mimo-twr-0001');
		expect(screen.views('pl-1')).toEqual([view]);
	});
});
