<script lang="ts">
	/**
	 * The study host every analysis module shares: the project tree, the action table beside it, and
	 * what the selection shows. A module (`only`) differs in which verbs the table offers. An act's
	 * result joins the tree; a reading takes the view until its default row is clicked.
	 */
	import { tick, type Snippet } from 'svelte';
	import { paneKey, type AppState } from '$lib/app/state.svelte';
	import type { View, Workspace } from '$lib/protocol/types';
	import ArticleModelPage from '$lib/model/ArticleModelPage.svelte';
	import { ArticleModelStore } from '$lib/model/articleModelStore.svelte';
	import ProjectPanel from '$lib/project/ProjectPanel.svelte';
	import { textSaid } from '$lib/project/runNames';
	import ActionTable from './ActionTable.svelte';
	import { clickDraws, columnShare, dragDivider, foldsBeside, lonePlot, shownForms, topColumns, twoForms } from './readingLayout';
	import Icon from '$lib/shell/Icon.svelte';
	import SpecMatrix from '$lib/viz/SpecMatrix.svelte';
	import { withoutTwice } from '$lib/viz/pairs';
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';

	/** A channel table's views. */
	const TABLE_VIEWS: Record<string, string> = { channels: 'Channels', response: 'Response transformation', reference: 'Reference transformation' };

	/** Where a shape set's values are read. */
	const ARROW_CHOICES: Record<string, string> = { all: 'All channels', control: 'Control channels', reference: 'References', response: 'Responses', monitor: 'Monitors' };
	const VALUES_CHOICES: Record<string, string> = {
		all: 'All DOFs',
		control: 'Control channels',
		reference: 'References',
		response: 'Responses',
		monitor: 'Monitors'
	};

	interface Props {
		app: AppState;
		/** The module shown: its operations, and those every module offers. */
		only: Workspace;
		/** Shown in place of the action table and the reading, beside the tree: the fitting screen. */
		replacing?: Snippet;
	}
	let { app, only, replacing }: Props = $props();

	const a = $derived(app.analyze);
	/** The selection is drawn as its matrix, or will be once it is read. */
	const asMatrix = $derived(a.asMatrix && a.shown?.offers?.opens_as === 'matrix_grid' && a.matrixRead !== 'failed');
	/** The article model selected by itself, which is shown on a page of its own. */
	const articleModel = $derived.by(() => {
		const { objects } = app.project.selection;
		return objects.length === 1 && app.project.summary?.objects.find((o) => o.name === objects[0])?.kind === 'article_model' ? objects[0] : null;
	});
	const articleModels = new ArticleModelStore({ request: (method, params) => app.analysis.request(method, params) });
	/** What the selection plots, as a plot's choice of scales is kept: the kinds of its objects. */
	const scaleOf = $derived.by(() => {
		const kinds = new Map((app.project.summary?.objects ?? []).map((o) => [o.name, o.kind]));
		return [...new Set(app.project.selection.objects.map((name) => kinds.get(name) ?? 'object'))].sort().join('+');
	});

	// the action column's width, dragged by its edge and remembered; put away, it waits in the frame's header
	const TABLE_KEY = 'hertzforge.actionTable';
	const TABLE_WIDTH = 320;
	function remembered(): { width: number; away: boolean } {
		try {
			return { width: TABLE_WIDTH, away: false, ...JSON.parse(localStorage.getItem(TABLE_KEY) ?? '{}') };
		} catch {
			return { width: TABLE_WIDTH, away: false };
		}
	}
	// the project tree, put away by its close button as the action table is, and remembered
	const TREE_KEY = 'hertzforge.projectTree';
	let treeAway = $state((() => {
		try {
			return JSON.parse(localStorage.getItem(TREE_KEY) ?? '{}').away === true;
		} catch {
			return false;
		}
	})());
	function keepTree(away: boolean) {
		treeAway = away;
		try {
			localStorage.setItem(TREE_KEY, JSON.stringify({ away }));
		} catch {
			// kept for this session only
		}
	}
	let tableWidth = $state(remembered().width);
	let tableAway = $state(remembered().away);
	function keepTable() {
		try {
			localStorage.setItem(TABLE_KEY, JSON.stringify({ width: tableWidth, away: tableAway }));
		} catch {
			// kept for this session only
		}
	}
	/**
	 * An article model's page is read across, so on a narrow screen it starts with the tree and the
	 * action table folded to their buttons. That fold is this page's own: what a person put away or
	 * left open elsewhere is neither changed nor written over.
	 */
	let screenWidth = $state(typeof window === 'undefined' ? Infinity : window.innerWidth);
	const folds = $derived(foldsBeside(screenWidth, articleModel !== null && !replacing));
	let unfolded = $state({ tree: false, table: false });
	$effect(() => {
		// each time it comes into force, both start folded again
		if (!folds) unfolded = { tree: false, table: false };
	});
	const treeShut = $derived(folds ? !unfolded.tree : treeAway);
	const tableShut = $derived(folds ? !unfolded.table : tableAway);
	/** Fold or open the tree, and put the focus on what stands in its place. */
	async function foldTree(away: boolean) {
		if (folds) unfolded.tree = !away;
		else keepTree(away);
		await follows(away ? 'project-tree-back' : 'project-tree-away');
	}
	async function foldTable(away: boolean) {
		if (folds) unfolded.table = !away;
		else {
			tableAway = away;
			keepTable();
		}
		await follows(away ? 'action-table-back' : 'action-table-away');
	}
	async function follows(testid: string) {
		await tick();
		document.querySelector<HTMLElement>(`[data-testid="${testid}"]`)?.focus();
	}
	function dragEdge(e: PointerEvent) {
		e.preventDefault();
		const start = e.clientX;
		// from where it is drawn: a narrow window draws the default width narrower
		const from = (e.currentTarget as HTMLElement).parentElement?.getBoundingClientRect().width ?? tableWidth;
		const move = (m: PointerEvent) => {
			tableWidth = Math.min(900, Math.max(160, from + m.clientX - start));
		};
		const up = () => {
			window.removeEventListener('pointermove', move);
			window.removeEventListener('pointerup', up);
			keepTable();
		};
		window.addEventListener('pointermove', move);
		window.addEventListener('pointerup', up);
	}

	// the panes under a 3-D view placed across the top are sized by dragging the dividers between
	// them: a weight per pane, by its key, and the main column's share of the width, remembered
	const SIZES_KEY = 'hertzforge.paneSizes';
	function rememberedSizes(): { grow: Record<string, number>; main: number | null } {
		try {
			return { grow: {}, main: null, ...JSON.parse(localStorage.getItem(SIZES_KEY) ?? '{}') };
		} catch {
			return { grow: {}, main: null };
		}
	}
	let paneGrow = $state(rememberedSizes().grow);
	let mainShare = $state(rememberedSizes().main);
	function keepSizes() {
		try {
			localStorage.setItem(SIZES_KEY, JSON.stringify({ grow: paneGrow, main: mainShare }));
		} catch {
			// kept for this session only
		}
	}
	function follow(e: PointerEvent, move: (m: PointerEvent) => void) {
		e.preventDefault();
		const up = () => {
			window.removeEventListener('pointermove', move);
			window.removeEventListener('pointerup', up);
			keepSizes();
		};
		window.addEventListener('pointermove', move);
		window.addEventListener('pointerup', up);
	}
	/** Drag the divider under a pane: it and the pane below trade height. */
	function dragPanes(e: PointerEvent) {
		const above = (e.currentTarget as HTMLElement).previousElementSibling as HTMLElement;
		const panes = [...above.parentElement!.querySelectorAll<HTMLElement>(':scope > .view[data-pane]')].filter((p) => parseFloat(getComputedStyle(p).flexGrow) > 0 && p.querySelector('.pbody'));
		const heights = panes.map((p) => p.getBoundingClientRect().height);
		const grows = panes.map((p) => parseFloat(getComputedStyle(p).flexGrow));
		const i = panes.indexOf(above);
		const start = e.clientY;
		follow(e, (m) => {
			const sized = dragDivider(heights, grows, i, m.clientY - start);
			paneGrow = { ...paneGrow, ...Object.fromEntries(panes.map((p, k) => [p.dataset.pane!, sized[k]])) };
		});
	}
	/** Drag the divider between the columns. */
	function dragColumns(e: PointerEvent) {
		const frame = (e.currentTarget as HTMLElement).closest('.svviews') as HTMLElement;
		const box = frame.getBoundingClientRect();
		follow(e, (m) => (mainShare = columnShare(m.clientX, box.left, box.width)));
	}
	/** A double click on a divider puts its panes back at their default sizes. */
	function resetPanes(e: MouseEvent) {
		const column = (e.currentTarget as HTMLElement).parentElement!;
		const keys = new Set([...column.querySelectorAll<HTMLElement>(':scope > .view[data-pane]')].map((p) => p.dataset.pane!));
		paneGrow = Object.fromEntries(Object.entries(paneGrow).filter(([k]) => !keys.has(k)));
		keepSizes();
	}
	function resetColumns() {
		mainShare = null;
		keepSizes();
	}
	/**
	 * Whether a divider goes under a pane: it is open, and so is a pane below it in its column, past
	 * any folded to their titles; neither is a summary, which keeps its own height.
	 */
	const divides = (v: View, below: View[], folded: (v: View) => boolean) => {
		const next = below.find((w) => !folded(w));
		return !folded(v) && !!next && v.view !== 'reading' && next.view !== 'reading';
	};

	// a settings form opens on what its source object holds, and follows it when the source changes
	$effect(() => a.followSource());
	$effect(() => a.followPreview());
	// the Averaging form's frames, and the Truncation form's span, are drawn on the history it is open on
	$effect(() => a.followSetting());

	// a stage that reads at a line is drawn at the frequency line of the plot beside it, which is
	// dragged or clicked to a new place
	const readsAtLine = $derived(a.shown?.views.some((v) => v.view === 'shape3d' && v.cursor === 'frequency') ?? false);

	function onKey(e: KeyboardEvent) {
		if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
			e.preventDefault();
			void a.run();
		}
	}

