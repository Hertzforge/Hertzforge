<script lang="ts">
	/** The end of a run: how it ended, the closing survey's verdict, the stored model with its hash and the way to its page, and the run's folder. */
	import RunOpenActions from '../RunOpenActions.svelte';
	import RunRecordLine from '../RunRecordLine.svelte';
	import type { RunOpen } from '../runOpen.svelte';
	import { db } from '../words';
	import FinderMark from './FinderMark.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { closingHelp, closingMark, closingTaken, dateWords, endWords, stoppedWords } from './finderWords';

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
	/** The article: the stored model's own, or the run's when none was stored. */
	const article = $derived(m ?? s?.identity ?? null);
	const said = $derived(s?.end ? endWords(s.end) : null);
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

{#snippet who()}
	{#if article}
		<div><dt>Design</dt><dd>{[article.design.name, article.design.part_number && `part ${article.design.part_number}`, article.design.revision && `revision ${article.design.revision}`].filter(Boolean).join(', ') || 'Not stated'}</dd></div>
		<div><dt>Unit</dt><dd>{article.unit?.serial ? `Serial ${article.unit.serial}` : 'Not stated'}</dd></div>
	{/if}
{/snippet}

{#if s?.end && said}
	<section class="aq-panel end" aria-labelledby="mf-end-t" data-testid="mf-end" data-outcome={s.end.outcome} data-reason={s.end.reason ?? ''}>
		<h2 id="mf-end-t">{said.title}</h2>
		<p>{s.end.message}</p>
		<p data-testid="mf-end-next"><strong>What to do next.</strong> {said.next}</p>
		<p class="aq-small aq-muted">Ended {dateWords(s.end.at_unix)}{s.end.by ? ` by ${s.end.by}` : ''}. {stoppedWords(s.end.stopped_at) ?? ''}</p>
		{#if s.closing}
			<div class="closing" data-testid="mf-closing" data-verdict={s.closing.verdict}>
				<FinderMark mark={closingMark(s.closing.verdict)} word={s.closing.label} />
				<p>{s.closing.message}</p>
				{#if closingHelp(s.closing)}<p data-testid="mf-closing-help">{closingHelp(s.closing)}</p>{/if}
				<p class="aq-small aq-muted" data-testid="mf-closing-taken" data-surveys={s.closing.surveys}>{closingTaken(s.closing)}</p>
			</div>
		{/if}
		{#if m}
			<div class="model" data-testid="mf-model">
				<h3>Stored Model</h3>
				<dl>
					{@render who()}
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
			<dl data-testid="mf-end-article">{@render who()}</dl>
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
