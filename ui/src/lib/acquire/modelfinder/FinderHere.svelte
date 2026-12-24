<script lang="ts">
	/** Simulator only: said wherever the selected station may not run the Model Finder, in the service's own words. */
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';

	interface Props {
		finder: ModelFinderStore;
		/** Open Configure, where the station is chosen. */
		onconfigure?: (() => void) | null;
	}
	let { finder, onconfigure = null }: Props = $props();
	const here = $derived(finder.runsHere);
</script>

{#if here && !here.allowed}
	<div class="here" role="note" data-testid="mf-simulator-only" data-reason={here.reason}>
		<MimoModelMark mark="unknown" word="Simulator Only" />
		<p>{here.message}</p>
		<p class="aq-small aq-muted">The setup can be made and checked here. It cannot be armed.</p>
		{#if onconfigure && !finder.isLive}<button class="btn sm" onclick={onconfigure} data-testid="mf-choose-station">Choose the Station</button>{/if}
	</div>
{/if}

<style>
	.here {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-1) var(--sp-3);
		align-items: center;
		padding: var(--sp-2) var(--sp-3);
		font-size: var(--text-sm);
		color: var(--text-1);
		background: var(--bg-2);
		border: 1px dashed var(--line-3);
		border-radius: var(--radius-md);
	}

	p {
		margin: 0;
	}
</style>
