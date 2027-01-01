<script lang="ts">
	/**
	 * The Sine run as it happens, on the test screen's frame: the pages of plots, and the dock with
	 * the Run card (the shared verbs and Sine's own: Hold and Resume, and on a sweep Reverse, Jog and
	 * Go To), the level card, the law's values and the station. The plots are the service's views as
	 * they come: against frequency on the sweep grid in a sweep or a step test, against time in a
	 * dwell. The window on another monitor shows the same, compact.
	 */
	import PulseRunView from '../pulse/PulseRunView.svelte';
	import type { PlotPanel } from '../screen/screen.svelte';
	import IdentificationReview from '../screen/IdentificationReview.svelte';
	import type { CardKind } from '../screen/types';
	import type { RunOpen } from '../runOpen.svelte';
	import SineLevelCard from './SineLevelCard.svelte';
	import SineLiveParams from './SineLiveParams.svelte';
	import SineVerbs from '../verbs/SineVerbs.svelte';
	import type { SineStore } from './sineStore.svelte';
	import type { SineViewsState } from './sineViews.svelte';

	interface Props {
		sine: SineStore;
		views: SineViewsState;
		onpopout?: (pageId: string) => boolean;
		onoverride?: () => void;
		abortKeys: string;
		compact?: boolean;
		/** A finished run's way to its data on the analysis side; absent in a window that only watches. */
		opener?: RunOpen | null;
	}
	let { sine, views, onpopout, onoverride, abortKeys, compact = false, opener = null }: Props = $props();

	const status = $derived(sine.now);
	const live = $derived(sine.frameOfRun);
	const state = $derived(sine.run?.state ?? null);
	const streaming = $derived(state === 'running' || state === 'review' || state === 'stopping' || state === 'finished');
	const limits = $derived(!!sine.runConfig?.limits.channels?.length);
	const channels = $derived(sine.rows.filter((r) => r.enabled && r.role !== 'drive').map((r) => ({ index: r.index, name: r.description || r.role })));

	function empty(p: PlotPanel): string {
		if (!streaming) return 'Appears when a run starts.';
		switch (p.plot.quantity) {
			case 'control':
				return 'The control amplitude is drawn once the tone engages.';
			case 'control_error':
				return 'The control error is drawn once the tone engages.';
			case 'drive':
				return 'The drive is drawn once the tone engages.';
			case 'response':
				if (p.plot.channels === 'limited' && !limits) return 'This run has no limit channels.';
				return 'Each input is drawn once the tone engages.';
			case 'phase':
				return 'The phases are drawn once the tone engages.';
			case 'thd':
				return 'The distortion is drawn once the tone engages.';
			case 'time':
				return 'The samples are drawn as identification starts.';
			case 'spectrogram':
				return 'The spectrum is drawn as identification starts.';
			case 'identification':
				return 'The identified gain is drawn as the identification burst plays.';
			case 'law':
				return "The law's values are shown after its first call.";
			default:
				return 'Appears with the first frame.';
		}
	}
</script>

{#snippet verbs()}<SineVerbs host={sine} />{/snippet}

{#snippet cards(kind: CardKind)}
	{#if kind === 'level'}
		<SineLevelCard {status} {live} config={sine.runConfig} {compact} identifyS={sine.check?.derived?.identification_s ?? null} />
	{:else if kind === 'law'}
		<SineLiveParams {sine} />
	{:else if kind === 'review'}
		<IdentificationReview review={status?.review} />
	{/if}
{/snippet}

<PulseRunView
	host={sine}
	screen={views}
	prefix="sine"
	attrs={{
		'data-state': status?.state ?? '',
		'data-phase': status?.phase ?? '',
		'data-hz': live?.frequency_hz ?? status?.frequency_hz ?? '',
		'data-t': live?.t_s ?? '',
		'data-frame-held': live ? String(live.held) : '',
		'data-held': status?.held ? 'true' : 'false',
		'data-direction': status?.direction ?? '',
		'data-level': live?.level_db ?? ''
	}}
	{verbs}
	feasibility={status?.feasibility ?? null}
	review="Nothing drives until you proceed."
	found={status?.review ?? null}
	{cards}
	{channels}
	{empty}
	live={streaming}
	{onpopout}
	{onoverride}
	{abortKeys}
	{compact}
	record={status?.record ?? null}
	{opener}
/>
