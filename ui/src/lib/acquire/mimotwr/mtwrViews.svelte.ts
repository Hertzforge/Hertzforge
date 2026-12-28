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
import type { FramePlot, ScreenHooks, ScreenOptions } from '../screen/screen.svelte';
import { atWaveform, waveformHome, type RecordGrid } from '../twr/waveformHome';
import { channelPlotId, MTWR_SCREEN, mtwrSubscription, type MtwrChannels } from './mtwrLayout';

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

/** The run's channels by kind, or null before they are known. */
export type RunChannels = () => MtwrChannels | null;

export class MtwrViewsState extends PulseScreenState<MimoTwrData, MimoTwrSubscribeResult> {
	private readonly currentRun: CurrentRun;
	private readonly grid: () => RecordGrid | null;

	constructor(control: ServiceClient, opts: ScreenOptions, currentRun: CurrentRun = () => undefined, channels: RunChannels = () => null, grid: () => RecordGrid | null = () => null) {
		super(control, { ...MTWR_HOOKS, feed: { method: 'mimo_twr.subscribe', topic: MIMO_TWR_TOPICS.data, params: (plots, rate) => mtwrSubscription(plots, rate, channels()) } }, opts, null);
		this.currentRun = currentRun;
		this.grid = grid;
	}

	/**
	 * A plot's data in the last frame of the current run: as sent, or, for a plot sent once per
	 * channel, each channel's views in the order sent, each titled with its channel.
	 */
	override frame(id: string): FramePlot | null {
		const run = this.currentRun();
		const data = this.data;
		if (!data || (run !== undefined && data.run_id !== run)) return null;
		const own = data.plots.find((p) => p.id === id);
		if (own) return own;
		const prefix = channelPlotId(id, '');
		const each = data.plots.filter((p) => p.id.startsWith(prefix));
		if (!each.length) return null;
		const views = each.flatMap((p) => {
			const ch = p.id.slice(prefix.length);
			return p.views.map((v) => ({ ...v, title: `${v.title}: Channel ${ch}` }) as View);
		});
		return { id, views };
	}

	override views(id: string): View[] {
		const home = waveformHome(this.grid());
		const views = this.frame(id)?.views ?? [];
		return home ? views.map((v) => atWaveform(v, home)) : views;
	}
}
