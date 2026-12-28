<script lang="ts">
	/**
	 * A restored channel table: the one the control service kept across its restart, or one taken
	 * from the project or a file. It is said in words, with where it came from and when, and with
	 * a marker that is a shape and a label, never a color alone. No run arms on it until the
	 * operator reviews every row (channel, role, unit, sensitivity, range, polarity, abort limits)
	 * and applies it. Shown in the channel table and beside every test's Arm.
	 */
	import { tick, untrack } from 'svelte';
	import type { AcquireState } from './store.svelte';
	import { counted } from '$lib/viz/format';
	import { reviewRows, restoredWords, type ApplyRow } from './tableHome';

	interface Props {
		acq: AcquireState;
		/** Beside Arm: one line and the Review and Apply button. */
		compact?: boolean;
	}
	let { acq, compact = false }: Props = $props();

	const restored = $derived(acq.restored);
	const review = $derived(reviewRows(acq.server?.channels ?? [], acq.lastApplied));
	/** What a run would arm with that it did not before, said ahead of the rest. */
	const said = $derived(!review.same.length ? '' : review.changed.length ? `${counted(review.changed.length, 'channel')} new or changed since the table last applied here:` : 'Every channel is as in the table last applied here.');
	const applyWhy = $derived(
		!acq.connected ? 'The control service is not connected.' : !acq.isController ? 'Take control to apply the table.' : acq.locked ? 'The table is locked while a run is live.' : null
	);
	const reviewing = $derived(acq.reviewing);
	let box = $state<HTMLElement | null>(null);
	$effect(() => {
		if (!box) return;
		const shown = untrack(() => acq);
		untrack(() => shown.reviewShown++);
		return () => void shown.reviewShown--;
	});
	let asks = untrack(() => acq.reviewAsks);
	$effect(() => {
		if (acq.reviewAsks === asks) return;
		asks = acq.reviewAsks;
		void tick().then(() => box?.scrollIntoView({ block: 'nearest' }));
	});
	// the next table is reviewed from its start
	$effect(() => {
		if (!restored) acq.reviewing = false;
	});

	async function apply() {
		if (await acq.applyRestored()) acq.reviewing = false;
	}
</script>

{#snippet blocks(rows: (ApplyRow & { mark?: string })[], id: string)}
	<ul class="review-list" data-testid={id} aria-label="Channels a run would arm with">
		{#each rows as r (r.channel)}
			<li data-testid="restored-row" class:off={!r.enabled}>
				<span class="ch num">{r.channel}</span>
				<span class="what"><strong>{r.description || `Channel ${r.channel}`}</strong>{r.enabled ? '' : ' (off)'}{r.mark ? `, ${r.mark.toLowerCase()}` : ''}<br /><span class="aq-small">{r.role}, {r.unit}, {r.sensitivity}, {r.range}, {r.polarity}{r.abort && r.abort !== 'none' ? `, aborts: ${r.abort}` : ''}</span></span>
			</li>
		{/each}
	</ul>
{/snippet}

{#snippet table(rows: (ApplyRow & { mark?: string })[], id: string)}
	{#if rows.length}
		<table class="aq-table" data-testid={id}>
			<thead>
				<tr><th>Channel</th><th>On</th><th>Description</th><th>Role</th><th>Unit</th><th>Sensitivity</th><th>Range</th><th>Polarity</th><th>Abort Limits</th></tr>
			</thead>
			<tbody>
				{#each rows as r (r.channel)}
					<tr data-testid="restored-row">
						<td class="num">{r.channel}{r.mark ? `, ${r.mark.toLowerCase()}` : ''}</td>
						<td>{r.enabled ? 'On' : 'Off'}</td>
						<td>{r.description}</td>
						<td>{r.role}</td>
						<td>{r.unit}</td>
						<td class="num">{r.sensitivity}</td>
						<td class="num">{r.range}</td>
						<td>{r.polarity}</td>
						<td>{r.abort}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	{/if}
{/snippet}

{#if restored}
	<div bind:this={box} class="aq-notice warn restored" class:compact role="status" data-testid={compact ? 'arm-table-restored' : 'table-restored'} data-source={restored.source}>
		<div class="grow">
			<p class="line">
				<span class="mark" aria-hidden="true">
					<svg viewBox="0 0 12 12" width="12" height="12"><path d="M6 1l5 9.5H1z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /><path d="M6 4.6v2.8M6 8.9v.1" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" /></svg>
				</span>
				<strong data-testid="restored-label">Channel Table Not Applied</strong>
				<span data-testid="restored-words">{restoredWords(restored, acq.tableIsSeeds)}</span>
			</p>
			{#if reviewing && compact}
				<!-- Beside Arm the panel is narrow: one block a row, every field in words, not a nine-column table
				     squeezed to unreadable (bench, 2026-12-12). -->
				{#if said}<p class="aq-small" data-testid="restored-count">{said}</p>{/if}
				{@render blocks(review.changed, 'restored-review')}
				{#if review.same.length}
					<details data-testid="restored-same">
						<summary>{counted(review.same.length, 'channel')} as last applied</summary>
						{@render blocks(review.same, 'restored-review-same')}
					</details>
				{/if}
				{#if applyWhy}<p class="aq-small" data-testid="restored-apply-why">{applyWhy}</p>{/if}
			{:else if reviewing}
				<p class="aq-small">Revision {acq.server?.revision}: every row a run would arm with. {said}</p>
				<div class="aq-scroll review">
					{@render table(review.changed, 'restored-review')}
					{#if review.same.length}
						<details data-testid="restored-same">
							<summary>{counted(review.same.length, 'channel')} as last applied</summary>
							{@render table(review.same, 'restored-review-same')}
						</details>
					{/if}
				</div>
				{#if applyWhy}<p class="aq-small" data-testid="restored-apply-why">{applyWhy}</p>{/if}
			{/if}
		</div>
		<div class="aq-actions">
			{#if reviewing}
				<button class="btn primary sm" data-testid="restored-apply" disabled={!!applyWhy || acq.busy !== null} title={applyWhy ?? 'Apply this table: runs may then arm on it.'} onclick={apply}>Apply This Table</button>
				<button class="btn ghost sm" data-testid="restored-cancel" onclick={() => (acq.reviewing = false)}>Cancel</button>
			{:else}
				<button class="btn sm" data-testid="restored-review-open" onclick={() => (acq.reviewing = true)}>Review and Apply</button>
			{/if}
		</div>
	</div>
{/if}
{#if !compact && acq.keptProblem}
	<div class="aq-notice warn" role="status" data-testid="table-kept-problem">
		<p class="line"><strong>Kept Table:</strong> {acq.keptProblem}</p>
	</div>
{/if}

<style>
	.review-list {
		list-style: none;
		margin: var(--sp-2) 0 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.review-list li {
		display: flex;
		gap: var(--sp-2);
		align-items: baseline;
	}
	.review-list li.off {
		color: var(--text-3);
	}
	.review-list .ch {
		min-width: 1.5em;
		text-align: right;
		color: var(--text-2);
	}
	.restored {
		align-items: flex-start;
	}
	.line {
		margin: 0;
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		align-items: baseline;
	}
	.mark {
		display: inline-flex;
		align-self: center;
	}
	.review {
		margin-top: 8px;
	}
	.compact {
		margin: 4px 0 0;
		/* beside Arm the panel is narrow: the words take its width, the buttons go under them */
		flex-direction: column;
		align-items: stretch;
	}
</style>
