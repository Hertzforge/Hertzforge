<script lang="ts">
	/**
	 * Shows its contents only while the station's agent seat is on (`agentControlsShown`). Every
	 * agent control in the shell is placed inside one, given the store's `agentSeat`.
	 */
	import type { Snippet } from 'svelte';
	import type { AgentSeatState } from '$lib/protocol/types';
	import { agentControlsShown } from './seat';

	let { seat, children }: { seat: AgentSeatState | null | undefined; children: Snippet } = $props();
</script>

{#if agentControlsShown(seat)}{@render children()}{/if}
