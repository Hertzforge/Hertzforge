<script lang="ts">
	/**
	 * What a person reads before signing: each test with what it drives, what it exposes the article
	 * to and what passes it, then the policy, the gates and what stops the series. Every sentence is
	 * the control service's, made from the values it enforces. An author's own text stands apart.
	 */
	import type { SeriesNote, SeriesSheet, SeriesTerm } from '$lib/protocol/series';
	import SeriesPolicy from './SeriesPolicy.svelte';
	import SeriesTerms from './SeriesTerms.svelte';
	import type { Snippet } from 'svelte';

	interface Props {
		sheet: SeriesSheet;
		terms: SeriesTerm[];
		/** What stands under a test's own rows, given its name. */
		under?: Snippet<[string]>;
	}
	let { sheet, terms, under }: Props = $props();
</script>

{#snippet lines(words: string[])}{#each words as w, i (i)}<div>{w}</div>{/each}{/snippet}
{#snippet notes(of: SeriesNote[])}
	{#if of.length}
		<div class="notes" data-testid="sheet-notes">
			<p><strong>{sheet.notes_are}</strong></p>
			<dl>{#each of as n, i (i)}<dt>{n.name}</dt><dd>{n.text}</dd>{/each}</dl>
		</div>
	{/if}
{/snippet}

<table class="aq-table facts" data-testid="sheet-article">
	<tbody>
		<tr><td>Article</td><td>{@render lines(sheet.article)}</td></tr>
		<tr><td>Article Model</td><td>{@render lines(sheet.model)}</td></tr>
	</tbody>
</table>

<h3>Channel Table, With What Ends a Run</h3>
<ul data-testid="sheet-table">{#each sheet.table as w, i (i)}<li>{w}</li>{/each}</ul>
<p class="aq-small">It is signed too. When any of it is changed, both signatures are needed again.</p>

<h3>Tests, in Order</h3>
{#each sheet.tests as t, i (t.test)}
	<article data-testid="sheet-test-{i}">
		<h4>{i + 1}. {t.test}</h4>
		<table class="aq-table facts">
			<tbody>{#each t.rows as r (r.name)}<tr data-row={r.name}><td>{r.name}</td><td>{@render lines(r.words)}</td></tr>{/each}</tbody>
		</table>
		{@render notes(t.notes)}
		{@render under?.(t.test)}
	</article>
{/each}

<h3>What Tailoring May Change</h3>
<SeriesPolicy policy={sheet.policy} />

<h3>Terms</h3>
{#if sheet.unsaid.length}<ul class="unsaid" data-testid="sheet-unsaid">{#each sheet.unsaid as u, i (i)}<li>{u}</li>{/each}</ul>{/if}
<SeriesTerms {terms} />

<h3>How a Check Is Judged</h3>
<ul data-testid="sheet-gates">{#each sheet.gates as g, i (i)}<li>{g}</li>{/each}</ul>
<h3>Always Stops the Series</h3>
<ul class="stops" data-testid="sheet-stops">{#each sheet.stops as g, i (i)}<li>{g}</li>{/each}</ul>
<h3>Known Only Once Measured</h3>
<ul data-testid="sheet-later">{#each sheet.later as g, i (i)}<li>{g}</li>{/each}</ul>
<h3>What an Agent May Do</h3>
<ul data-testid="sheet-agent">{#each sheet.agent as g, i (i)}<li>{g}</li>{/each}</ul>
{@render notes(sheet.notes)}

<style>
	h3 {
		margin: var(--sp-4) 0 var(--sp-2);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	h4 {
		margin: 0 0 4px;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	article {
		padding: var(--sp-3) 0;
		border-top: 1px solid var(--line-1);
	}

	td {
		vertical-align: top;
		padding-block: 5px;
		overflow-wrap: anywhere;
	}

	td:first-child {
		width: 170px;
		color: var(--text-2);
	}

	ul {
		margin: 0;
		padding-left: var(--sp-4);
		font-size: var(--text-xs);
		color: var(--text-1);
	}

	.stops {
		columns: 2;
		column-gap: var(--sp-5);
	}

	.unsaid {
		margin-bottom: var(--sp-3);
		font-weight: var(--weight-medium);
	}

	.notes {
		margin-top: var(--sp-2);
		padding: var(--sp-2) var(--sp-3);
		font-size: var(--text-xs);
		color: var(--text-2);
		border: 1px dashed var(--line-2);
		border-radius: var(--radius-md);
	}

	.notes p {
		margin: 0 0 4px;
	}

	.notes dl {
		display: grid;
		grid-template-columns: 170px minmax(0, 1fr);
		gap: 2px var(--sp-2);
		margin: 0;
	}

	.notes dd {
		margin: 0;
		overflow-wrap: anywhere;
	}

	@container workspace (max-width: 1016px) {
		.stops {
			columns: 1;
		}
	}
</style>
