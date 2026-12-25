<script lang="ts">
	/**
	 * What agents propose at a stop: each in a dashed frame with an agent's mark and word, its choice
	 * and its reason. Taking one chooses its release below, and the person still gives a reason and a
	 * name; putting it aside records their no and leaves the stop.
	 */
	import type { SeriesProposal, SeriesStepKind, SeriesStop } from '$lib/protocol/series';
	import type { SeriesStore } from './seriesStore.svelte';
	import { nameWanting, releaseWords } from './seriesWords';

	interface Props {
		series: SeriesStore;
		stop: SeriesStop;
		step: SeriesStepKind;
		/** The proposal chosen, by its entry. */
		taking: number | null;
		ontake: (proposal: SeriesProposal) => void;
	}
	let { series, stop, step, taking, ontake }: Props = $props();

	const why = $derived(series.whyNo('put_aside') ?? (!series.operator.trim() ? 'Give your name below first: it is kept with your answer.' : nameWanting(series.operator)));
	const time = (unix: number) => new Date(unix * 1000).toLocaleTimeString();
</script>

{#each stop.proposals as p (p.seq)}
	<div class="proposal" data-testid="proposal-{p.seq}" data-taken={taking === p.seq}>
		<p class="head">
			<svg viewBox="0 0 18 18" width="18" height="18" aria-hidden="true" data-mark="agent"><path d="M9 1l7 4v8l-7 4-7-4V5z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-dasharray="3 2" /><circle cx="6.6" cy="9" r="1.2" fill="currentColor" /><circle cx="11.4" cy="9" r="1.2" fill="currentColor" /></svg>
			<strong>An Agent Proposes: {releaseWords(p.choice, stop.rule, step).label}</strong>
			<span class="aq-small">{p.by} (agent), {time(p.at_unix)}</span>
		</p>
		<p class="reason">{p.reason}</p>
		<div class="aq-actions">
			<button class="btn sm" data-testid="proposal-take-{p.seq}" onclick={() => ontake(p)}>{taking === p.seq ? 'Chosen Below' : 'Choose This Release'}</button>
			<button class="btn sm" class:off={!!why} aria-disabled={!!why} title={why ?? 'Your no is recorded. The stop stays.'} data-testid="proposal-aside-{p.seq}" onclick={() => !why && series.putAside(p.seq, '')}>Put Aside</button>
			<span class="aq-small">A proposal releases nothing. You do, below, with your own reason.</span>
		</div>
	</div>
{/each}

<style>
	.proposal {
		margin-top: var(--sp-3);
		padding: var(--sp-3);
		border: 1.5px dashed var(--line-2);
		border-radius: var(--radius-md);
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px var(--sp-2);
		margin: 0;
		font-size: var(--text-sm);
	}

	.reason {
		margin: var(--sp-2) 0;
		font-size: var(--text-sm);
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
