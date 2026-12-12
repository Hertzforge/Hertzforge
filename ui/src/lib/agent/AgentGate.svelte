<script lang="ts">
	/**
	 * Shows its contents only while the station's agent seat is on (`agentControlsShown`). Every
	 * agent control in the shell is placed inside one, given the store's `agentSeat`.
	 */
	import type { Snippet } from 'svelte';
	import type { AgentSeatState } from '$lib/protocol/types';
	import { agentControlsShown } from './seat';

	/** `off`: what a page that is only for the seat shows instead while it is off (no agent control). */
	let { seat, children, off }: { seat: AgentSeatState | null | undefined; children: Snippet; off?: Snippet } = $props();
</script>

{#if agentControlsShown(seat)}{@render children()}{:else if off}{@render off()}{/if}