</script>

<svelte:window onkeydown={onKey} bind:innerWidth={screenWidth} />

<div class="analyze" style="--table-width: {replacing || tableShut || !a.onProject ? '0px' : tableWidth === TABLE_WIDTH ? `min(${TABLE_WIDTH}px, 23vw)` : `${tableWidth}px`}; --tree-width: {treeShut ? '0px' : 'min(316px, 25vw)'}">
	<aside class="side" class:away={treeShut} aria-label="The project">
		<ProjectPanel {app} onaway={() => foldTree(true)} />
		{#if !app.catalog}
			<section class="block">
				<h2 class="eyebrow">Analysis</h2>
				<p class="muted">
					{#if app.catalogError}{app.catalogError}{:else if app.analysis.isOpen}Loading the catalog.{:else}Waiting for the analysis service at <span class="mono">{app.analysis.url}</span>.{/if}
				</p>
			</section>
		{/if}
	</aside>

	{#if replacing}
		<main class="shown replacing">{@render replacing()}</main>
	{:else}
	{#if a.onProject && !tableShut}
		<aside class="actions" aria-label="What the selection can do">
			<div class="tablehead">
				<h2 class="eyebrow">Actions</h2>
				<button class="btn ghost icon sm" data-testid="action-table-away" aria-label="Put the action table away" title="Put the action table away" onclick={() => foldTable(true)}><Icon name="close" size={12} /></button>
			</div>
			<ActionTable {app} {only} />
			<div class="edge" role="separator" aria-orientation="vertical" aria-label="Width of the action table" data-testid="action-table-edge" onpointerdown={dragEdge}></div>
		</aside>
	{/if}

	<main class="shown" aria-label="What the selection shows">
		{#if treeShut || (a.onProject && tableShut)}
			<div class="chips">
				{#if treeShut}
					<button class="btn ghost sm chip" data-testid="project-tree-back" title="Bring the project tree back" onclick={() => foldTree(false)}><Icon name="chevron" size={12} /> Project</button>
				{/if}
				{#if a.onProject && tableShut}
					<button class="btn ghost sm chip" data-testid="action-table-back" title="Bring the action table back" onclick={() => foldTable(false)}><Icon name="chevron" size={12} /> Actions</button>
				{/if}
			</div>
		{/if}
		{#if a.reading}
			{@const readViews = shownForms(withoutTwice(a.reading.views), a.prefs.flat)}
			{@const top = topColumns(readViews)}
			<section class="selected" data-testid="reading-view" aria-label="The reading">
				<header>
					<h3>{textSaid(a.reading.title)}</h3>
					<p class="meta" data-testid="reading-of">{textSaid(a.reading.of || (a.shown?.title ?? ''))}</p>
					{#if twoForms(a.reading.views)}
						<div class="bar" role="toolbar" aria-label="How the reading is drawn">
							<div class="aq-seg sm" role="radiogroup" aria-label="Surface or flat">
								<button role="radio" aria-checked={!a.prefs.flat} data-testid="reading-3d" title="The surface, in 3-D" onclick={() => a.prefs.flat && a.setPref('flat', false)}>3D</button>
								<button role="radio" aria-checked={a.prefs.flat} data-testid="reading-flat" title="The same values flat, colored by level" onclick={() => !a.prefs.flat && a.setPref('flat', true)}>2D</button>
							</div>
						</div>
					{/if}
				</header>
				{#snippet readView(v: View, i: number, paned: boolean)}
					<ViewRenderer view={v} layout="strip" showTitle={!paned && (v.view === 'spectrum' || v.view === 'table' || v.view === 'scatter')} minHeight={paned ? 240 : v.view === 'spectrum' && readViews[i - 1]?.view === 'shape3d' && i + 1 < readViews.length ? 360 : 240} scope="reading" scaleToggle scaleOf={a.readingId ?? undefined} onparams={(patch) => a.rerunReading(patch)} onspan={v.view === 'spectrum' || v.view === 'waterfall' ? (k, x0, x1) => { const region = v.regions?.[k]; if (region?.drag) void a.spanOnReading(region.drag, x0, x1, region.grid); } : undefined}
						onspanmove={v.view === 'spectrum' && v.regions?.some((r) => r.drag?.live) ? (k, x0, x1) => { const drag = v.regions?.[k]?.drag; if (drag && a.reading) a.spanMovingOnReading(a.reading.views.indexOf(v), drag, x0, x1); } : undefined} onpick={v.view === 'shape3d' && v.pick ? (patch) => a.pickInReading(v.pick!, patch) : undefined} onhandle={(h, decibels) => a.pickInReading(h, { decibels })} ongizmo={(act, patch) => a.pickInReading(act, patch)}
						onedit={v.view === 'table' && v.edit ? (row, column, value) => a.editReadingCell(v.edit!, row, column, value) : undefined}
						onnested={(edit, row, column, value) => a.editReadingCell(edit, row, column, value)}
						onremove={v.view === 'table' && v.edit?.remove ? (ids) => a.removeReadingRows(v.edit!.remove!, ids) : undefined}
						onrows={v.view === 'table' && v.more ? (start, count) => a.moreRows(v.more!, start, count) : undefined}
						onrowpick={v.view === 'table' && v.select ? (id, more) => a.pickReadingRow(v.select!, id, more) : undefined} />
				{/snippet}
				{#if top}
					<!-- the 3-D view placed across the top of the plots, the tables and readings beside them, each a pane that folds to its title as a selection's panes do -->
					<div class="svviews top" data-testid="panes-top" style:--main-fr={mainShare === null ? null : `${mainShare}fr`} style:--side-fr={mainShare === null ? null : `${1 - mainShare}fr`}>
						{#each [top.main, top.side] as column, c (c)}
							<div class="tcol" class:side={c === 1}>
								{#each column as i, k (i)}
									{@const v = readViews[i]}
									{@const folded = a.folded.includes(paneKey(v))}
									<div class="view pane {v.view}" class:sized={paneGrow[paneKey(v)] !== undefined} style:--grow={paneGrow[paneKey(v)]} data-pane={paneKey(v)} data-testid="pane-{v.view}">
										<header class="phead">
											<h4>{textSaid(v.title)}</h4>
											<button class="btn ghost sm" aria-expanded={!folded} data-testid="fold-{paneKey(v)}" title={folded ? 'Show the pane' : 'Fold the pane to its title, so the others have the frame'} onclick={() => a.toggleFolded(paneKey(v))}>{folded ? 'Show' : 'Hide'}</button>
										</header>
										{#if !folded}<div class="pbody">{@render readView(v, i, true)}</div>{/if}
									</div>
									{#if divides(v, column.slice(k + 1).map((j) => readViews[j]), (w) => a.folded.includes(paneKey(w)))}
										<div class="divider" role="separator" aria-orientation="horizontal" aria-label="Height of {textSaid(v.title)}" title="Drag to size the panes; double-click for their default sizes" data-testid="divider-{paneKey(v)}" onpointerdown={dragPanes} ondblclick={resetPanes}></div>
									{/if}
								{/each}
								{#if c === 0}<div class="coledge" role="separator" aria-orientation="vertical" aria-label="Width of the columns" title="Drag to size the columns; double-click for their default sizes" data-testid="divider-columns" onpointerdown={dragColumns} ondblclick={resetColumns}></div>{/if}
							</div>
						{/each}
					</div>
				{:else}
				<div class="svviews" class:several={readViews.length > 1} class:lone={lonePlot(readViews)} style:--beside={Math.max(readViews.length - 1, 1)}>
					{#each readViews as v, i (i)}
						<div class="view {v.view}">
							{@render readView(v, i, false)}
						</div>
					{/each}
				</div>
				{/if}
			</section>
		{:else if articleModel !== null}
			<ArticleModelPage store={articleModels} name={articleModel} revision={app.project.summary} onclose={() => app.project.clearSelection()} onreport={() => { app.go('report'); void app.report.generate('article_model'); }} />
		{:else if a.shown || a.showError}
			<section class="selected" data-testid="selection-view" aria-label="What the selection shows">
				<header>
					<h3>{textSaid(a.shown?.title ?? 'Selection')}</h3>
					{#if a.shown?.note}<p class="meta" data-testid="selection-note">{a.shown.note}</p>{/if}
					{#if a.matrixRead === 'failed'}<p class="meta" role="status">The matrix could not be read, so its records are drawn.</p>{/if}
					{#if a.showError}<p class="meta error" role="alert">{a.showError}</p>{/if}
					{#if a.shown?.offers}
						{@const offers = a.shown.offers}
						<div class="bar" role="toolbar" aria-label="How the data is read">
							{#if offers.flat}
								<div class="aq-seg sm" role="radiogroup" aria-label="Stage or plot">
									{#if offers.opens_as === 'matrix_grid'}<button role="radio" aria-checked={asMatrix} disabled={a.matrixRead === 'failed'} data-testid="read-matrix" title="The matrix, a row and a column per channel: levels on the diagonal, coherence above it, phase below" onclick={() => a.drawAs('matrix')}>Matrix</button>{/if}
									<button role="radio" aria-checked={!asMatrix && !a.prefs.flat} data-testid="read-3d" title="The 3-D stage, every record at its own depth" onclick={() => a.drawAs('3d')}>3D</button>
									<button role="radio" aria-checked={!asMatrix && a.prefs.flat} data-testid="read-flat" title="The 2-D plot, every record as a curve" onclick={() => a.drawAs('flat')}>2D</button>
								</div>
							{/if}
							{#if offers.limits}
								<button class="btn ghost sm" class:on={a.prefs.limits} aria-pressed={a.prefs.limits} data-testid="read-limits" title="Shade the specification's alarm and abort limits, on the plot and on the stage" onclick={() => a.setPref('limits', !a.prefs.limits)}>Limits</button>
							{/if}
							{#if offers.complex && !asMatrix}
								<select class="field sm" aria-label="Component" data-testid="read-component" value={a.prefs.component} onchange={(e) => a.setPref('component', (e.currentTarget as HTMLSelectElement).value as typeof a.prefs.component)}>
									<option value="magnitude">Magnitude</option>
									<option value="real">Real part</option>
									<option value="imag">Imaginary part</option>
									<option value="phase">Phase</option>
								</select>
							{/if}
							{#if offers.projection}
								<button class="btn ghost sm" class:on={a.prefs.projection} aria-pressed={a.prefs.projection} data-testid="read-projection" title="Animate the other set projected onto the basis geometry, instead of both by DOF name" onclick={() => a.setPref('projection', !a.prefs.projection)}>Projection</button>
							{/if}
							{#if offers.environments.length > 1}
								<select class="field sm" aria-label="Environment" data-testid="read-environment" value={a.prefs.environment ?? offers.environments[0]} onchange={(e) => a.setPref('environment', (e.currentTarget as HTMLSelectElement).value)} title="Which environment's control channels the Control column shows, and whose transformation the view drop-down offers">
									{#each offers.environments as loop (loop)}<option value={loop}>{loop}</option>{/each}
								</select>
							{/if}
							{#if offers.table_views.length > 1}
								<select class="field sm" aria-label="Table view" data-testid="read-table-view" value={a.prefs.table_view} onchange={(e) => a.setPref('table_view', (e.currentTarget as HTMLSelectElement).value as typeof a.prefs.table_view)} title="The channels, or what the controller put over them: the response transformation, a row per controlled response over the control channels, or the reference transformation over the drives">
									{#each offers.table_views as form (form)}<option value={form}>{TABLE_VIEWS[form] ?? form}</option>{/each}
								</select>
							{/if}
							{#if offers.tones.length > 1}
								<select class="field sm" aria-label="Tone" data-testid="read-tone" value={offers.tones.includes(a.prefs.tone ?? '') ? a.prefs.tone : offers.tones[0]} onchange={(e) => a.setPref('tone', (e.currentTarget as HTMLSelectElement).value)} title="Which tone of the sweep is read">
									{#each offers.tones as tone (tone)}<option value={tone}>{tone}</option>{/each}
								</select>
							{/if}
							{#if offers.sine_readings}
								<div class="aq-seg sm" role="radiogroup" aria-label="Levels or error">
									<button role="radio" aria-checked={a.prefs.sine_reading === 'curves'} data-testid="read-sine-curves" title="The extracted levels over the tone's requirement and limits" onclick={() => a.prefs.sine_reading !== 'curves' && a.setPref('sine_reading', 'curves')}>Levels</button>
									<button role="radio" aria-checked={a.prefs.sine_reading === 'bars'} data-testid="read-sine-bars" title="Each channel's signed RMS deviation from its tone across the sweep, in dB" onclick={() => a.prefs.sine_reading !== 'bars' && a.setPref('sine_reading', 'bars')}>Level Error</button>
								</div>
							{/if}
							{#if offers.coherence_map && a.prefs.flat}
								<div class="aq-seg sm" role="radiogroup" aria-label="Curves or map">
									<button role="radio" aria-checked={a.prefs.coherence_reading === 'curves'} data-testid="read-coherence-curves" title="A curve per channel" onclick={() => a.prefs.coherence_reading !== 'curves' && a.setPref('coherence_reading', 'curves')}>Curves</button>
									<button role="radio" aria-checked={a.prefs.coherence_reading === 'map'} data-testid="read-coherence-map" title="Frequency across, a row per channel, the coherence as color from 0 to 1" onclick={() => a.prefs.coherence_reading !== 'map' && a.setPref('coherence_reading', 'map')}>Map</button>
								</div>
							{/if}
							{#if a.comparison && a.picks.length}
								<button class="btn sm" data-testid="add-matches" title="Add the picked MAC squares to the matched modes for this pair of sets; created on first use" onclick={() => void a.addMatches()}>Add Matches</button>
							{/if}
						</div>
					{/if}
					{#if app.project.selection.objects.length === 1 && app.project.summary?.objects.find((o) => o.name === app.project.selection.objects[0])?.kind === 'report'}
						<button class="btn sm" data-testid="open-report" onclick={() => { const name = app.project.selection.objects[0]; app.go('report'); void app.report.show(name); }}>Open in Report</button>
					{/if}
					<button class="btn ghost icon sm" data-testid="selection-clear" onclick={() => app.project.clearSelection()} aria-label="Clear the selection" title="Clear the selection">
						<Icon name="close" size={14} />
					</button>
				</header>
				{#if asMatrix && a.matrix}
					<div class="matrixpane" data-testid="selection-matrix">{#key a.matrix}<SpecMatrix matrix={a.matrix.held} />{/key}</div>
				{:else if asMatrix}
					<p class="meta matrixpane" role="status">Reading the matrix.</p>
				{:else if a.shown}
					{@const linked = a.shown.views.some((v) => v.view === 'matrix' && v.selects === 'shape3d')}
					{@const selfMac = a.shown.views.some((v) => v.view === 'matrix' && v.selects === 'shape3d' && v.rows.label === v.columns.label)}
					{@const offers = a.shown.offers}
					{@const shapes = !!offers?.shapes}
					<!-- the auto-MAC's stage waits for a square to be picked -->
					{@const views = withoutTwice(a.shown.views).filter((v) => !(shapes && a.shapeView === 'mac' && v.view === 'shape3d' && !a.pair))}
					{@const beside = views.filter((v) => v.view !== 'shape3d')}
					<!-- every view is a pane that fills the frame, unless it is a table, which takes its rows; stacked on a narrow frame each keeps a working height and the frame scrolls. A stacked table's row is its content's height: an auto row was left what the panes above and below did not take, which beside two plots was nothing -->
					{@const top = topColumns(views)}
					{@const isFolded = (v: View) => views.length > 1 && a.folded.includes(paneKey(v))}
					<!-- any pane of several folds to its title; a 3-D view down the left only where it is placed across the top, since the plots beside it would leave its column empty -->
					{@const folds = (v: View) => views.length > 1 && (!!top || v.view !== 'shape3d')}
					{#snippet pane(v: View, i: number)}
						{@const headed = views.length > 1 || shapes || v.view === 'matrix' || (v.view === 'shape3d' && !!(offers?.arrows || offers?.sensors || (offers?.arrow_roles.length ?? 0) > 1 || (offers?.drives.length ?? 0) > 1))}
						<div class="view pane {v.view}" class:sized={top && paneGrow[paneKey(v)] !== undefined} style:--grow={top ? paneGrow[paneKey(v)] : undefined} data-pane={paneKey(v)} data-testid="pane-{v.view}">
							{#if headed && offers}
								<!-- the pane's own header: its title and the controls that read this view; a lone view with nothing to set leaves its title to the frame -->
								<header class="phead">
									<h4>{textSaid(v.title)}</h4>
									{#if folds(v)}
										<button class="btn ghost sm" aria-expanded={!isFolded(v)} data-testid="fold-{paneKey(v)}" title={isFolded(v) ? 'Show the pane' : 'Fold the pane to its title, so the others have the frame'} onclick={() => a.toggleFolded(paneKey(v))}>{isFolded(v) ? 'Show' : 'Hide'}</button>
									{/if}
									{#if v.view === 'shape3d'}
										{#if offers.arrows}
											<button class="btn ghost sm" class:on={a.prefs.arrows} aria-pressed={a.prefs.arrows} data-testid="read-arrows" title="Mark the measurement DOFs with arrows over the stage; a force points in" onclick={() => a.setPref('arrows', !a.prefs.arrows)}>DOF Arrows</button>
										{/if}
										<!-- a table picked with its geometry always has its arrows drawn, so only the choice shows -->
										{#if offers.arrow_roles.length > 1 && (a.prefs.arrows || !offers.arrows)}
											<select class="field sm" aria-label="Arrows drawn" data-testid="read-arrow-role" value={offers.arrow_roles.includes(a.prefs.arrow_role) ? a.prefs.arrow_role : 'all'} onchange={(e) => a.setPref('arrow_role', (e.currentTarget as HTMLSelectElement).value)} title="The channels whose DOF arrows are drawn: every channel of the table, its control channels, or the channels in one role">
												{#each offers.arrow_roles as choice (choice)}
													<option value={choice}>{ARROW_CHOICES[choice] ?? choice}</option>
												{/each}
											</select>
										{/if}
										{#if offers.drives.length > 1}
											<select class="field sm" aria-label="Force at" data-testid="read-drive" value={a.prefs.drive && offers.drives.includes(a.prefs.drive) ? a.prefs.drive : offers.drives[0]} onchange={(e) => a.setPref('drive', (e.currentTarget as HTMLSelectElement).value)} title="Which of the channel table's force references the geometry is driven at">
												{#each offers.drives as dof (dof)}
													<option value={dof}>Force at {dof}</option>
												{/each}
											</select>
										{/if}
										{#if offers.sensors}
											<button class="btn ghost sm" class:on={a.prefs.sensors} aria-pressed={a.prefs.sensors} data-testid="read-sensors" title="Draw the accelerometers and force transducers the channel table names, centered on their nodes" onclick={() => a.setPref('sensors', !a.prefs.sensors)}>Sensors</button>
										{/if}
									{:else if v.view === 'matrix'}
										<div class="aq-seg sm" role="radiogroup" aria-label="Bars or grid">
											<button role="radio" aria-checked={a.prefs.bars} data-testid="read-bars" title="The MAC as 3-D bars, height and color the value" onclick={() => !a.prefs.bars && a.setPref('bars', true)}>Bars</button>
											<button role="radio" aria-checked={!a.prefs.bars} data-testid="read-grid" title="The MAC as a flat grid" onclick={() => a.prefs.bars && a.setPref('bars', false)}>Grid</button>
										</div>
									{:else if shapes && v.view === 'table' && (a.shapeView === 'values' || offers.values_dofs.length > 1)}
										{#if offers.values_dofs.length > 1}
											<select class="field sm" aria-label="Where the values are read" data-testid="read-values-dofs" value={a.prefs.values_dofs} onchange={(e) => a.setPref('values_dofs', (e.currentTarget as HTMLSelectElement).value)} title="Where the values are read: every DOF of the set, or a choice of the channel table selected with it, signs as the table writes them">
												{#each offers.values_dofs as choice (choice)}
													<option value={choice}>{VALUES_CHOICES[choice] ?? choice}</option>
												{/each}
											</select>
										{/if}
										<select class="field sm" aria-label="Form" data-testid="read-values-form" value={a.prefs.values_form} onchange={(e) => a.setPref('values_form', (e.currentTarget as HTMLSelectElement).value as typeof a.prefs.values_form)} title="The shapes at the DOFs (u = Φq), or a transformation there: the response transformation Φ⁺ (q = Φ⁺u), applied to motions, or the reference transformation Φᵀ, applied to forces and drive signals">
											<option value="shapes">Shapes Φ</option>
											<option value="response">Response transformation Φ⁺</option>
											<option value="reference">Reference transformation Φᵀ</option>
										</select>
									{/if}
								</header>
							{/if}
							{#if !isFolded(v)}
							<div class="pbody">
								<ViewRenderer
									view={v}
									layout="strip"
									showTitle={!headed && v.title !== a.shown?.title && (v.view === 'spectrum' || v.view === 'table' || v.view === 'scatter')}
									minHeight={240}
									scope="selection"
									scaleToggle
									scaleOf={scaleOf}
									selected={v.view === 'matrix' && v.selects ? a.pair : null}
									picks={v.view === 'matrix' && v.selects ? a.picks : []}
									onselect={v.view === 'matrix' && v.selects ? (cell, extend) => a.pickCell(cell, extend) : undefined}
									bars={v.view === 'matrix' && a.prefs.bars}
									mode={v.view === 'shape3d' && linked && a.pair ? a.pair.row : 0}
									overlay={v.view === 'shape3d' && v.paired ? undefined : v.view === 'shape3d' && linked && a.pair && !(selfMac && a.pair.row === a.pair.column) ? a.pair.column : null}
									onedit={v.view === 'table' && v.edit ? (row, column, value) => a.editShownCell(i, v.edit!, row, column, value) : undefined}
									onremove={v.view === 'table' && v.edit?.remove ? (ids) => a.removeShownRows(v.edit!.remove!, ids) : undefined}
									onrows={v.view === 'table' && v.more ? (start, count) => a.moreRows(v.more!, start, count) : undefined}
									onrowpick={v.view === 'table' && v.select ? (id, more) => a.pickShownRow(v.select!, id, more) : undefined}
									ongizmo={v.view === 'shape3d' && v.gizmo ? (act, patch) => a.dragOnSelection(act, patch) : undefined}
									onpick={v.view === 'shape3d' && clickDraws(v, views) ? (patch) => a.pickInShown(v.pick!, patch) : undefined}
									onparams={v.view === 'waterfall' && v.quantities ? (patch) => { if (typeof patch.quantity === 'string') a.setPref('quantity', patch.quantity); } : undefined}
									chosenColors={v.view === 'shape3d' && v.element_values?.choices && !a.reading ? a.elementColors : null}
									onelementcolor={v.view === 'shape3d' && v.element_values?.choices ? (choice) => a.colorElements(choice) : undefined}
									onelementmax={v.view === 'shape3d' && v.element_values?.choices ? (max) => a.scaleElements(max) : undefined}
									line={v.view === 'spectrum' && readsAtLine ? a.stageLine : null}
									online={v.view === 'spectrum' && readsAtLine ? (x) => a.moveLine(x) : undefined}
									regions={v.view === 'spectrum' || v.view === 'waterfall' ? a.settingRegions : null}
									onspan={v.view === 'spectrum' || v.view === 'waterfall' ? (k, x0, x1) => { const drag = (a.settingRegions ?? v.regions)?.[k]?.drag; if (drag) void a.spanOnSelection(drag, x0, x1); } : undefined}
								/>
							</div>
							{/if}
						</div>
					{/snippet}
					{#if top}
						<!-- a 3-D view placed across the top: the plots under it down the main column, the tables and readings beside them; a pane folded leaves its share to the others in its column -->
						<div class="svviews top" data-testid="panes-top" style:--main-fr={mainShare === null ? null : `${mainShare}fr`} style:--side-fr={mainShare === null ? null : `${1 - mainShare}fr`}>
							{#each [top.main, top.side] as column, c (c)}
								<div class="tcol" class:side={c === 1}>
									{#each column as i, k (i)}
										{@render pane(views[i], i)}
										{#if divides(views[i], column.slice(k + 1).map((j) => views[j]), isFolded)}
											<div class="divider" role="separator" aria-orientation="horizontal" aria-label="Height of {textSaid(views[i].title)}" title="Drag to size the panes; double-click for their default sizes" data-testid="divider-{paneKey(views[i])}" onpointerdown={dragPanes} ondblclick={resetPanes}></div>
										{/if}
									{/each}
									{#if c === 0}<div class="coledge" role="separator" aria-orientation="vertical" aria-label="Width of the columns" title="Drag to size the columns; double-click for their default sizes" data-testid="divider-columns" onpointerdown={dragColumns} ondblclick={resetColumns}></div>{/if}
								</div>
							{/each}
						</div>
					{:else}
					<div class="svviews panes" class:several={views.length > 1} class:folded={beside.length > 0 && views.some((v) => v.view === 'shape3d') && beside.every(isFolded)}
						style:--rows={Math.max(1, beside.length)}
						style:--rows-wide={beside.length ? beside.map((v) => (v.view === 'table' || isFolded(v) ? 'auto' : 'minmax(0, 1fr)')).join(' ') : 'minmax(0, 1fr)'}
						style:--rows-stacked={views.map((v) => (v.view === 'table' || isFolded(v) ? 'max-content' : v.view === 'shape3d' ? 'minmax(440px, 1fr)' : v.view === 'reading' ? (views.some((o) => o.view === 'table') && !views.some((o) => o.view === 'shape3d') ? 'max-content' : 'fit-content(360px)') : 'minmax(360px, 1fr)')).join(' ')}>
						{#each views as v, i (i)}{@render pane(v, i)}{/each}
					</div>
					{/if}
				{/if}
			</section>
		{/if}
		{#if !a.shown && !a.showError && !a.reading}
			<div class="empty">
				<div class="frame" aria-hidden="true">
					<svg viewBox="0 0 220 90" width="220" height="90">
						<path d="M10 80V10M10 80h200" stroke="var(--line-3)" fill="none" />
						<path d="M14 66c20-2 26-34 46-34h70c20 0 40 20 76 26" stroke="var(--series-reference)" stroke-dasharray="7 4" fill="none" opacity="0.6" />
						<path d="M14 70c18-4 26-30 46-36 8 2 12-4 20 0 10 6 16-10 26-2 8 6 16-4 24 0 14 4 30 18 70 26" stroke="var(--series-measured)" fill="none" stroke-width="1.6" />
					</svg>
				</div>
				<h3>Nothing Selected</h3>
				<p>
					{#if !a.onProject}Open a project or import a file, or drop it on the window. Example projects are on hertzforge.com.{:else}Select something in the project tree to see it here, or run a tool.{/if}
				</p>
			</div>
		{/if}
	</main>
	{/if}
</div>

<style>
	.matrixpane {
		min-height: 0;
		padding: var(--sp-3);
		overflow: auto;
	}
	.actions {
		position: relative;
		display: flex;
		flex-direction: column;
		min-height: 0;
		min-width: 0;
		border-right: 1px solid var(--line-1);
	}
	.tablehead {
		display: flex;
		align-items: center;
		justify-content: space-between;
		padding: var(--sp-2) var(--sp-3);
		background: var(--bg-1);
		border-bottom: 1px solid var(--line-1);
	}
	.edge {
		position: absolute;
		top: 0;
		right: -3px;
		bottom: 0;
		z-index: 3;
		width: 6px;
		cursor: col-resize;
	}
	.edge:hover {
		background: var(--blue-line);
	}
	.chips {
		position: sticky;
		top: 0;
		z-index: 4;
		align-self: flex-start;
		display: flex;
		gap: var(--sp-2);
		margin-bottom: var(--sp-2);
	}
	/* the page scrolls under them */
	.chips .chip {
		background: var(--bg-1);
	}
	.analyze {
		display: grid;
		grid-template-columns: var(--tree-width) var(--table-width) minmax(0, 1fr);
		height: 100%;
		min-height: 0;
	}

	/* put away, the tree keeps its place in the grid and its state (a picked record, an open
	   grid) and takes no room */
	.side.away {
		visibility: hidden;
		overflow: hidden;
	}

	.side {
		display: flex;
		flex-direction: column;
		gap: 0;
		min-height: 0;
		overflow-y: auto;
		background: var(--bg-1);
		border-right: 1px solid var(--line-1);
	}

	.block {
		padding: var(--sp-4);
		border-bottom: 1px solid var(--line-1);
	}

	.block h2.eyebrow {
		margin-bottom: var(--sp-2);
	}

	.muted {
		color: var(--text-3);
		font-size: var(--text-sm);
	}

	.small {
		margin-top: var(--sp-2);
		font-size: var(--text-xs);
	}

	.error {
		margin-top: var(--sp-2);
		padding: 6px 8px;
		font-size: var(--text-xs);
		color: var(--amber-2);
		background: var(--amber-weak);
		border-left: 2px solid var(--amber-2);
		border-radius: var(--radius-sm);
	}

	.shown {
		/* its own column with the table put away too, when nothing sits in the table's */
		grid-column: 3;
		display: flex;
		flex-direction: column;
		min-height: 0;
		min-width: 0;
		overflow-y: auto;
		padding: var(--sp-4) var(--sp-5) var(--sp-6);
	}

	.empty {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		max-width: 460px;
		margin: 8vh 0 0 4vw;
		min-width: 0;
	}

	.frame svg {
		display: block;
		max-width: 100%;
	}

	.frame {
		max-width: 100%;
		margin-bottom: var(--sp-4);
		padding: var(--sp-3);
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
	}

	.empty h3 {
		font-size: var(--text-xl);
		font-weight: var(--weight-strong);
	}

	.empty p {
		margin-top: 6px;
		color: var(--text-2);
	}

	/* the selection's views: what the tree's selection shows, filling the width. Several share rows two
	   abreast. A 3-D view stands apart
	   from the rest: on a wide frame it takes the
	   left three fifths with the other views stacked beside it, on a narrow one a row of its own. */
	.selected {
		display: flex;
		flex: 1;
		flex-direction: column;
		min-height: 0;
		margin-bottom: var(--sp-4);
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
		container-type: size;
	}

	.selected header {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-3);
		padding: var(--sp-3) var(--sp-3) var(--sp-2) var(--sp-4);
		border-bottom: 1px solid var(--line-1);
	}

	.selected h3 {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
		/* a long name wraps rather than push what reads the plot out of a narrow pane */
		overflow-wrap: anywhere;
	}

	/* a note says what the plot is read with, such as the averaging's line spacing: it wraps in a
	   narrow pane instead of losing its end */
	.selected header .meta {
		flex: 1 1 180px;
		min-width: min(180px, 100%);
		white-space: normal;
	}

	.selected header .error {
		color: var(--amber-2);
	}

	.selected header .bar {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
	}

	.selected header .btn.on {
		color: var(--text-1);
		background: var(--bg-3);
	}

	.field.sm {
		padding: 2px 6px;
		font-size: var(--text-xs);
	}

	/* a field is as wide as its row everywhere else; here it sits beside the toggles */
	.selected header .bar .field {
		width: auto;
	}

	.svviews {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: var(--sp-3);
		padding: var(--sp-3);
		min-height: 0;
	}

	.svviews.several {
		grid-template-columns: repeat(auto-fit, minmax(min(100%, 440px), 1fr));
	}

	.svviews.several .view.shape3d {
		grid-column: 1 / -1;
	}

	/* a reading's views each take their own height and the reading scrolls: auto rows in a frame of
	   fixed height shrank every table to a sliver, and its rows ran over the next table's */
	.svviews.several:not(.panes) {
		grid-auto-rows: max-content;
		overflow-y: auto;
	}

	.svviews.several:not(.panes) .view.shape3d {
		min-height: 440px;
	}

	/* a reading's plot is as tall as its title, its scale buttons and its legend need: held to a
	   plot's 340px, the tiles after it lay over the curves' names */
	.svviews.several:not(.panes) .view.spectrum {
		height: auto;
		min-height: 340px;
	}

	/* its height is its content's, so the legend's share of it is given in rows */
	.svviews.several:not(.panes) .view.spectrum :global(.legend:not(.whole)) {
		max-height: 7.5rem;
	}

	/* the plot under the 3-D view is given a taller plot than one in a column keeps (minHeight 360),
	   so its box takes the height of what it holds: at a plot's 340px its plot and title ran 56px
	   over the reading under it, and covered the titles of its boxes */
	.svviews.several:not(.panes) .view.shape3d + .view.spectrum:has(+ .view) {
		height: auto;
	}

	@container (min-width: 900px) {
		.svviews.several:has(.view.shape3d) {
			grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
			grid-auto-rows: minmax(0, auto);
		}

		.svviews.several .view.shape3d {
			grid-column: 1;
			grid-row: 1 / span 2;
			min-height: 520px;
		}

		/* an operation's views beside its 3-D view: each at its own height down the right, the 3-D view down the left beside all of them. Two rows shared between three tables laid them over each other */
		.svviews.several:not(.panes):has(.view.shape3d) {
			grid-auto-rows: max-content;
		}

		.svviews.several:not(.panes) .view.shape3d {
			grid-row: 1 / span var(--beside, 2);
			min-height: 520px;
		}

		/* a plot the 3-D view was read from, with tables after it (the singular values under the sensors they placed): under the 3-D view at its width, where there is room to read it and drag on it, the tables down the right. In the narrow column it was a third legend */
		.svviews.several:not(.panes) .view.shape3d:has(+ .view.spectrum + .view) {
			grid-row: 1;
			/* a set height: left to its content, the canvas keeps whatever height it was last drawn at */
			height: 540px;
		}

		.svviews.several:not(.panes) .view.shape3d + .view.spectrum:has(+ .view) {
			grid-column: 1;
			grid-row: 2;
		}

		/* the table after the plot runs down the right beside both, so its length does not stretch the 3-D view and push the plot off the screen; what follows it takes the whole width under them */
		.svviews.several:not(.panes) .view.shape3d + .view.spectrum + .view {
			grid-column: 2;
			grid-row: 1 / span 2;
		}

		.svviews.several:not(.panes) .view.shape3d + .view.spectrum + .view ~ .view {
			grid-column: 1 / -1;
		}

		/* the panes share the frame's height instead of growing past it: the 3-D pane down the left, the rest in rows beside it; without one, the rows share the height */
		.svviews.panes.several:has(.view.shape3d) {
			grid-template-rows: var(--rows-wide);
			overflow: hidden;
		}

		.svviews.panes.several:not(:has(.view.shape3d)) {
			grid-template-rows: none;
			grid-auto-rows: minmax(0, 1fr);
			overflow: hidden;
		}

		.svviews.panes.several .view.shape3d {
			grid-row: 1 / span var(--rows);
		}
	}

	/* every table folded to its title: the 3-D view takes the frame's width, the titles a row each under it */
	.svviews.panes.several.folded,
	.svviews.panes.several.folded:has(.view.shape3d) {
		grid-template-columns: minmax(0, 1fr);
		grid-template-rows: minmax(440px, 1fr);
		grid-auto-rows: auto;
	}

	.svviews.panes.several.folded .view.shape3d {
		grid-column: 1;
		grid-row: 1;
	}

	/* a pane's track sizes it: a 3-D view or a matrix fills what the frame gives, a table takes its rows */
	.svviews.panes {
		grid-template-rows: var(--rows-stacked);
		align-content: stretch;
		overflow-y: auto;
	}

	.svviews.panes .view,
	.svviews.panes .view.shape3d,
	.svviews.panes .view.matrix,
	.svviews.panes .view.table,
	.svviews.panes .view.spectrum,
	.svviews.panes .view.scatter,
	.svviews.panes .view.waterfall {
		height: auto;
		min-height: 0;
	}

	/* a 3-D view placed across the top (`place: 'top'`), on a narrow frame: every pane stacked at a
	   working height, the frame scrolling; a pane folded to its title keeps only its title's height.
	   Each column is its content's height: auto rows in the frame's fixed height were squeezed to
	   fit it, and the column under ran over the one above */
	.svviews.top {
		grid-template-columns: minmax(0, 1fr);
		grid-auto-rows: max-content;
		overflow-y: auto;
	}

	.tcol {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-height: 0;
		position: relative;
	}

	/* the dividers sit in the gaps between the panes and between the columns, and only where the
	   panes share the frame's height (the wide layout); stacked, each pane keeps its own height */
	.divider {
		position: relative;
		flex: none;
		height: 0;
		margin-top: calc(-1 * var(--sp-3));
		display: none;
	}

	.divider::before,
	.coledge {
		content: '';
		position: absolute;
		z-index: 3;
	}

	.divider::before {
		left: 0;
		right: 0;
		top: calc(var(--sp-3) / 2 - 4px);
		height: 8px;
		cursor: row-resize;
	}

	.coledge {
		top: 0;
		bottom: 0;
		right: calc(-1 * var(--sp-3) / 2 - 4px);
		width: 8px;
		cursor: col-resize;
		display: none;
	}

	.divider:hover::before,
	.coledge:hover {
		background: var(--blue-line);
	}

	.svviews.top .tcol > .view {
		flex: none;
		height: auto;
		min-height: 0;
	}

	.svviews.top .tcol > .view.shape3d:has(.pbody) {
		height: 440px;
	}

	.svviews.top .tcol > .view:is(.spectrum, .waterfall):has(.pbody) {
		height: 360px;
	}

	@container (min-width: 900px) {
		/* the 3-D view and the plots under it share the main column's height, the 3-D view the
		   larger share; the table beside them takes what the summary leaves and scrolls inside it */
		.svviews.top {
			grid-template-columns: minmax(0, var(--main-fr, 3fr)) minmax(0, var(--side-fr, 2fr));
			grid-template-rows: minmax(0, 1fr);
			overflow: hidden;
		}

		.divider,
		.coledge {
			display: block;
		}

		.svviews.top .tcol > .view:has(.pbody),
		.svviews.top .tcol > .view.shape3d:has(.pbody),
		.svviews.top .tcol > .view:is(.spectrum, .waterfall):has(.pbody) {
			flex: 2 1 0;
			height: auto;
		}

		.svviews.top .tcol > .view.shape3d:has(.pbody) {
			flex-grow: 3;
		}

		.svviews.top .tcol.side > .view.table:has(.pbody) {
			flex: 1 1 auto;
		}

		.svviews.top .tcol.side > .view.reading:has(.pbody) {
			flex: none;
		}

		/* a pane sized by its divider: its weight of the column's height */
		.svviews.top .tcol > .view.pane.sized:has(.pbody) {
			flex: var(--grow) 1 0px;
		}
	}

	/* a table pane scrolls inside itself once it is taller than the frame, instead of growing past it */
	.pane.table :global(.scroll) {
		max-height: calc(100cqh - 150px);
	}

	.chip {
		display: inline-flex;
		gap: 4px;
		align-items: center;
		border: 1px dashed var(--line-2);
	}

	.chip :global(svg) {
		transform: rotate(180deg);
	}

	.svviews {
		flex: 1;
		min-height: 0;
		align-content: start;
	}

	.view {
		display: flex;
		flex-direction: column;
		min-height: 0;
	}

	/* the view fills what its pane leaves; a basis of auto keeps a pane with no set height at its content's */
	.pbody {
		display: grid;
		/* no wider than the pane, so a wide table scrolls sideways inside it instead of being cut off */
		grid-template-columns: minmax(0, 1fr);
		flex: 1 1 auto;
		min-height: 0;
	}

	.pane {
		overflow: hidden;
		background: var(--bg-0);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}

	.phead {
		display: flex;
		flex: none;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-2) var(--sp-3);
		border-bottom: 1px solid var(--line-1);
	}

	.phead h4 {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	/* a choice in the header is as wide as its words, so the title keeps its room */
	.phead select.field {
		flex: none;
		width: auto;
	}

	.phead .btn.on {
		color: var(--text-1);
		background: var(--bg-3);
	}

	.selected .view.spectrum {
		height: 340px;
	}

	.selected .view.matrix {
		height: 420px;
	}

	.meta {
		font-size: var(--text-xs);
		color: var(--text-3);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.view.spectrum {
		height: 340px;
	}

	/* a reading's one plot fills its frame: the height a plot keeps in a column of them squeezed a
	   lone CMIF into the top of an empty frame. A lone table still takes its rows */
	.svviews.lone:not(.panes) {
		grid-template-rows: minmax(0, 1fr);
	}

	.svviews.lone:not(.panes) .view {
		height: auto;
		min-height: 240px;
	}

	/* the 3-D views grow with the window; a plot keeps its height, which suits a column of them */
	.view.waterfall {
		height: clamp(480px, 64vh, 960px);
	}

	.view.shape3d {
		height: clamp(440px, 64vh, 960px);
	}

	.view.matrix {
		height: 420px;
	}

	/* a square plot: as tall as the narrow column beside a 3-D view is wide */
	.view.scatter {
		height: 480px;
	}
</style>
