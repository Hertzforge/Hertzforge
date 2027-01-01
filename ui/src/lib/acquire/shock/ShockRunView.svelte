<script lang="ts">
	/**
	 * The classical shock run as it happens, on the test screen's frame: the pages of plots, and the
	 * dock with the Run card (the shared verbs and the shock's own: Fire, the burst, the level moves),
	 * the level card with the law, the pulse table and the station. The Pulse and SRS plots lay the
	 * pulses picked in the pulse table over the latest one. From arm on the Run card names the run's
	 * folder, and a finished run's end line opens it in the Shock workspace. The window on another
	 * monitor shows the same, compact.
	 */
	import LawLine from '../pulse/LawLine.svelte';
	import IdentificationReview from '../screen/IdentificationReview.svelte';
	import PulseRunView from '../pulse/PulseRunView.svelte';
	import type { RunOpen } from '../runOpen.svelte';
	import type { PlotPanel } from '../screen/screen.svelte';
	import type { CardKind } from '../screen/types';
	import ShockLevelCard from './ShockLevelCard.svelte';
	import ShockPulseTable from './ShockPulseTable.svelte';
	import ShockRunVerbs from './ShockRunVerbs.svelte';
	import type { ShockStore } from './shockStore.svelte';
	import type { ShockViewsState } from './shockViews.svelte';

	interface Props {
		shock: ShockStore;
		views: ShockViewsState;
		onpopout?: (pageId: string) => boolean;
		onoverride?: () => void;
		abortKeys: string;
		compact?: boolean;
		/** A finished run's way to its data on the analysis side; absent in a window that only watches. */
		opener?: RunOpen | null;
	}
	let { shock, views, onpopout, onoverride, abortKeys, compact = false, opener = null }: Props = $props();

	const status = $derived(shock.now);
	const state = $derived(shock.run?.state ?? null);
	const streaming = $derived(state === 'running' || state === 'review' || state === 'stopping' || state === 'finished');
	const channels = $derived(shock.rows.filter((r) => r.enabled && r.role !== 'drive').map((r) => ({ index: r.index, name: r.description || r.role })));

	function empty(p: PlotPanel): string {
		if (!streaming) return 'Appears when a run starts.';
		switch (p.plot.quantity) {
			case 'pulse':
				return 'The pulse is drawn once one has fired.';
			case 'srs':
				return "The pulse's SRS is drawn once one has fired.";
			case 'velocity':
			case 'displacement':
				return 'Drawn once a pulse has fired.';
			case 'identification':
			case 'frf':
			case 'coherence':
				return 'Drawn as the identification plays, from what has been heard so far.';
			case 'time':
				return 'The samples are drawn as identification starts.';
			case 'spectrogram':
				return 'The spectrum is drawn as identification starts.';
			case 'spectrum':
				return 'The spectra are drawn once a pulse has fired.';
			case 'law':
				return "The law's values are shown after its first call.";
			default:
				return 'Appears with the first frame.';
		}
	}
</script>

{#snippet verbs()}<ShockRunVerbs {shock} />{/snippet}

{#snippet cards(kind: CardKind)}
	{#if kind === 'level'}
		<LawLine law={status?.law} testid="shock-run-law" />
		<ShockLevelCard {status} planned={shock.planned} {compact} />
	{:else if kind === 'pulses'}
		<ShockPulseTable pulses={shock.pulses} picked={shock.overlay} ontoggle={(i) => void shock.toggleOverlay(i)} />
	{:else if kind === 'review'}
		<IdentificationReview review={status?.review} />
	{/if}
{/snippet}

<PulseRunView
	host={shock}
	screen={views}
	prefix="shock"
	attrs={{ 'data-state': status?.state ?? '', 'data-phase': status?.phase ?? '', 'data-pulses': status?.pulses.fired ?? 0 }}
	{verbs}
	feasibility={status?.feasibility ?? null}
	lower="To lower it: stop this run and, in Setup, lower the peak under Pulse."
	review="The identified system and its coherence are drawn; nothing fires until you proceed."
	found={status?.review ?? null}
	{cards}
	{channels}
	{empty}
	live={streaming}
	{onpopout}
	{onoverride}
	{abortKeys}
	{compact}
	{opener}
/>
