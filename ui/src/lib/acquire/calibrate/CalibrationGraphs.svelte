<script lang="ts">
	/** Each channel and range's errors against their limits (`calibrateResults`). */
	import type { Point } from '$lib/protocol/calibrate';
	import { LEGEND, SCREEN, graphGroups, graphSvg, legendSvg } from './calibrateResults';

	interface Props {
		points: Point[] | null | undefined;
	}
	let { points }: Props = $props();
	const groups = $derived(graphGroups(points));
</script>

{#if groups.length}
	<!-- drawn from the record's numbers; every word in it is escaped -->
	<ul class="legend" data-testid="calibrate-legend">
		{#each LEGEND as l (l.mark)}<li>{@html legendSvg(l.mark, SCREEN)} {l.words}</li>{/each}
	</ul>
	<div class="graphs" data-testid="calibrate-graphs">
		{#each groups as g (g.key)}<figure>{@html graphSvg(g, SCREEN)}</figure>{/each}
	</div>
{/if}

<style>
	.legend {
		display: flex;
		flex-wrap: wrap;
		gap: 2px var(--sp-4);
		margin: var(--sp-2) 0;
		padding: 0;
		list-style: none;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.legend :global(svg) {
		vertical-align: middle;
	}

	.graphs {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
		gap: var(--sp-3);
	}

	figure {
		margin: 0;
	}

	figure :global(svg) {
		display: block;
		width: 100%;
		height: auto;
	}
</style>
