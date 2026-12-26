<script lang="ts">
	/**
	 * The holds no person has answered, the oldest first: each with its reading, its date, its unit
	 * and why it held, then what they do. Beside Start for a run that identifies by itself, and
	 * wherever a model is shown.
	 */
	import type { ModelOpenHold } from '$lib/protocol/mimo';
	import ModelMark from './ModelMark.svelte';
	import { holdKey, openHoldWords, openHoldsEffect } from './model';

	interface Props {
		holds: ModelOpenHold[];
		/** What they do; the run from the model is held when absent. */
		effect?: string;
		testid?: string;
	}
	let { holds, effect, testid = 'model-open-hold' }: Props = $props();
</script>

{#if holds.length}
	<div class="aq-notice warn aq-small" role="status" data-testid={testid} data-count={holds.length}>
		<div class="in">
			<ModelMark mark="fail" word={holds.length === 1 ? 'Open Hold on This Setup' : `${holds.length} Open Holds on This Setup`} />
			<ul>
				{#each holds as h (holdKey(h))}<li data-seq={h.seq}>{openHoldWords(h)}</li>{/each}
			</ul>
			<p>{effect ?? openHoldsEffect(holds.length)}</p>
		</div>
	</div>
{/if}

<style>
	.in {
		display: flex;
		min-width: 0;
		flex-direction: column;
		gap: 4px;
	}

	ul,
	p {
		margin: 0;
	}

	ul {
		padding-left: 18px;
	}

	/* a folder's path is one long word, and beside Start the column is narrow */
	li {
		overflow-wrap: anywhere;
	}
</style>
