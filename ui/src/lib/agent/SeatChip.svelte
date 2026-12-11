<script lang="ts">
	/**
	 * Who holds the seat, by shape and words: a dashed edge and a diamond for an agent client, a
	 * solid edge and a dot for a person, each with the holder's name, and for an agent its level,
	 * scope, who handed it off and whether it waits for a person. Never by colour alone.
	 */
	import type { AgentSeatState } from '$lib/protocol/types';
	import AgentGate from './AgentGate.svelte';
	import { SCOPE_WORDS, levelWords, type SeatHolder } from './feed.svelte';

	let { seat, holder }: { seat: AgentSeatState | null | undefined; holder: SeatHolder | null } = $props();

	const agent = $derived(holder?.kind === 'agent');
	const detail = $derived.by(() => {
		if (!holder) return 'Nobody holds the seat';
		if (holder.kind === 'person') return holder.present ? 'Holds the seat' : 'Disconnected; the seat is kept for them';
		const parts = [levelWords(holder.level ?? 0)];
		if (holder.scope) parts.push(SCOPE_WORDS[holder.scope].toLowerCase());
		if (holder.handedBy) parts.push(`handed off by ${holder.handedBy}`);
		if (!holder.present) parts.push('disconnected');
		return parts.join(' · ');
	});
	const waiting = $derived(holder?.kind === 'agent' && holder.suspended ? (holder.suspended === 'hold' ? 'Waiting for a person: review hold' : 'Waiting for a person: a warning') : null);
</script>

<AgentGate {seat}>
	<span class="chip" class:agent class:person={!agent} data-agent="seat-chip" data-holder={holder?.kind ?? 'none'} role="status">
		{#if agent}
			<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M6 0.8L11.2 6 6 11.2 0.8 6z" fill="currentColor" /></svg>
		{:else if holder}
			<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><circle cx="6" cy="6" r="4" fill="currentColor" /></svg>
		{:else}
			<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><circle cx="6" cy="6" r="4" fill="none" stroke="currentColor" stroke-width="1.4" /></svg>
		{/if}
		<span class="who">
			<b>{agent ? 'Agent' : holder ? 'Person' : 'Seat'}{#if holder}: {holder.name}{/if}</b>
			<span class="sub">{detail}{#if waiting} · <strong>{waiting}</strong>{/if}</span>
		</span>
	</span>
</AgentGate>

<style>
	.chip {
		display: inline-flex;
		align-items: center;
		gap: var(--sp-2);
		min-width: 0;
		padding: 2px 10px;
		font-size: var(--text-xs);
		color: var(--text-1);
		background: var(--bg-2);
		border: 1.5px solid var(--line-3);
		border-radius: var(--radius-md);
	}

	.chip.agent {
		border-style: dashed;
	}

	.who {
		display: flex;
		flex-direction: column;
		min-width: 0;
		line-height: 1.25;
	}

	.who b {
		font-weight: var(--weight-strong);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.sub {
		color: var(--text-3);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.sub strong {
		color: var(--text-1);
		font-weight: var(--weight-strong);
	}
</style>
