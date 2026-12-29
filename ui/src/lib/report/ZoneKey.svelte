<script lang="ts">
	/** The words for a plot's shaded zones and marks, under it: on the report's page and in its figures. */
	import type { View } from '$lib/protocol/types';

	interface Props {
		view: View;
	}
	let { view }: Props = $props();
</script>

{#if view.view === 'spectrum' && view.key?.length}
	<p class="key">
		{#each view.key as [code, words] (code)}<span class="keyed"><i class="swatch {code}"></i>{words}</span>{/each}
	</p>
{/if}

<style>
	.key {
		display: flex;
		flex-wrap: wrap;
		gap: 2px 12px;
		margin: 2px 0 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.keyed {
		display: inline-flex;
		align-items: center;
		gap: 4px;
	}

	.swatch {
		display: inline-block;
		width: 12px;
		height: 10px;
		border-radius: 2px;
	}

	.swatch.warning {
		background: color-mix(in srgb, var(--series-tolerance) 40%, transparent);
	}

	.swatch.above {
		background: color-mix(in srgb, var(--series-abort) 40%, transparent);
	}

	.swatch.below {
		background: color-mix(in srgb, var(--series-abort-low) 40%, transparent);
	}

	.swatch.exceed_over {
		background: var(--series-abort);
	}

	.swatch.exceed_under {
		background: var(--series-abort-low);
	}
</style>
