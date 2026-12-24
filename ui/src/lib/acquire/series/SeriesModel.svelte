<script lang="ts">
	/** The article model the series works from: whose it is, the start of its hash, and its last check. */
	import type { MimoModelVerdict } from '$lib/protocol/mimo';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import { VERDICT_WORDS } from '../mimo/mimoModel';
	import type { SeriesStore } from './seriesStore.svelte';
	import { obj, shortHash, STEP_WORDS } from './seriesWords';

	interface Props {
		series: SeriesStore;
	}
	let { series }: Props = $props();

	const model = $derived(series.model);
	const last = $derived(series.entries.findLast((e) => e.saw?.outcome === 'checked') ?? null);
	const verdict = $derived(last ? VERDICT_WORDS[obj(last.saw?.entry).verdict as MimoModelVerdict] : null);
</script>

<section class="aq-panel" aria-labelledby="sm-title" data-testid="series-model">
	<div class="aq-head"><h2 id="sm-title">Article Model in Use</h2></div>
	{#if model}
		<dl>
			<dt>Article</dt><dd>{model.design || series.status?.given?.design}{model.unit ? `, serial ${model.unit}` : ''}</dd>
			<dt>Hash</dt><dd class="hash" data-testid="series-model-hash" data-hash={model.hash} title={model.hash}>{shortHash(model.hash)}</dd>
			<dt>Last check</dt>
			<dd data-testid="series-model-check">{#if verdict && last}<span class="pair"><MimoModelMark mark={verdict.mark} word={verdict.word} /> <span>{STEP_WORDS[last.kind as keyof typeof STEP_WORDS]?.toLowerCase()} {last.test}</span></span>{:else}None in this series yet{/if}</dd>
		</dl>
	{:else}
		<p class="aq-muted">None yet: the first step after the first signature takes it.</p>
	{/if}
</section>

<style>
	dl {
		display: grid;
		grid-template-columns: 88px minmax(0, 1fr);
		gap: 4px var(--sp-2);
		margin: 0;
		font-size: var(--text-sm);
	}

	dt {
		color: var(--text-3);
	}

	dd {
		margin: 0;
	}

	.pair {
		display: flex;
		align-items: baseline;
		gap: var(--sp-2);
	}

	.hash {
		font-family: var(--font-mono);
		font-size: var(--text-xs);
		overflow-wrap: anywhere;
	}
</style>
