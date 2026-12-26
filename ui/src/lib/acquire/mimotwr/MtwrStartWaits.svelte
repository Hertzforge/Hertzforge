<script lang="ts">
	/** All that holds Start of a MIMO TWR run, each with what to do about it, before Start is pressed. */
	interface Props {
		waits: string[];
	}
	let { waits }: Props = $props();
</script>

{#if waits.length}
	<section class="waits" aria-label="What holds Start" data-testid="mtwr-start-waits">
		<h3>
			<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /><path d="M7 5.4v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /></svg>
			{waits.length === 1 ? '1 Thing Holds Start' : `${waits.length} Things Hold Start`}
		</h3>
		<ol>
			{#each waits as wait (wait)}<li>{wait}</li>{/each}
		</ol>
	</section>
{/if}

<style>
	h3 {
		display: flex;
		align-items: center;
		gap: 6px;
		margin: var(--sp-3) 0 var(--sp-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	ol {
		display: flex;
		flex-direction: column;
		gap: 6px;
		margin: 0;
		padding-left: 18px;
		font-size: var(--text-xs);
		color: var(--text-1);
	}
</style>
