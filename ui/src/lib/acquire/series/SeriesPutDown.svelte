<script lang="ts">
	/** A way out of a loaded series: put down with a name, it drives nothing and stays saved. */
	import type { SeriesStore } from './seriesStore.svelte';
	import OperatorField from './OperatorField.svelte';
	import { nameWanting } from './seriesWords';

	interface Props {
		series: SeriesStore;
	}
	let { series }: Props = $props();
	let reason = $state('');
	const why = $derived(series.whyNo('unload') ?? nameWanting(series.operator));
</script>

<details class="aq-panel" data-testid="series-put-down">
	<summary>Put the Series Down</summary>
	<p class="aq-small">For the wrong series, or one that is not to go on now. It drives nothing from then on. It is kept with the saved series, with your name and your reason in its record.</p>
	<OperatorField {series} id="unload" />
	<label class="aq-small" for="unload-reason">Reason, if you want one kept</label>
	<input id="unload-reason" class="field" bind:value={reason} autocomplete="off" data-testid="unload-reason" />
	<div class="aq-actions">
		<button class="btn" class:off={!!why} aria-disabled={!!why} aria-describedby="unload-why" data-testid="unload-act" onclick={() => !why && series.unload(reason)}>Put It Down</button>
		<span id="unload-why" class="aq-small" aria-live="polite" data-testid="unload-why">{why ?? `Put down as ${series.operator.trim()}.`}</span>
	</div>
</details>

<style>
	summary {
		cursor: pointer;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	input {
		width: min(100%, 520px);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
