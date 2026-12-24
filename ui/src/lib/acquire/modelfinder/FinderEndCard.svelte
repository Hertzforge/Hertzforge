<script lang="ts">
	/** The end of a run: how it ended, the closing survey's verdict, the stored model with its hash and the way to its page, and the run's folder. */
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import RunOpenActions from '../RunOpenActions.svelte';
	import RunRecordLine from '../RunRecordLine.svelte';
	import type { RunOpen } from '../runOpen.svelte';
	import { db } from '../words';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { closingMark, dateWords, FINDER_OUTCOME_WORDS } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
		/** Opens the run's folder in the analysis side. */
		opener: RunOpen;
		/** Opens the stored model on its page. */
		modelOpener: RunOpen;
	}
	let { finder, opener, modelOpener }: Props = $props();

	const s = $derived(finder.now?.state === 'finished' ? finder.now : null);
	const m = $derived(s?.model ?? null);
	const opening = $derived(m ? modelOpener.at(m.folder) : 'idle');
	let copied = $state<string | null>(null);
	async function copy(text: string) {
		try {
			await navigator.clipboard.writeText(text);
			copied = 'Copied.';
		} catch {
			copied = 'Could not copy. Select the hash and copy it.';
		}
	}
</script>

{#if s?.end}
	<section class="aq-panel end" aria-labelledby="mf-end-t" data-testid="mf-end" data-outcome={s.end.outcome}>
		<h2 id="mf-end-t">{FINDER_OUTCOME_WORDS[s.end.outcome] ?? s.end.outcome}</h2>
		<p>{s.end.message}</p>
		<p class="aq-small aq-muted">Ended {dateWords(s.end.at_unix)}.</p>
		{#if s.closing}
			<div class="closing" data-testid="mf-closing" data-verdict={s.closing.verdict}>
				<MimoModelMark mark={closingMark(s.closing.verdict)} word={s.closing.label} />
				<p>{s.closing.message}</p>
			</div>
		{/if}
		{#if m}
			<div class="model" data-testid="mf-model">
				<h3>Stored Model</h3>
				<dl>
					<div><dt>Design</dt><dd>{[m.design.name, m.design.part_number, m.design.revision && `revision ${m.design.revision}`].filter(Boolean).join(', ')}</dd></div>
					<div><dt>Unit</dt><dd>{m.unit?.serial ? `Serial ${m.unit.serial}` : 'Not stated'}</dd></div>
					<div><dt>Levels</dt><dd class="num">{m.levels}{m.highest_db === null ? '' : `, the highest ${db(m.highest_db)} against the highest test`}</dd></div>
					<div><dt>Band</dt><dd class="num">{m.band_hz[0]} to {m.band_hz[1]} Hz, every {Number(m.df_hz.toPrecision(4))} Hz</dd></div>
				</dl>
				<p class="hash mono" title={m.content_hash} data-testid="mf-model-hash">{m.content_hash}</p>
				<p class="path mono" data-testid="mf-model-folder">{m.folder}</p>
				<div class="row">
					<button class="btn primary" data-testid="mf-open-model" data-status={opening} aria-busy={opening === 'working'} disabled={opening === 'working'} onclick={() => void modelOpener.open(m.folder)}>{opening === 'working' ? 'Opening the Model' : opening === 'done' ? 'Show the Model' : 'Open the Model'}</button>
					<button class="btn sm" onclick={() => void copy(m.content_hash)} data-testid="mf-copy-hash">Copy Hash</button>
					<span class="aq-small" role="status">{copied ?? ''}</span>
				</div>
				{#if opening === 'refused' && modelOpener.refusal}<p role="alert" class="aq-small" data-testid="mf-open-refused">The model did not open. {modelOpener.refusal.message}</p>{/if}
			</div>
		{:else}
			<p data-testid="mf-no-model"><strong>No model was stored.</strong> {s.model_problem ?? ''}</p>
		{/if}
		{#if finder.record}
			<RunRecordLine record={finder.record} ended actions={false} />
			<RunOpenActions record={finder.record} {opener} />
		{/if}
	</section>
{/if}

<style>
	.end {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	h2 {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}

	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	p {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.closing,
	.model {
		display: flex;
		flex-direction: column;
		gap: var(--sp-1);
		padding: var(--sp-2) var(--sp-3);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	dl {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
		gap: var(--sp-1) var(--sp-3);
		margin: 0;
	}

	dt {
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	dd {
		margin: 0;
		font-size: var(--text-sm);
	}

	.hash,
	.path {
		font-size: var(--text-xs);
		overflow-wrap: anywhere;
		user-select: all;
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
	}
</style>
