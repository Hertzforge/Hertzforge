<script lang="ts">
	/** The person's own name, kept with what they sign or release. It fills from the last one given on this computer. */
	import type { SeriesStore } from './seriesStore.svelte';

	interface Props {
		series: SeriesStore;
		id: string;
		optional?: boolean;
	}
	let { series, id, optional = false }: Props = $props();
</script>

<div class="who">
	<label for="{id}-operator">Your name{optional ? ', if you want it kept' : ''}</label>
	<input id="{id}-operator" class="field" value={series.operator} oninput={(e) => series.setOperator(e.currentTarget.value)} maxlength="200" autocomplete="name" data-testid="{id}-operator" />
</div>

<style>
	.who {
		margin: var(--sp-3) 0;
	}

	label {
		display: block;
		margin-bottom: 4px;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	input {
		width: min(100%, 320px);
	}
</style>
