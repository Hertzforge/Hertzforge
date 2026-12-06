<script lang="ts">
	/**
	 * One figure drawn to a picture with no window (`hertzforge figure`, `hertzforge.save_figure`):
	 * a plot's views, as a report's figure block draws them, alone on a page of a fixed size. The
	 * page is the report viewer with a figure in place of a report, so the plot is drawn by the
	 * shell's own viewers, exactly as the app draws it. When it has drawn it sets
	 * `window.__hertzforgeRecorder`, and the picture is taken of the whole page.
	 */
	import { onMount, tick } from 'svelte';
	import type { View } from '$lib/protocol/types';
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';

	export interface FigureSetup {
		width: number;
		height: number;
		/** The line written under the figure, or none. */
		caption?: string;
		/** What the figure's maker says under it: a thinned curve, a channel left out. */
		note?: string;
	}

	interface Props {
		views: View[];
		setup: FigureSetup;
	}
	let { views, setup }: Props = $props();
	let stage = $state<HTMLDivElement | null>(null);

	/** How long a plot may take to lay out its canvas before the picture gives up on it. */
	const DRAW_MS = 20000;

	const frame = () => new Promise((r) => requestAnimationFrame(() => r(null)));

	/** Every plot's canvas laid out at a size above zero: what uPlot does once it has drawn. */
	function drawn(): boolean {
		const canvases = stage?.querySelectorAll('canvas') ?? [];
		return [...canvases].every((c) => c.width > 0 && c.height > 0);
	}

	onMount(async () => {
		const w = window as unknown as { __hertzforgeRecorder?: unknown; __hertzforgeRecorderFailed?: string };
		await document.fonts.ready;
		await tick();
		const start = performance.now();
		while (!drawn()) {
			if (performance.now() - start > DRAW_MS) {
				w.__hertzforgeRecorderFailed = 'the plot did not lay itself out';
				return;
			}
			await frame();
		}
		// two frames more: the axes and the legend are drawn on the frame after the canvas is sized
		await frame();
		await frame();
		w.__hertzforgeRecorder = { info: () => ({ views: views.length }) };
	});
</script>

<div class="stage" bind:this={stage} style:width="{setup.width}px" style:height="{setup.height}px" data-testid="figure-stage">
	{#each views as view, i (i)}
		<div class="view">
			{#if view.view === 'spectrum'}
				<!-- a picture has no cursor to read out and no button to copy it with -->
				<SpectrumPane {view} showTitle={false} minHeight={120} readout={false} copyButton={false} />
			{:else}
				<ViewRenderer {view} showTitle={false} minHeight={120} whole />
			{/if}
		</div>
		{#if view.view === 'spectrum' && view.key?.length}
			<p class="key">
				{#each view.key as [code, words] (code)}<span class="keyed"><i class="swatch {code}"></i>{words}</span>{/each}
			</p>
		{/if}
	{/each}
	{#if setup.caption}<p class="caption">{setup.caption}</p>{/if}
	{#if setup.note}<p class="note">{setup.note}</p>{/if}
</div>

<style>
	.stage {
		position: fixed;
		inset: 0 auto auto 0;
		display: flex;
		flex-direction: column;
		gap: var(--sp-1);
		padding: var(--sp-2);
		box-sizing: border-box;
		background: var(--bg-0);
		color: var(--text-1);
	}

	/* the other panes' Copy Image button: a picture has nothing to click */
	.stage :global(.copyimg) {
		display: none;
	}

	.view {
		flex: 1 1 0;
		min-height: 0;
		display: flex;
		flex-direction: column;
	}

	.key,
	.caption,
	.note {
		margin: 2px 0 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.caption {
		color: var(--text-1);
	}

	/* the zones' key, as the report page writes it under a plot (`ReportPage`) */
	.key {
		display: flex;
		flex-wrap: wrap;
		gap: 2px 12px;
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
		background: color-mix(in srgb, #d9a441 40%, transparent);
	}

	.swatch.above {
		background: color-mix(in srgb, #d6453d 40%, transparent);
	}

	.swatch.below {
		background: color-mix(in srgb, #3d7fd6 40%, transparent);
	}

	.swatch.exceed_over {
		background: #d6453d;
	}

	.swatch.exceed_under {
		background: #3d7fd6;
	}
</style>
