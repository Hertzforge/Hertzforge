/**
 * One window's MIMO TWR run screen: its pages of plots and cards, the page this window shows, and
 * the data the control service sends for it through `mimo_twr.subscribe` (PROTOCOL.md, "MIMO TWR
 * Display"): while a play is in flight, once when identification ends, once after the prediction,
 * once after each play, and at once on subscribe.
 */

import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { View } from '$lib/protocol/types';
import { MIMO_TWR_TOPICS, type MimoTwrData, type MimoTwrSubscribeResult } from '$lib/protocol/mimoTwr';
import { pulseHooks } from '../pulse/pulseScreen';
import { PulseScreenState } from '../pulse/pulseScreenState.svelte';
import type { ScreenHooks, ScreenOptions } from '../screen/screen.svelte';
import { MTWR_SCREEN, mtwrSubscription } from './mtwrLayout';

export const MTWR_TEST_TYPE = 'mimo_twr';

const base = pulseHooks(MTWR_SCREEN, { method: 'mimo_twr.subscribe', topic: MIMO_TWR_TOPICS.data });

export const MTWR_HOOKS: ScreenHooks = {
	...base,
	feed: { method: 'mimo_twr.subscribe', topic: MIMO_TWR_TOPICS.data, params: (plots, rate) => mtwrSubscription(plots, rate) }
};

/**
 * The run whose data a plot may draw: the run the service reports now. A frame of another run is
 * not drawn, so New Run does not leave the last run's plots on screen until the next run sends
 * its first frame (the loopback bench, 2026-12-13: the Convergence plot showed the finished run's
 * errors through the next run's identification). `undefined` until the run state has been read.
 */
export type CurrentRun = () => string | null | undefined;

export class MtwrViewsState extends PulseScreenState<MimoTwrData, MimoTwrSubscribeResult> {
	private readonly currentRun: CurrentRun;

	constructor(control: ServiceClient, opts: ScreenOptions, currentRun: CurrentRun = () => undefined) {
		super(control, MTWR_HOOKS, opts, null);
		this.currentRun = currentRun;
	}

	override views(id: string): View[] {
		const run = this.currentRun();
		if (run !== undefined && this.data && this.data.run_id !== run) return [];
		return super.views(id);
	}
}
