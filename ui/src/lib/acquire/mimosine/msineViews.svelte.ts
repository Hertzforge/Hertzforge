/**
 * One window's MIMO Sine run screen: its pages of plots and cards, the page this window shows, and
 * the data the control service sends for it through `mimo_sine.subscribe` (PROTOCOL.md, "MIMO Sine
 * Display"). The service sends a window's data frame at its rate while the run is live, and once
 * at once on subscribe.
 */

import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { View } from '$lib/protocol/types';
import type { CurrentRun } from '../mimotwr/mtwrViews.svelte';
import { MIMO_SINE_TOPICS, type MimoSineData, type MimoSineSubscribeResult } from '$lib/protocol/mimoSine';
import { NUMBERS, type ChannelNames } from '../controlNames';
import { pulseHooks } from '../pulse/pulseScreen';
import { PulseScreenState } from '../pulse/pulseScreenState.svelte';
import type { ScreenHooks, ScreenOptions } from '../screen/screen.svelte';
import type { MimoSineQuantity } from '$lib/protocol/mimoSine';
import { MSINE_SCREEN } from './msineLayout';

export const MSINE_TEST_TYPE = 'mimo_sine';

export const MSINE_HOOKS: ScreenHooks = pulseHooks(MSINE_SCREEN, { method: 'mimo_sine.subscribe', topic: MIMO_SINE_TOPICS.data });

export class MsineViewsState extends PulseScreenState<MimoSineData, MimoSineSubscribeResult> {
	private readonly currentRun: CurrentRun;

	constructor(control: ServiceClient, opts: ScreenOptions, currentRun: CurrentRun = () => undefined, names: () => ChannelNames = () => NUMBERS) {
		super(control, MSINE_HOOKS, opts, (_, views) => names().views(views));
		this.currentRun = currentRun;
	}

	/** A frame of another run is not drawn, so New Run does not leave the last run's plots (HMI pass, 2026-12-14). */
	override views(id: string): View[] {
		const run = this.currentRun();
		if (run !== undefined && this.data && this.data.run_id !== run) return [];
		return super.views(id);
	}
}

/** Which pages the review has brought forward, by run. */
export interface ReviewPages {
	review: string | null;
	proceeded: string | null;
}

/**
 * The quantity whose page to bring forward as a run goes through its review, once each per run:
 * the identification when it holds for review, then the controls once the operator proceeds and
 * the run drives again; null otherwise.
 */
export function reviewPage(s: { state: string; run_id: string | null } | null, seen: ReviewPages): MimoSineQuantity | null {
	if (!s?.run_id) return null;
	if (s.state === 'review' && seen.review !== s.run_id) {
		seen.review = s.run_id;
		return 'identification';
	}
	if (s.state === 'running' && seen.review === s.run_id && seen.proceeded !== s.run_id) {
		seen.proceeded = s.run_id;
		return 'control';
	}
	return null;
}
