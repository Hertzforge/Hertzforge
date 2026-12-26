<script lang="ts">
	/** The person's own name, typed for each act and kept with it. It never fills itself in. */
	import type { SeriesStore } from './seriesStore.svelte';

	interface Props {
		series: SeriesStore;
		id: string;
		optional?: boolean;
	}
	let { series, id, optional = false }: Props = $props();
</script>

<div class="who">
	<label for="{id}-operator">Your full name{optional ? ', if you want it kept' : ', typed each time'}</label>
	<input id="{id}-operator" class="field" value={series.operator} oninput={(e) => series.setOperator(e.currentTarget.value)} maxlength="200" autocomplete="off" data-testid="{id}-operator" />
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
