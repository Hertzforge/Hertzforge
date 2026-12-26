<script lang="ts">
	/**
	 * A cell's words, with each list in them drawn as a list: a short one along the line, a long one
	 * under how many it holds, a list of records as rows. Nothing is cut: an item goes to the next
	 * line whole, and a digest breaks where the cell ends.
	 */
	import { cellParts, differing } from './cellText';

	let { text }: { text: string } = $props();

	const SHORT = 8;
	const parts = $derived(cellParts(text));
	const changed = $derived(differing(parts));
</script>

{#snippet items(all: string[])}{#each all as item, i (i)}<span class="item">{item}{i < all.length - 1 ? ',' : ''}</span>{' '}{/each}{/snippet}

{#each parts as part, k (k)}
	{#if part.kind === 'words'}{part.text}
	{:else if part.kind === 'digest'}<span class="digest">{part.text}</span>
	{:else if part.kind === 'rows'}
		<table class="records">
			<thead><tr>{#each part.columns as column, i (i)}<th scope="col">{column}</th>{/each}</tr></thead>
			<tbody>{#each part.rows as row, r (r)}<tr>{#each row as cell, i (i)}<td>{cell}</td>{/each}</tr>{/each}</tbody>
		</table>
	{:else if part.items.length <= SHORT}{@render items(part.items)}
	{:else}
		<details><summary>{part.items.length} items</summary>{@render items(part.items)}</details>
	{/if}
{/each}
{#if changed?.items.length}<p class="changed">Differs in {changed.items.length} of {changed.of}: {#each changed.items.slice(0, SHORT) as [was, now], i (i)}{i ? '; ' : ''}{was}, now {now}{/each}{changed.items.length > SHORT ? `; and ${changed.items.length - SHORT} more` : ''}</p>{/if}

<style>
	.item {
		white-space: nowrap;
	}
	.digest {
		display: inline-block;
		width: 17ch;
		font-family: var(--font-mono);
		word-break: break-all;
		vertical-align: top;
	}
	details {
		display: inline-block;
		vertical-align: top;
	}
	details[open] {
		display: block;
	}
	summary {
		color: var(--text-2);
		cursor: pointer;
	}
	.changed {
		margin: 2px 0 0;
	}
	.records {
		width: auto;
		border-collapse: collapse;
	}
	.records th,
	.records td {
		position: static;
		padding: 1px 14px 1px 0;
		background: none;
		border: 0;
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
	.records th {
		color: var(--text-2);
		font-weight: var(--weight-medium);
	}
</style>
