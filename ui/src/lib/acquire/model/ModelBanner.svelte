<script lang="ts">
	/**
	 * Across the top of a run that identified by itself, when the stored model it was compared with
	 * reads Changed, or one gauge stands apart: the run went on or stopped by its own rules, and
	 * nothing else on the page would say the article is another than it was.
	 */
	import ModelMark from './ModelMark.svelte';
	import { bannerWords } from './model';
	import type { StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
		compact?: boolean;
	}
	let { model, compact = false }: Props = $props();

	const words = $derived(bannerWords(model.model, model.status?.state ?? null));
</script>

{#if words && model.page !== 'check'}
	<div class="banner" role="alert" data-testid="model-banner">
		<ModelMark mark="fail" word={words.head} />
		<span class="x">{words.text}</span>
		{#if !compact}<button class="btn sm" onclick={() => (model.page = 'check')} data-testid="model-banner-show">Show the Check</button>{/if}
	</div>
{/if}

<style>
	.banner {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2) var(--sp-3);
		margin: var(--sp-2) var(--sp-3) 0;
		padding: var(--sp-2) var(--sp-3);
		font-size: var(--text-sm);
		color: var(--text-1);
		background: var(--amber-weak);
		border: 2px solid var(--amber-2);
		border-radius: var(--radius-md);
	}

	.x {
		flex: 1;
		min-width: 20ch;
	}
</style>
