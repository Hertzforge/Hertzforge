<script lang="ts">
	/**
	 * Take back: a person's one click to take the seat from an agent client, with nothing asked of
	 * the agent (`seat.take_back`). A live run goes on under the person. Shown only while an agent
	 * holds the seat; it sits beside Abort.
	 */
	import type { AgentSeatState } from '$lib/protocol/types';
	import AgentGate from './AgentGate.svelte';
	import type { SeatHolder } from './feed.svelte';

	interface Props {
		seat: AgentSeatState | null | undefined;
		holder: SeatHolder | null;
		connected: boolean;
		busy: boolean;
		ontakeback: () => void;
		size?: 'sm' | 'md';
	}
	let { seat, holder, connected, busy, ontakeback, size = 'sm' }: Props = $props();
</script>

<AgentGate {seat}>
	{#if holder?.kind === 'agent'}
		<button class="btn take" class:sm={size === 'sm'} data-agent="take-back" disabled={!connected || busy} title="Take the seat back from {holder.name}. A live run goes on under you; the agent is not asked." onclick={ontakeback}>
			<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><path d="M5 3L2 6l3 3" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /><path d="M2.5 6H9a3 3 0 010 6H6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>
			Take Back
		</button>
	{/if}
</AgentGate>

<style>
	.take {
		gap: 5px;
		font-weight: var(--weight-strong);
		border: 1.5px solid var(--text-1);
	}
</style>
