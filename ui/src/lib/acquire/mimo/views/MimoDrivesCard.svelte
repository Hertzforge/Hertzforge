<script lang="ts">
	/** Each drive's rms against its ceiling, and how much of the law's drive the caps let through. */
	import type { MimoStatus } from '$lib/protocol/mimo';
	import { formatFixed } from '$lib/viz/format';
	import StatusMark from '$lib/viz/StatusMark.svelte';

	interface Props {
		status: MimoStatus | null;
	}
	let { status }: Props = $props();

	const ceilings = $derived(status?.prediction?.ceiling_vrms ?? []);
</script>

{#if status?.drive_rms_v.length}
	<table class="chans" data-testid="mimo-drives">
		<thead><tr><th>Drive</th><th class="r">Level (V rms)</th><th class="r">Ceiling (V rms)</th><th class="r">Cap</th></tr></thead>
		<tbody>
			{#each status.shape?.drive_labels ?? [] as d, k (k)}
				{@const r = status.drive_rms_v[k]}
				{@const c = ceilings[k]}
				{@const cap = status.caps[k]}
				<tr class:over={r !== undefined && c !== undefined && r > c}>
					<td>{d}</td>
					<td class="r num">{r === undefined ? '-' : formatFixed(r, 3)}</td>
					<td class="r num">{c === undefined ? '-' : formatFixed(c, 3)}</td>
					<td class="r num">
						{#if cap !== undefined && cap < 1}<StatusMark status="warn" word={false} />{/if}
						{cap === undefined ? '-' : formatFixed(cap, 3)}
					</td>
				</tr>
			{/each}
		</tbody>
	</table>
	<p class="aq-muted aq-small">Cap: how much of the power it asked for a drive was given, at the line held down most. 1.00 is all of it.</p>
{:else}
	<p class="aq-muted aq-small">Shown once the drives play.</p>
{/if}

<style>
	.chans {
		width: 100%;
		border-collapse: collapse;
		font-size: var(--text-xs);
	}

	.chans th {
		padding: 3px 4px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		color: var(--text-3);
		text-align: left;
		border-bottom: 1px solid var(--line-2);
	}

	.chans td {
		padding: 3px 4px;
		border-bottom: 1px solid var(--line-1);
	}

	.chans .r {
		text-align: right;
	}

	tr.over td {
		font-weight: var(--weight-strong);
		background: var(--amber-weak);
	}
</style>
