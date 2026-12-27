<script lang="ts">
	/**
	 * A report drawn by the shell's own viewers (`report.views`): its marking above and below,
	 * its title, and each block in turn, text as the core wrote it from the block's markdown and
	 * each figure's views through `ViewRenderer`, under its number and caption, as every module
	 * draws them. It knows nothing about the service: it is handed the page and says which block
	 * was clicked. With `editing`, an unbound slot shows as a card saying what it was, a click
	 * selects its block (the report itself with a click outside the blocks), and the selected
	 * block is outlined; read, nothing is selectable and unbound slots are left out.
	 */
	import type { ReportPageBlock, ReportPageData, View } from '$lib/protocol/types';
	import { axesSaid } from './panels';
	import { withoutGaps } from './gaps';
	import { columnParts } from './paper';
	import { oneX } from '$lib/viz/axes';
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';

	interface Props {
		page: ReportPageData;
		editing?: boolean;
		/** The report block selected, or null for the report itself. */
		selected?: number | null;
		onselect?: (block: number | null) => void;
	}

	let { page, editing = false, selected = null, onselect }: Props = $props();

	const shown = $derived(editing ? page.blocks : page.blocks.filter((b) => b.kind !== 'unbound'));

	/** The height a figure's view is given: a 3-D scene wants more, and a matrix a row's worth per row. */
	function height(block: ReportPageBlock): number {
		const view = block.views?.[0];
		if (!view) return 240;
		if (view.view === 'shape3d') return 380;
		// a stage of every channel in depth, as wide as the page: room to read it
		if (view.view === 'waterfall') return 520;
		// a plot that shares one printed page with tables
		if (block.short) return 300;
		if (view.view === 'table' || view.view === 'bars' || view.view === 'reading') return 0;
		// a coherence map or a MAC: tall enough that every row is labeled (the pane thins its
		// labels below 13 px a row), with room under it for the tilted ticks and the legend
		if (view.view === 'matrix') return Math.max(300, 16 * view.rows.ticks.length + 160);
		return 300;
	}

	/** A table in the parts it is printed in (`columnParts`), where the paper is not wide enough for it whole; else none. */
	function printedIn(view: View): View[] {
		if (editing || view.view !== 'table') return [];
		const parts = columnParts(view.columns, view.rows);
		return parts.length < 2 ? [] : parts.map((part) => ({ ...view, columns: part.map((c) => view.columns[c]), rows: view.rows.map((row) => part.map((c) => row[c] ?? '')) }));
	}

	/** A caption as paper can say it, which has no list to open. */
	const onPaper = (caption: string) => caption.replace('the rest are on the drop-down', 'the others are not printed');

	/** A small plot of several: its axes have no room for their names, which its figure's legend says once. */
	function untitled(view: View): View {
		if (view.view !== 'spectrum') return view;
		return { ...view, x: { ...view.x, label: '', unit: null }, y: { ...view.y, label: '', unit: null } };
	}

	/** A sheet handed on alone begins with the report's own title as its heading: it is not written twice. */
	const titled = $derived.by(() => {
		const first = shown[0]?.kind === 'text' ? (shown[0].html ?? '') : '';
		const heading = /^\s*(?:<div[^>]*>\s*)*<h[23][^>]*>([\s\S]*?)<\/h[23]>/.exec(first)?.[1];
		if (heading === undefined) return false;
		const plain = heading.replace(/<[^>]*>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#(39|x27);/g, "'").replace(/&amp;/g, '&');
		return plain.trim() === page.title.trim();
	});

	function choose(e: MouseEvent, block: number | null) {
		if (!editing) return;
		e.stopPropagation();
		onselect?.(block);
	}

	/**
	 * A wheel over a figure scrolls the page, as a document's should, and zooms the plot only with
	 * Cmd or Ctrl held or on a trackpad pinch (which the browser sends with Ctrl): the plots span
	 * the page, so a wheel they all took left nowhere to scroll from. Caught on its way down, before
	 * the plot's own handler, and left to the browser.
	 */
	function scrollsPage(e: WheelEvent) {
		if (!e.ctrlKey && !e.metaKey) e.stopPropagation();
	}

	function keyed(e: KeyboardEvent, block: number | null) {
		if (editing && (e.key === 'Enter' || e.key === ' ')) {
			e.preventDefault();
			onselect?.(block);
		}
	}
</script>

<!-- the words for a plot's shaded zones and marks, under it: in a grid's cell and under a figure of one channel alike -->
{#snippet zoneKey(view: View)}
	{#if view.view === 'spectrum' && view.key?.length}
		<p class="key">
			{#each view.key as [code, words] (code)}<span class="keyed"><i class="swatch {code}"></i>{words}</span>{/each}
		</p>
	{/if}
{/snippet}

<!-- a click between the blocks selects the report itself; the blocks take the keyboard -->
<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<article class="page" class:editing data-testid="report-page" onclick={(e) => choose(e, null)}>
	{#if page.marking}<p class="marking" data-testid="report-marking-top">{page.marking}</p>{/if}
	{#if !titled}<h1 class="title">{page.title}</h1>{/if}
	{#each shown as block, k (k)}
		{@const picked = editing && block.block !== null && block.block === selected}
		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<section
			class="block {block.kind}"
			class:picked
			data-testid="report-block"
			data-block={block.block}
			role={editing ? 'button' : undefined}
			tabindex={editing ? 0 : undefined}
			aria-pressed={editing ? picked : undefined}
			aria-label={editing ? `Block ${(block.block ?? 0) + 1}${block.label ? `, ${block.label}` : ''}` : undefined}
			onclick={(e) => choose(e, block.block)}
			onkeydown={(e) => keyed(e, block.block)}
		>
			{#if block.kind === 'text'}
				<!-- the core's escaped subset of markdown: headings, emphasis, code and lists -->
				<div class="text">{@html editing ? (block.html ?? '') : withoutGaps(block.html ?? '')}</div>
			{:else if block.kind === 'figure'}
				<figure onwheelcapture={scrollsPage}>
					{#if block.grid && block.panels}
						<!-- small plots of a printed page, under one legend -->
						<div class="plotgrid panels" data-testid="report-panels" style:--columns={Math.max(1, block.grid.columns.length)}>
							{#each block.grid.rows as row, r (r)}
								{#each row.cells as cell, c (c)}
									{#each cell as placed (placed.view)}
										{@const view = block.views?.[placed.view]}
										{#if view}
											<div class="cell">
												<p class="celltitle"><b>{placed.caption}</b></p>
												<div class="panel">
													<ViewRenderer view={untitled(view)} printed showTitle={false} minHeight={130} legend="off" />
												</div>
											</div>
										{/if}
									{/each}
								{/each}
							{/each}
						</div>
						<p class="key" data-testid="report-panel-lines">
							<span>{axesSaid(block.views ?? [])}</span>
							{#each block.panels as [words, dash] (words)}
								<span class="keyed"><svg width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke="currentColor" stroke-width="1.6" stroke-dasharray={dash === 'dashed' ? '7 4' : dash === 'dotted' ? '2 3' : dash === 'dash-dot' ? '9 3 2 3' : 'none'} /></svg>{words}{dash ? `, ${dash}` : ', solid'}</span>
							{/each}
							{#if block.views?.some((v) => v.view === 'spectrum' && v.series.some((s) => oneX(s.x) !== null))}
								<span class="keyed"><svg width="12" height="10" aria-hidden="true"><circle cx="6" cy="5" r="3.4" fill="none" stroke="currentColor" stroke-width="1.4" /></svg>circle: a level at one frequency</span>
							{/if}
							<span class="lowsaid" data-testid="report-low-said">Some plots do not show their lower values</span>
						</p>
					{:else if block.grid}
						<!-- a table of plots: a row a node, a column a direction -->
						<div class="plotgrid" data-testid="report-grid" style:--columns={Math.max(1, block.grid.columns.length)}>
							<div class="corner"></div>
							{#each block.grid.columns as column, c (c)}<div class="colhead">{column}</div>{/each}
							{#each block.grid.rows as row, r (r)}
								<div class="rowhead">{row.label}</div>
								{#each row.cells as cell, c (c)}
									<div class="cell" data-testid="report-grid-cell">
										{#each cell as placed (placed.view)}
											{@const view = block.views?.[placed.view]}
											{#if view}
												<div class="view" style:height="260px">
													<ViewRenderer {view} printed showTitle={false} minHeight={200} />
												</div>
												{@render zoneKey(view)}
												<p class="celltitle"><b>{placed.caption}</b>{placed.note ? ` (${placed.note})` : ''}</p>
												{#each placed.facts ?? [] as [label, text] (label)}
													<p class="fact"><b>{label}:</b> {text}</p>
												{/each}
											{/if}
										{/each}
									</div>
								{/each}
							{/each}
						</div>
					{:else}
					{#each block.views ?? [] as view, i (i)}
						{@const parts = printedIn(view)}
						<!-- a plot has its legend and its readout under it: in a box as high as the plot alone, the legend was cut and the caption behind it -->
						<div class="view" class:onscreen={parts.length > 0} style:height={height(block) && (block.short || view.view !== 'spectrum') ? `${height(block)}px` : undefined}>
							<ViewRenderer {view} printed showTitle={false} minHeight={block.short ? 200 : height(block) || (view.view === 'spectrum' ? 240 : 160)} whole />
						</div>
						{#each parts as part, p (p)}
							<div class="view onpaper" data-testid="report-table-part">
								{#if p}<p class="continued">The same rows, their other columns</p>{/if}
								<ViewRenderer view={part} printed showTitle={false} minHeight={160} whole />
							</div>
						{/each}
						<p class="key lowsaid">Lower values not shown</p>
						{@render zoneKey(view)}
					{/each}
					{/if}
					{#if block.label || block.caption}
						<figcaption><b>{block.label}</b>{block.label && block.caption ? '. ' : ''}<span class="onscreen">{block.caption}</span><span class="onpaper">{onPaper(block.caption ?? '')}</span></figcaption>
					{/if}
					{#if block.note}<p class="note">{block.note}</p>{/if}
				</figure>
			{:else}
				<div class="unbound" data-testid="report-unbound">
					{block.empty ? `This ${block.was ?? 'block'} has nothing to draw from what it is bound to.` : `This ${block.was ?? 'block'} is not bound to anything in the project yet; choose its source in the pane.`}
				</div>
			{/if}
		</section>
	{/each}
	{#if page.marking}<p class="marking" data-testid="report-marking-bottom">{page.marking}</p>{/if}
</article>

<style>
	/* a line of dots leads to a page number, and only paper has those */
	:global([data-contents] span:has(+ [data-part]:empty)) {
		visibility: hidden;
	}
	.plotgrid {
		display: grid;
		grid-template-columns: max-content repeat(var(--columns), minmax(0, 1fr));
		gap: var(--sp-2) var(--sp-3);
		align-items: start;
	}

	.plotgrid.panels {
		grid-template-columns: repeat(var(--columns), minmax(0, 1fr));
		gap: 2px var(--sp-3);
	}

	.panel {
		height: 134px;
	}

	/* a button over a plot this small covers its curve, so the words are under the plots */
	.panel :global(.lowfoot),
	.lowsaid,
	.key.lowsaid {
		display: none;
	}

	.plotgrid.panels:has(:global(.lowfoot)) + .key .lowsaid {
		display: inline;
	}

	/* a table wider than the paper is printed in parts, and read whole on the screen */
	.onpaper {
		display: none;
	}

	.continued {
		margin: 0 0 2px;
		font-size: var(--text-xs);
	}

	@media print {
		.onscreen {
			display: none;
		}

		.onpaper {
			display: block;
		}

		span.onpaper {
			display: inline;
		}

		/* what is pressed or slid on the screen, with its words */
		.view :global(button),
		.view :global(select),
		.view :global(input),
		.view :global(label:has(input, select)) {
			display: none;
		}

		.view :global(th),
		.view :global(td) {
			padding: 1px 4px;
			font-size: 10.5px;
			white-space: normal;
			overflow-wrap: break-word;
		}

		.view :global(.scroll) {
			overflow: visible;
		}
	}

	/* and paper has nothing to press */
	@media print {
		.view :global(.lowfoot),
		.view :global([data-testid='table-copy']) {
			display: none;
		}

		.view:has(:global(.lowfoot)) + .key.lowsaid {
			display: block;
		}
	}

	/* nothing to press on paper, and its room is the plot's */
	.panel :global(.head) {
		display: none;
	}

	.colhead {
		font-weight: 650;
		text-align: center;
	}

	.rowhead {
		padding-top: var(--sp-2);
		font-weight: 650;
		white-space: nowrap;
	}

	.cell {
		min-width: 0;
	}

	.key,
	.celltitle,
	.fact {
		margin: 2px 0 0;
		font-size: var(--text-xs);
	}

	.key {
		display: flex;
		flex-wrap: wrap;
		gap: 2px 12px;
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

	/* the window's whole width, so a large screen gives the plots their room */
	.page {
		padding: var(--sp-4) var(--sp-5) var(--sp-6);
		color: var(--text-1);
		font-size: var(--text-sm);
		line-height: 1.5;
	}

	.marking {
		margin: 0 0 var(--sp-3);
		text-align: center;
		font-weight: 700;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		font-size: var(--text-xs);
	}

	.title {
		margin: 0 0 var(--sp-4);
		font-size: 1.6em;
		font-weight: 650;
	}

	.block {
		margin: 0 0 var(--sp-4);
		border-radius: var(--radius-md);
		outline: 2px solid transparent;
		outline-offset: 4px;
	}

	.editing .block {
		cursor: pointer;
	}

	.editing .block:hover {
		outline-color: var(--line-2);
	}

	.block.picked,
	.editing .block.picked:hover {
		outline-color: var(--accent);
	}

	/* a text block's own tables, as a series report has them: a wide one scrolls in its place. A
	   derivation's (`.tight`, `.reads`) have the report's own style, which its printed sheets are fitted to */
	.text :global(.tablewrap) {
		overflow-x: auto;
	}

	.text :global(table:not(:is(.tight, .reads) *)) {
		border-collapse: collapse;
		font-size: var(--text-xs);
		font-variant-numeric: tabular-nums;
	}

	.text :global(:is(th, td):not(:is(.tight, .reads) *)) {
		max-width: 42ch;
		padding: 3px var(--sp-3) 3px 0;
		border-bottom: 1px solid var(--line-2);
		text-align: left;
		vertical-align: top;
		overflow-wrap: anywhere;
	}

	.text :global(h2),
	.text :global(h3),
	.text :global(h4) {
		margin: var(--sp-4) 0 var(--sp-2);
		font-weight: 650;
	}

	.text :global(p) {
		margin: 0 0 var(--sp-2);
	}

	figure {
		margin: 0;
	}

	.view {
		min-width: 0;
		margin-bottom: var(--sp-2);
	}

	figcaption {
		color: var(--text-2);
		font-size: var(--text-xs);
	}

	.note {
		margin: 2px 0 0;
		color: var(--text-3);
		font-size: var(--text-2xs, 11px);
		font-style: italic;
	}

	@media print {
		.page {
			padding: 0;
		}

		.block {
			break-inside: avoid;
			outline: none;
		}

		.title {
			break-after: avoid;
		}
	}

	.unbound {
		padding: var(--sp-3);
		border: 1px dashed var(--line-2);
		border-radius: var(--radius-md);
		color: var(--text-3);
		font-size: var(--text-xs);
	}
</style>
