<script lang="ts">
	/**
	 * One figure drawn to a picture with no window (`hertzforge figure`, `hertzforge.save_figure`):
	 * a plot's views, as a report's figure block draws them, alone on a page of a fixed size. The
	 * page is the report viewer with a figure in place of a report, so the plot is drawn by the
	 * shell's own viewers, exactly as the app draws it. When it has drawn it sets
	 * `window.__hertzforgeRecorder`, and the picture is taken of the whole page.
	 */
	import { onMount, tick } from 'svelte';
	import type { ReportPageBlock, View } from '$lib/protocol/types';
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import { levelLook, limitLook } from '$lib/viz/runLook';
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';

	export interface FigureSetup {
		width: number;
		height: number;
		/** The line written under the figure, or none. */
		caption?: string;
		/** What the figure's maker says under it: a thinned curve, a channel left out. */
		note?: string;
		/**
		 * Grow to the content, `height` then being the height each plot is given rather than the
		 * stage's: a reading's rows run as long as they need, and the picture is taken of all of it.
		 */
		fit?: boolean;
	}

	interface Props {
		views: View[];
		setup: FigureSetup;
		/** A table of plots, a row a node and a column a direction, as the report page lays it out. */
		grid?: ReportPageBlock['grid'];
	}
	let { views, setup, grid }: Props = $props();
	let stage = $state<HTMLDivElement | null>(null);

	/** How long a plot may take to lay out its canvas before the picture gives up on it. */
	const DRAW_MS = 20000;

	const frame = () => new Promise((r) => requestAnimationFrame(() => r(null)));

	const sized = (view: View) => view.view === 'reading' || view.view === 'table' || view.view === 'bars';
	/** With `fit`, the height each plot gets: the given height shared by the plots, at least 220. */
	const plotHeight = $derived(Math.max(220, Math.floor(setup.height / Math.max(1, views.filter((v) => !sized(v)).length))));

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

<!-- the words for a plot's shaded zones and marks, under it, as the report page writes them -->
{#snippet zoneKey(view: View)}
	{#if view.view === 'spectrum' && view.key?.length}
		<p class="key">
			{#each view.key as [code, words] (code)}<span class="keyed"><i class="swatch {code}"></i>{words}</span>{/each}
		</p>
	{/if}
{/snippet}

{#snippet pane(view: View)}
	{#if view.view === 'spectrum'}
		<!-- a picture has no cursor to read out and no button to copy it with -->
		{@const looked = levelLook(limitLook(view))}
		<SpectrumPane view={looked.view} styles={looked.styles} showTitle={false} minHeight={120} readout={false} copyButton={false} />
	{:else}
		<ViewRenderer {view} showTitle={false} minHeight={120} whole />
	{/if}
{/snippet}

<div class="stage" class:fit={setup.fit} bind:this={stage} style:width="{setup.width}px" style:height={setup.fit ? undefined : `${setup.height}px`} data-testid="figure-stage">
	{#if grid}
		<!-- a table of plots: a row a node, a column a direction (`ReportPage`'s grid) -->
		<div class="plotgrid" data-testid="figure-grid" style:--columns={Math.max(1, grid.columns.length)} style:--rows={Math.max(1, grid.rows.length)}>
			<div class="corner"></div>
			{#each grid.columns as column, c (c)}<div class="colhead">{column}</div>{/each}
			{#each grid.rows as row, r (r)}
				<div class="rowhead">{row.label}</div>
				{#each row.cells as cell, c (c)}
					<div class="cell">
						{#each cell as placed (placed.view)}
							{@const view = views[placed.view]}
							{#if view}
								<div class="view">{@render pane(view)}</div>
								{@render zoneKey(view)}
								<p class="celltitle"><b>{placed.caption}</b>{placed.note ? ` (${placed.note})` : ''}</p>
							{/if}
						{/each}
					</div>
				{/each}
			{/each}
		</div>
	{:else}
		{#each views as view, i (i)}
			<!-- a reading's rows and a table take the height they need; a plot the rest -->
			<div class="view" class:sized={sized(view)} style:height={setup.fit && !sized(view) ? `${plotHeight}px` : undefined}>{@render pane(view)}</div>
			{@render zoneKey(view)}
		{/each}
	{/if}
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

	.view.sized,
	.fit .view {
		flex: none;
	}

	/* grown to its content: it scrolls no part of itself away */
	.stage.fit {
		position: absolute;
	}

	/* the rows share the stage's height, as the views do outside a grid */
	.plotgrid {
		flex: 1 1 0;
		min-height: 0;
		display: grid;
		grid-template-columns: max-content repeat(var(--columns), minmax(0, 1fr));
		grid-template-rows: max-content repeat(var(--rows), minmax(0, 1fr));
		gap: var(--sp-1) var(--sp-3);
	}

	.colhead {
		font-weight: 650;
		text-align: center;
		font-size: var(--text-xs);
	}

	.rowhead {
		align-self: center;
		font-weight: 650;
		white-space: nowrap;
		font-size: var(--text-xs);
	}

	.cell {
		min-width: 0;
		min-height: 0;
		display: flex;
		flex-direction: column;
	}

	.key,
	.caption,
	.celltitle,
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
