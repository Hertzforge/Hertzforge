<script lang="ts">
	/** The checks made of a model, the oldest first: each verdict by its word and its shape, what the check found, and what was done. */
	import ModelMark from '$lib/acquire/model/ModelMark.svelte';
	import { VERDICT_WORDS } from '$lib/acquire/model/model';
	import type { ArticleModelTimeline } from '$lib/protocol/articleModel';
	import { testWords } from './modelWords';

	interface Props {
		timeline: ArticleModelTimeline | null;
		error: string | null;
	}
	let { timeline, error }: Props = $props();
</script>

{#if error}
	<p class="say" role="alert" data-testid="model-ledger-refused">The check ledger cannot be shown. {error}</p>
{:else if timeline && !timeline.checks.length}
	<p class="say" data-testid="model-ledger-none">This copy of the model has not been checked since it was made.</p>
{:else if timeline}
	<ol data-testid="model-ledger">
		{#each timeline.checks as c (c.seq)}
			<li data-testid="model-check" data-verdict={c.verdict}>
				<p class="top"><ModelMark mark={VERDICT_WORDS[c.verdict]?.mark ?? 'unknown'} word={c.verdict_words} /><span class="when mono">{c.when}</span></p>
				<p class="what">{c.kind_words}, {testWords(c.run.test)}{c.source === 'SIM' ? ', on the simulator' : ''}. {c.setup_words}{c.unit_serial ? ` (${c.unit_serial})` : ''}.{#if c.seq === timeline.own}{' '}<b>The model's verdict.</b>{/if}</p>
				<ul>{#each c.found as line, i (i)}<li>{line}</li>{/each}</ul>
				<p class="did">{c.action_words}{c.person ? `: ${c.person}` : ''}.{#if c.note} {c.note}{/if}</p>
				{#if c.child_model}<p class="did">It stored a new model, <span class="mono" title={c.child_model}>{c.child_model.slice(0, 19)}…</span></p>{/if}
			</li>
		{/each}
	</ol>
{/if}
{#if timeline && !error}
	{#each timeline.copies as c (c.folder)}
		<p class="say" data-testid="model-copy-checked">Another copy of this model was checked, and its checks are kept with it: {c.checks} {c.checks === 1 ? 'check' : 'checks'}, the last {c.when}, {c.setup_words}, {c.verdict_words}. It is in <span class="mono">{c.folder}</span></p>
	{/each}
{/if}

<style>
	.say {
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	ol {
		display: flex;
		flex-direction: column;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	ol > li {
		position: relative;
		padding: 0 0 var(--sp-3) var(--sp-4);
		border-left: 2px solid var(--line-2);
	}

	ol > li:last-child {
		padding-bottom: 0;
	}

	.top {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
		justify-content: space-between;
		font-size: var(--text-md);
	}

	.when {
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.what,
	.did,
	ul {
		margin-top: 3px;
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.what b {
		color: var(--text-1);
	}

	ul {
		padding-left: var(--sp-4);
		color: var(--text-1);
	}

	p,
	ul {
		overflow-wrap: anywhere;
	}
</style>
