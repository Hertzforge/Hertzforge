<script lang="ts">
	/** Findings as a list: each with its symbol and its word (Error or Warning), never a color alone. */
	import FindingMark from '$lib/forms/FindingMark.svelte';
	interface Props {
		items: { level: 'error' | 'warning' | 'note'; message: string }[];
		id?: string;
		testid?: string;
	}
	let { items, id, testid }: Props = $props();
</script>

{#if items.length}
	<ul class="aq-findings" {id} data-testid={testid} aria-live="polite">
		{#each items as f, i (i)}
			<li class={f.level}>
				{#if f.level === 'error'}
					<FindingMark level="error" />
					<span class="tag">Error</span>
				{:else if f.level === 'warning'}
					<FindingMark level="warning" />
					<span class="tag">Warning</span>
				{:else}
					<FindingMark level="note" />
					<span class="tag">Note</span>
				{/if}
				<span>{f.message}</span>
			</li>
		{/each}
	</ul>
{/if}
