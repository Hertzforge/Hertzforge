<script lang="ts">
	/** The issued reference and the tailored one, gauge by gauge, read from the control service when it is opened. */
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';
	import { formatNumber } from '$lib/viz/format';
	import type { SeriesCurves } from '$lib/protocol/series';
	import type { SeriesStore } from './seriesStore.svelte';
	import { curvesView, largestChange } from './seriesCurves';

	interface Props {
		series: SeriesStore;
		test: string;
		/** What it is read again for. */
		revision: string;
		open?: boolean;
		/** Curves at hand, in place of reading them. */
		given?: SeriesCurves | null;
	}
	let { series, test, revision, open: opened = true, given = null }: Props = $props();

	// svelte-ignore state_referenced_locally (each is where it starts)
	let open = $state(opened);
	// svelte-ignore state_referenced_locally
	let got = $state.raw<SeriesCurves | string | null>(given);
	let gauge = $state(0);
	$effect(() => {
		void revision;
		if (!open || given) return;
		let mine = true;
		void series.curves(test).then((c) => {
			if (mine) got = c;
		});
		return () => (mine = false);
	});

	const curves = $derived(got !== null && typeof got !== 'string' ? got : null);
	const at = $derived(curves && gauge < curves.gauges.length ? gauge : 0);
	/** The gauge's unit, from its row of the station's table. */
	const unit = $derived(curves ? series.unitOf(curves.gauges[at].gauge) : null);
	const change = $derived(curves ? largestChange(curves, at) : null);
</script>

<details bind:open data-testid="curves-{test}">
	<summary>Issued and Tailored</summary>
	<!-- the room the plot takes, kept from the start: what is below must not move under a person's hand -->
	<div class="room" data-testid="curves-room">
	{#if curves}
		{#if curves.gauges.length > 1}
			<label class="pick">Gauge
				<select class="field" bind:value={gauge} data-testid="curves-gauge-{test}">{#each curves.gauges as g, i (g.gauge)}<option value={i}>{g.gauge}</option>{/each}</select>
			</label>
		{/if}
		<ViewRenderer view={curvesView(curves, at, unit)} minHeight={200} />
		<p class="aq-small" data-testid="curves-words">
			At {curves.gauges[at].gauge}, dashed is the reference as issued{#if change}, and solid is the tailored one, as the control service read it from the setup. {change.db === 0 ? 'They are the same at every line.' : `The largest change is ${formatNumber(change.db, 3)} dB, at ${formatNumber(change.hz)} Hz.`}{:else}. The tailored one is not predicted yet.{/if}
		</p>
	{:else}
		<p class="aq-small">{got ?? 'Reading the curves.'}</p>
	{/if}
	</div>
</details>

<style>
	details {
		margin-top: var(--sp-2);
	}

	.room {
		min-height: 330px;
	}

	summary {
		cursor: pointer;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.pick {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		margin: var(--sp-2) 0;
		font-size: var(--text-xs);
	}

	.pick select {
		width: auto;
	}
</style>
