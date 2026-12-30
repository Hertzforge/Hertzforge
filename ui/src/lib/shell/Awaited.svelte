<script lang="ts">
	/**
	 * What stands where the landing page would, until the analysis service has said whether this page
	 * had a project open (`ProjectState.awaited`). It offers nothing that starts or opens a project,
	 * which would take the place of the one on its way back. The test screens need no project, so they
	 * can be gone to where the service does not answer.
	 */
	import type { AppState } from '$lib/app/state.svelte';

	let { app }: { app: AppState } = $props();
	const a = $derived(app.analysis);
	const silent = $derived(!a.isOpen && a.attempts > 2);
</script>

<div class="awaited" data-testid="awaited">
	<p role="status">
		{#if a.isOpen}
			Looking for the project that was open here. This can take a while when work on it is still in progress.
		{:else if silent}
			The analysis service at {a.url} is not answering. This page keeps trying by itself. If it does not come, start Hertzforge again.
		{:else}
			The analysis service is starting. Projects can be opened once it is ready.
		{/if}
	</p>
	{#if silent && app.config.control}
		<button class="btn sm" data-testid="awaited-acquire" onclick={() => app.go('acquire')}>Go to Acquire & Control</button>
	{/if}
</div>

<style>
	.awaited {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: var(--sp-3);
		max-width: 620px;
		margin: 0 auto;
		padding: clamp(var(--sp-5), 7vh, 72px) var(--sp-5);
		/* a service that answers at once is not worth a flash of words */
		animation: comes 0s 0.4s backwards;
	}

	p {
		margin: 0;
		color: var(--text-2);
		font-size: var(--text-sm);
		overflow-wrap: anywhere;
	}

	@keyframes comes {
		from {
			visibility: hidden;
		}
	}
</style>
