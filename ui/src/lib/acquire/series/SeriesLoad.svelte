<script lang="ts">
	/**
	 * The series there are: those prepared in the control service's data folder, those loaded before
	 * with where each stood, and a folder typed by hand for one that is not listed.
	 */
	import type { SeriesPrepared, SeriesSaved } from '$lib/protocol/series';
	import ModelMark from '../model/ModelMark.svelte';
	import type { SeriesStore } from './seriesStore.svelte';
	import { says, savedWords } from './seriesWords';

	interface Props {
		series: SeriesStore;
	}
	let { series }: Props = $props();

	const prepared = $derived(series.list?.prepared ?? []);
	const saved = $derived(series.list?.saved ?? []);
	/** The latest one, when nobody ended it or put it down. */
	const left = $derived(!series.loaded && saved[0] && !saved[0].put_down && ['running', 'stopped', 'waiting_for_signature'].includes(saved[0].state ?? '') ? saved[0] : null);
	const waits = $derived(series.whyNo('load'));
	const typed = $derived(waits ?? (!series.path.trim() ? "Give the series' folder." : null));
	const when = (unix: number | null) => (unix === null ? '' : new Date(unix * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }));
	const article = (s: SeriesPrepared | SeriesSaved) => (s.design ? `${s.design}${s.unit ? `, serial ${s.unit}` : ''}` : '');

	/** Open where there is no list to choose from, and then as the person leaves it. */
	let byFolder = $state(false);
	$effect(() => {
		if (series.list === null && series.connected) byFolder = true;
	});

	function enter(e: SubmitEvent) {
		e.preventDefault();
		if (!typed) void series.load();
	}
</script>

{#if left}
	<div class="aq-notice warn" role="status" data-testid="series-interrupted">
		<ModelMark mark="warn" word={left.state === 'running' ? 'Interrupted' : 'Left Waiting'} />
		<div class="grow">{left.name ?? left.folder} {left.state === 'running' ? 'was interrupted. Nothing goes on by itself.' : 'was left waiting for a person.'} Opened again, it waits where it stood, with its record.</div>
		<button class="btn sm primary" class:off={!!waits} aria-disabled={!!waits} title={waits ?? undefined} data-testid="series-interrupted-open" onclick={() => !waits && series.resume(left.folder)}>Open It</button>
	</div>
{/if}

<section class="aq-panel" aria-labelledby="sl-title" data-testid="series-load">
	<div class="aq-head"><h2 id="sl-title">{series.loaded ? 'Load Another Series' : 'Load a Series'}</h2></div>
	<p class="aq-small">These are prepared in the control service's data folder: built here with Build a Series, or written there by another program. Loading one signs nothing and plays nothing.</p>
	{#if waits}<p class="aq-small why" aria-live="polite" data-testid="series-load-why">{waits}</p>{/if}
	{#if prepared.length}
		<ul data-testid="series-prepared">
			{#each prepared as p (p.path)}
				<li>
					<div>
						<strong>{p.name ?? p.path}</strong>
						{#if p.problem}<p class="aq-small"><ModelMark mark="warn" word="Cannot Be Read" /> {says(p.problem)}</p>
						{:else}<p class="aq-small">{article(p)}. {p.tests.length === 1 ? '1 test' : `${p.tests.length} tests`}: {p.tests.join(', ')}</p>{/if}
						<p class="aq-small">Folder {p.path}{p.at_unix === null ? '' : `, ${when(p.at_unix)}`}</p>
					</div>
					{#if !p.problem}<button class="btn sm" class:primary={!series.loaded && !left} class:off={!!waits} aria-disabled={!!waits} aria-label="Load {p.name}" title={waits ?? undefined} data-testid="series-load-{p.path}" onclick={() => !waits && series.load(p.path)}>Load</button>{/if}
				</li>
			{/each}
		</ul>
	{:else if series.list}
		<p class="aq-muted" data-testid="series-prepared-none">No series is prepared yet.</p>
	{/if}
	<details bind:open={byFolder}>
		<summary>Load by folder</summary>
		<form class="aq-actions" onsubmit={enter}>
			<label for="sl-path">Folder, inside the service's data folder</label>
			<input id="sl-path" class="field" value={series.path} oninput={(e) => series.setPath(e.currentTarget.value)} autocomplete="off" spellcheck="false" data-testid="series-path" />
			<button type="submit" class="btn" class:off={!!typed} aria-disabled={!!typed} data-testid="series-load-act" title={typed ?? 'Read the series. Nothing is signed and nothing plays.'}>Load</button>
		</form>
	</details>
	{#if saved.length}
		<h3>Loaded Before</h3>
		<p class="aq-small">Opened again where it stood, with its record. It waits for a person before any step.</p>
		<ul data-testid="series-saved">
			{#each saved as s (s.folder)}
				<li>
					<div>
						<strong title={s.folder}>{s.name ?? s.folder}</strong>
						<p class="aq-small">{savedWords(s)}{s.design ? `. ${article(s)}` : ''}{s.at_unix === null ? '' : `. ${when(s.at_unix)}`}</p>
					</div>
					<button class="btn sm" class:off={!!waits} aria-disabled={!!waits} aria-label="Open {s.name ?? s.folder}" title={waits ?? undefined} data-testid="series-resume-{s.folder}" onclick={() => !waits && series.resume(s.folder)}>Open</button>
				</li>
			{/each}
		</ul>
	{/if}
</section>

<style>
	form label {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	input {
		flex: 1;
		max-width: 420px;
	}

	.why {
		margin-top: 4px;
		color: var(--text-1);
	}

	.grow {
		flex: 1;
	}

	h3 {
		margin: var(--sp-4) 0 2px;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	details {
		margin-top: var(--sp-3);
	}

	summary {
		cursor: pointer;
		font-size: var(--text-xs);
		color: var(--text-2);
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
		padding: 7px 0;
		border-top: 1px solid var(--line-1);
	}

	li div {
		min-width: 0;
		overflow-wrap: anywhere;
	}

	li strong {
		font-size: var(--text-sm);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
