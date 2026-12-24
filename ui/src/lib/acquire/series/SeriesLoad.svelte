<script lang="ts">
	/** With no series loaded: a prepared series by its folder, or one that was saved. */
	import type { SeriesStore } from './seriesStore.svelte';

	interface Props {
		series: SeriesStore;
	}
	let { series }: Props = $props();

	const saved = $derived(series.status?.saved ?? []);
	const why = $derived(series.whyNot ?? (!series.path.trim() ? "Give the series' folder." : null));
</script>

<section class="aq-panel" aria-labelledby="sl-title" data-testid="series-load">
	<div class="aq-head"><h2 id="sl-title">{series.loaded ? 'Load Another Series' : 'Load a Series'}</h2></div>
	<label class="lbl" for="sl-path">Folder of a prepared series, in the control service's data folder</label>
	<div class="aq-actions">
		<input id="sl-path" class="field" value={series.path} oninput={(e) => series.setPath(e.currentTarget.value)} autocomplete="off" spellcheck="false" data-testid="series-path" />
		<button class="btn" class:primary={!series.loaded} class:off={!!why} aria-disabled={!!why} data-testid="series-load-act" title={why ?? 'Read the series. Nothing is signed and nothing plays.'} onclick={() => !why && series.load()}>Load</button>
	</div>
	{#if why}<p class="aq-small why" aria-live="polite">{why}</p>{/if}
	{#if saved.length}
		<h3>Saved Series</h3>
		<p class="aq-small">Opened again where it stood, with its record. It waits for a person before any step.</p>
		<ul data-testid="series-saved">
			{#each saved as s (s)}<li><span class="mono">{s}</span><button class="btn sm" class:off={!!series.whyNot} aria-disabled={!!series.whyNot} title={series.whyNot ?? undefined} data-testid="series-resume-{s}" onclick={() => !series.whyNot && series.resume(s)}>Open</button></li>{/each}
		</ul>
	{/if}
</section>

<style>
	.lbl {
		display: block;
		margin-bottom: 4px;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	input {
		flex: 1;
		max-width: 520px;
	}

	.why {
		margin-top: 4px;
		color: var(--text-2);
	}

	h3 {
		margin: var(--sp-4) 0 2px;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	ul {
		margin: var(--sp-2) 0 0;
		padding: 0;
		list-style: none;
	}

	li {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--sp-3);
		padding: 5px 0;
		font-size: var(--text-xs);
		border-top: 1px solid var(--line-1);
	}

	li span {
		overflow-wrap: anywhere;
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
