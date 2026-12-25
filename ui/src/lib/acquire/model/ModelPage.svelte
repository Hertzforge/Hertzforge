<script lang="ts">
	/** The page over a run's plots: the check of its stored model, or storing its identification. */
	import ModelCheck from './ModelCheck.svelte';
	import ModelStore from './ModelStore.svelte';
	import type { StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
	}
	let { model }: Props = $props();
</script>

<div class="page" data-testid="model-page" data-page={model.page}>
	<div class="inner">
		{#if model.page === 'store'}<ModelStore {model} />{:else}<ModelCheck {model} />{/if}
		<div><button class="btn" onclick={() => (model.page = null)} data-testid="model-page-close">Show the Plots</button></div>
	</div>
</div>

<style>
	.page {
		flex: 1;
		min-width: 0;
		min-height: 0;
		padding: var(--sp-3);
		overflow-y: auto;
	}

	.inner {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		max-width: 940px;
	}
</style>
