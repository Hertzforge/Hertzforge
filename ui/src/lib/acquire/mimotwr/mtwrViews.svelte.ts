/**
 * One window's MIMO TWR run screen: its pages of plots and cards, the page this window shows, and
 * the data the control service sends for it through `mimo_twr.subscribe` (PROTOCOL.md, "MIMO TWR
 * Display"): while a play is in flight, once when identification ends, once after the prediction,
 * once after each play, and at once on subscribe.
 */

import type { ServiceClient } from '$lib/protocol/client.svelte';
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

export class MtwrViewsState extends PulseScreenState<MimoTwrData, MimoTwrSubscribeResult> {
	constructor(control: ServiceClient, opts: ScreenOptions) {
		super(control, MTWR_HOOKS, opts, null);
	}
}
