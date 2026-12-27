<script lang="ts">
	/**
	 * The prediction in two tables: each control's share of its reference on lines the model does
	 * not trust, the part unreachable on the lines it trusts (judged against its gate) and the two
	 * together, with the
	 * velocity and displacement its reference asks for against the limits entered, and the hold's
	 * answer for it once given (judged on the reachable reference, or its gate widened); each drive's
	 * predicted peak and rms against its ceiling. Every row over its bound says so in words and with
	 * a mark, never by color alone.
	 */
	import type { MimoTwrPrediction } from '$lib/protocol/mimoTwr';
	import { formatNumber } from '$lib/viz/format';
	import { gateWords, motionCell, predictionCells } from './mtwrWords';

	interface Props {
		prediction: MimoTwrPrediction;
		velocity: number | null;
		displacement: number | null;
		/** The identification's worst condition number, when known. */
		condition: number | null;
		compact?: boolean;
	}
	let { prediction, velocity, displacement, condition, compact = false }: Props = $props();

	const f = (v: number | null, d = 3) => (v === null ? '-' : formatNumber(v, d));
	const over = (v: number | null, limit: number | null) => v !== null && limit !== null && v > limit;
	// The velocity and displacement columns only when a limit was entered or the service gave a figure.
	const motion = $derived(!compact && (velocity !== null || displacement !== null || prediction.controls.some((c) => c.peak_velocity !== null || c.displacement_pkpk !== null)));
</script>

{#snippet mark(bad: boolean, words: string)}
	<span class="mk" class:bad data-over={bad}>
		<svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true">
			{#if bad}
				<path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--bg-1)" stroke-width="1.6" stroke-linecap="round" />
			{:else}
				<path d="M2.5 7.3l2.8 2.8 6-6.3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
			{/if}
		</svg>
		{words}
	</span>
{/snippet}

<div class="pt" class:compact data-testid="mtwr-prediction-table">
	<table class="aq-table">
		<caption class="aq-small">Controls</caption>
		<thead><tr><th>Control</th><th class="num" title="Of the reference's rms, on lines the identification does not trust for this control">Untrusted</th><th class="num" title="Of the reference's rms, on the lines it trusts: judged against the gate">Unreachable</th><th class="num" title="Both together: what the reachable reference leaves out">Total</th><th class="num">Gate</th><th>Against the gate</th>{#if motion}<th class="num">Peak velocity</th><th class="num">Displacement, pk-pk</th>{/if}</tr></thead>
		<tbody>
			{#each prediction.controls as c (c.channel)}
				{@const cells = predictionCells(c)}
				<tr data-testid="mtwr-pred-control-{c.channel}">
					<td>{c.channel}</td>
					<td class="num" data-testid="mtwr-pred-untrusted-{c.channel}">{cells.untrusted}</td>
					<td class="num">{cells.unreachable}</td>
					<td class="num" data-testid="mtwr-pred-total-{c.channel}">{cells.total}</td>
					<td class="num">{f(c.gate_pct)} %</td>
					<td data-testid="mtwr-pred-answer-{c.channel}" title={c.note ?? undefined}>{@render mark(gateWords(c).over, gateWords(c).words)}</td>
					{#if motion}
						<td class="num">{motionCell(c.peak_velocity, velocity, 'in/s')}{#if over(c.peak_velocity, velocity)} {@render mark(true, 'Over')}{/if}</td>
						<td class="num">{motionCell(c.displacement_pkpk, displacement, 'in', 4)}{#if over(c.displacement_pkpk, displacement)} {@render mark(true, 'Over')}{/if}</td>
					{/if}
				</tr>
			{/each}
		</tbody>
	</table>
	<table class="aq-table">
		<caption class="aq-small">Drives</caption>
		<thead><tr><th>Drive</th><th class="num">Peak</th><th class="num">Rms</th><th class="num">Ceiling</th><th>Against the ceiling</th></tr></thead>
		<tbody>
			{#each prediction.drives as x (x.channel)}
				<tr data-testid="mtwr-pred-drive-{x.channel}">
					<td>{x.channel}</td>
					<td class="num">{f(x.peak_v)} V</td>
					<td class="num">{f(x.rms_v)} V</td>
					<td class="num">{f(x.ceiling_v)} V</td>
					<td>{@render mark(x.peak_v > x.ceiling_v, x.peak_v > x.ceiling_v ? 'Over: would be scaled' : `${formatNumber((100 * x.peak_v) / x.ceiling_v, 3)} % of it`)}</td>
				</tr>
			{/each}
		</tbody>
	</table>
	{#if condition !== null && !compact}<p class="aq-small aq-muted">The worst condition number in the band is {formatNumber(condition, 3)}; by frequency, on the Identification page.</p>{/if}
</div>

<style>
	.pt {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		min-width: 0;
		overflow-x: auto;
	}

	td.num {
		white-space: nowrap;
	}

	/* the heads take two lines, so that the last column is not cut off */
	th {
		white-space: normal;
		vertical-align: bottom;
	}

	caption {
		text-align: left;
		font-weight: var(--weight-strong);
		padding-bottom: 2px;
	}

	.mk {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		white-space: nowrap;
	}

	.mk.bad {
		color: var(--amber-1);
		font-weight: var(--weight-strong);
	}

	p {
		margin: 0;
	}
</style>
