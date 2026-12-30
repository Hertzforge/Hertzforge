<script lang="ts">
	/**
	 * An agent's request that waits for a person while the activity pane, where it is answered, is not
	 * on show: the pane is folded, another package is, or the run log fills the window. It stands in
	 * the frame until the pane is, so no request waits unseen.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import AgentGate from './AgentGate.svelte';

	let { app }: { app: AppState } = $props();
	const waits = $derived(app.requestsUnseen);
</script>

<AgentGate seat={app.acquire.agentSeat}>
	{#if waits.length}
		<div class="waits" role="alert" data-testid="notice-request" data-agent="waits">
			<strong>{waits.length === 1 ? `The agent ${waits[0].agent} asks for approval.` : `${waits.length} requests of an agent wait for approval.`}</strong>
			<span>Nothing it asked for starts before a person answers.</span>
			<button class="btn sm primary" data-testid="notice-request-show" onclick={() => app.showRequest()}>{waits.length === 1 ? 'Show the Request' : 'Show the Requests'}</button>
		</div>
	{/if}
</AgentGate>

<style>
	.waits {
		display: flex;
		flex: none;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px var(--sp-3);
		padding: 6px var(--sp-4);
		color: var(--text-1);
		font-size: var(--text-sm);
		background: var(--bg-2);
		border-bottom: 1px solid var(--line-2);
	}

	span {
		flex: 1 1 260px;
		min-width: 0;
	}
</style>
