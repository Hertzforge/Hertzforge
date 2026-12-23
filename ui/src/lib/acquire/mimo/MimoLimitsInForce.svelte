<script lang="ts">
	/**
	 * The limits a run holds, as the control service resolved them: each limit channel and each
	 * virtual limit with what it is on, its ceiling, its abort margin and where it came from. It
	 * reads the service's answer and not a draft, so a limit another client set is listed too.
	 */
	import type { MimoValidation } from '$lib/protocol/mimo';
	import Findings from '../Findings.svelte';
	import { limitLines, notHeldWords } from './limitWords';

	interface Props {
		validation: MimoValidation;
		title?: string;
		sub: string;
		/** A stacked list for a narrow place (the run's side column). */
		compact?: boolean;
		testid: string;
	}
	let { validation, title = 'Limits in Force', sub, compact = false, testid }: Props = $props();

	const lines = $derived(limitLines(validation));
	const notHeld = $derived(notHeldWords(validation));
</script>

<div class="limits" class:compact data-testid={testid} data-count={lines.length}>
	<h3>{title}</h3>
	<p class="aq-muted aq-small">{sub}</p>
	{#if !lines.length}
		<p class="aq-small">No limit channel and no virtual limit.</p>
	{:else if compact}
		<ul>
			{#each lines as l (l.key)}
				<li>
					<div class="top"><strong>{l.label}</strong><span class="kind">{l.kind}</span></div>
					<div class="num">{l.combines}</div>
					<div><span class="k">Ceiling</span> <span class="num">{l.ceiling}</span></div>
					<div><span class="k">Abort above it</span> <span class="num">{l.margin}</span></div>
					<div title={l.sha256 ? `SHA-256 ${l.sha256}` : undefined}><span class="k">From</span> {l.from}</div>
				</li>
			{/each}
		</ul>
	{:else}
		<div class="aq-scroll">
			<table class="aq-table">
				<thead><tr><th>Limit</th><th>Kind</th><th>On</th><th>Ceiling</th><th>Abort Above It</th><th>From</th></tr></thead>
				<tbody>
					{#each lines as l (l.key)}
						<tr>
							<td>{l.label}</td>
							<td>{l.kind}</td>
							<td class="combines">{l.combines}</td>
							<td class="nowrap">{l.ceiling}</td>
							<td class="nowrap">{l.margin}</td>
							<td title={l.sha256 ? `SHA-256 ${l.sha256}` : undefined}>{l.from}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
	{#if notHeld}<Findings items={[{ level: 'warning', message: notHeld }]} />{/if}
</div>

<style>
	.limits {
		display: flex;
		flex-direction: column;
		gap: 6px;
	}

	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	p {
		margin: 0;
	}

	.combines {
		min-width: 220px;
		max-width: 60ch;
	}

	.nowrap {
		white-space: nowrap;
	}

	ul {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		margin: 0;
		padding: 0;
		font-size: var(--text-xs);
		list-style: none;
	}

	li {
		display: flex;
		flex-direction: column;
		gap: 2px;
		padding-top: 6px;
		border-top: 1px solid var(--line-1);
		overflow-wrap: anywhere;
	}

	.top {
		display: flex;
		justify-content: space-between;
		gap: var(--sp-2);
	}

	.kind,
	.k {
		color: var(--text-2);
	}
</style>
