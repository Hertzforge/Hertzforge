/**
 * One window's MIMO Mixed Mode run screen: its pages of plots and cards, the page this window
 * shows, and the data the service sends for it through `mimo_mixed.subscribe`.
 */

import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { View } from '$lib/protocol/types';
import type { CurrentRun } from '../mimotwr/mtwrViews.svelte';
import { MIMO_MIXED_TOPICS, type MimoMixedData, type MimoMixedQuantity, type MimoMixedSubscribeResult } from '$lib/protocol/mimoMixed';
import { PulseScreenState } from '../pulse/pulseScreenState.svelte';
import type { ScreenHooks, ScreenOptions } from '../screen/screen.svelte';
import { mmixHooks } from './mmixLayout';

export const MMIX_TEST_TYPE = 'mimo_mixed';

export const MMIX_HOOKS: ScreenHooks = mmixHooks({ method: 'mimo_mixed.subscribe', topic: MIMO_MIXED_TOPICS.data });

export class MmixViewsState extends PulseScreenState<MimoMixedData, MimoMixedSubscribeResult> {
	private readonly currentRun: CurrentRun;

	constructor(control: ServiceClient, opts: ScreenOptions, currentRun: CurrentRun = () => undefined) {
		super(control, MMIX_HOOKS, opts);
		this.currentRun = currentRun;
	}

	/** A frame of another run is not drawn, so New Run does not leave the last run's plots (HMI pass, 2026-12-14). */
	override views(id: string): View[] {
		const run = this.currentRun();
		if (run !== undefined && this.data && this.data.run_id !== run) return [];
		return super.views(id);
	}
}

export interface ReviewPages {
	review: string | null;
	proceeded: string | null;
}

/**
 * The run's pages when the run holds for review (the Run card gives the identification and the
 * prediction there), then the controls once it drives again: once each per run.
 */
export function reviewPage(s: { state: string; run_id: string | null } | null, seen: ReviewPages): MimoMixedQuantity | null {
	if (!s?.run_id) return null;
	if (s.state === 'review' && seen.review !== s.run_id) {
		seen.review = s.run_id;
		return 'control';
	}
	if (s.state === 'running' && seen.review === s.run_id && seen.proceeded !== s.run_id) {
		seen.proceeded = s.run_id;
		return 'control';
	}
	return null;
}
