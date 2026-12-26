<script lang="ts">
	/**
	 * Named values with a status each. `list` stacks rows (side panels); `strip` lays them out as
	 * tiles under a chart, all of one size. Status shows as symbol and word as well as color; a value
	 * that is only information has none, so no mark stands on it unexplained.
	 */
	import type { ReadingView } from '$lib/protocol/types';
	import { formatNumber } from './format';
	import { shownRows } from './readingRows';
	import StatusMark from './StatusMark.svelte';

	interface Props {
		view: ReadingView;
		layout?: 'list' | 'strip';
		showTitle?: boolean;
		/** Every label whole, over as many lines as it takes. */
		uncut?: boolean;
	}

	let { view, layout = 'list', showTitle = true, uncut = false }: Props = $props();

	function valueText(v: number | string | null): string {
		return v === null ? '-' : typeof v === 'number' ? formatNumber(v, 4) : v;
	}
	/** A number, or one written out ("1,234", "12 of 40"): it takes the figures' typeface, and words do not. */
	const isNumber = (v: number | string | null) => typeof v !== 'string' || !/\p{L}{3,}/u.test(v);
</script>

<section class="reading {layout}" class:uncut data-testid="view-reading" aria-label={view.title}>
	{#if showTitle}<h3 class="title">{view.title}</h3>{/if}
	<dl>
		{#each shownRows(view.rows) as row, i (i)}
			<div class="row {row.status}" class:several={!!row.each || typeof row.value === 'string' && row.value.length > 60} class:long={!!row.each || typeof row.value === 'string' && row.value.length > 24} data-testid="reading-row-{row.label}">
				<dt title={row.label}>{row.label}{#if row.each && row.each.length > 1}, {row.each.length} of {row.of ?? 'them'}{/if}</dt>
				<dd>
					{#if row.each}
						<ul>{#each row.each as one, k (k)}<li>{one.value}{#if one.times > 1} <span class="times">({one.times} times)</span>{/if}</li>{/each}</ul>
					{:else}
					<span class="value" class:num={isNumber(row.value)}>{valueText(row.value)}</span>{#if row.unit}{' '}<span class="unit">{row.unit}</span>{/if}
					{/if}
				</dd>
				{#if row.status !== 'info'}<dd class="status"><StatusMark status={row.status} /></dd>{/if}
			</div>
		{/each}
	</dl>
</section>

<style>
	.reading {
		min-width: 0;
	}

	.title {
		margin-bottom: var(--sp-2);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	dl {
		margin: 0;
	}

	dd {
		margin: 0;
	}

	.value {
		color: var(--text-1);
	}

	ul {
		margin: 0;
		padding-left: 1.2em;
		font-size: var(--text-sm);
	}

	li + li {
		margin-top: 3px;
	}

	.times {
		color: var(--text-3);
	}

	/* a sentence, or several, take the width of the strip, to be read as lines and not as a column */
	.strip .row.several {
		grid-column: 1 / -1;
	}

	.unit {
		margin-left: 2px;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	/* List: label left, value right, status at the end */
	.list .row {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto 4.6em;
		align-items: baseline;
		gap: var(--sp-3);
		padding: 7px 0;
		border-bottom: 1px solid var(--line-1);
		font-size: var(--text-sm);
	}

	/* A sentence-length value takes the full width under its label. */
	.list .row.long {
		grid-template-columns: minmax(0, 1fr) 4.6em;
		row-gap: 2px;
	}

	.list .row.long dd:first-of-type {
		grid-column: 1 / -1;
		grid-row: 2;
		text-align: left;
		white-space: normal;
	}

	.list .row.long .status {
		grid-column: 2;
		grid-row: 1;
	}

	.list .row:last-child {
		border-bottom: 0;
	}

	.list dt {
		color: var(--text-2);
		min-width: 0;
		overflow-wrap: anywhere;
	}

	.list dd:first-of-type {
		text-align: right;
		white-space: nowrap;
	}

	.list .status {
		display: flex;
		justify-content: flex-start;
	}

	.list .row.fail {
		margin: 0 calc(-1 * var(--sp-2));
		padding-left: var(--sp-2);
		padding-right: var(--sp-2);
		background: var(--amber-weak);
		border-radius: var(--radius-sm);
	}

	/* Strip: tiles */
	.strip dl {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(min(190px, 100%), 1fr));
		gap: 6px;
	}

	.strip .row {
		display: grid;
		grid-template-rows: auto auto;
		grid-template-columns: minmax(0, 1fr) auto;
		align-content: start;
		gap: 2px var(--sp-2);
		padding: 7px 10px 8px;
		background: var(--bg-2);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}

	.strip dt {
		grid-column: 1;
		font-size: var(--text-2xs);
		color: var(--text-3);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.strip.uncut dl {
		grid-template-columns: repeat(auto-fill, minmax(min(220px, 100%), 1fr));
	}

	.strip.uncut dt {
		white-space: normal;
		overflow: visible;
		text-overflow: clip;
		overflow-wrap: anywhere;
	}

	.strip .status {
		grid-column: 2;
		grid-row: 1;
	}

	.strip dd:first-of-type {
		grid-column: 1 / -1;
		grid-row: 2;
		font-size: var(--text-md);
		line-height: 1.3;
		overflow-wrap: anywhere;
	}

	.strip .row.fail {
		border-color: var(--amber-2);
		background: var(--amber-weak);
	}

	.strip .row.warn {
		border-color: var(--amber-line);
	}
</style>
