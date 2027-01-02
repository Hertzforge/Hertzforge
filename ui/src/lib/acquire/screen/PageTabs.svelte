<script lang="ts">
	/**
	 * The page tabs under the plots, as a spreadsheet's sheets: one tab a page (double-click to
	 * rename), `+` for a new page, and at the right `+ Plot`, Arrange Evenly and the page's menu
	 * (rename, remove, grid, update rate, linked time axes, a window of its own for another monitor).
	 * On a screen whose pages are whole views, `+` offers their kinds, and what arranges plots is absent.
	 */
	import AddPlotMenu from '../plots/AddPlotMenu.svelte';
	import { GRID_SIZES, RATES } from './layout';
	import MenuItem from './MenuItem.svelte';
	import Popover from './Popover.svelte';
	import type { ViewPagesHost } from './dock';
	import type { ScreenState } from './screen.svelte';

	interface Props {
		screen: ScreenState | ViewPagesHost;
		/** Open a page in a window of its own; false when the browser refused to open it. */
		onpopout?: (pageId: string) => boolean;
	}
	let { screen, onpopout }: Props = $props();

	const page = $derived(screen.page);
	/** The screen whose pages hold plots, or null. */
	const plots = $derived('hooks' in screen ? screen : null);
	const kinds = $derived('pageKinds' in screen ? screen.pageKinds : null);
	const hasTime = $derived(!!plots?.hooks.types.some((t) => t.time));
	let nameText = $state('');
	let nameInput = $state<HTMLInputElement | null>(null);
	let addBtn = $state<HTMLElement | null>(null);
	let newBtn = $state<HTMLElement | null>(null);
	let choosing = $state(false);
	let menuBtn = $state<HTMLElement | null>(null);
	let adding = $state(false);
	let menuOpen = $state(false);
	let blocked = $state(false);
	let tablist = $state<HTMLElement | null>(null);

	function startRename(id: string) {
		const p = screen.pages.find((x) => x.id === id);
		if (!p) return;
		screen.selectPage(id);
		nameText = p.name;
		screen.renaming = id;
		queueMicrotask(() => nameInput?.select());
	}

	function commitRename() {
		const id = screen.renaming;
		if (!id) return;
		if (screen.renamePage(id, nameText)) screen.renaming = null;
	}

	function onNameKey(e: KeyboardEvent) {
		if (e.key === 'Enter') {
			e.preventDefault();
			commitRename();
			focusTab(page.id);
		} else if (e.key === 'Escape') {
			e.preventDefault();
			screen.renaming = null;
			focusTab(page.id);
		}
	}

	function focusTab(id: string) {
		queueMicrotask(() => tablist?.querySelector<HTMLElement>(`[data-page="${id}"]`)?.focus());
	}

	// The window turns pages by itself, to System ID and back: the tab of the page on show stays in sight.
	$effect(() => {
		tablist?.querySelector(`[data-page="${page.id}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
	});

	function addPage() {
		if (kinds) {
			choosing = !choosing;
			return;
		}
		const id = plots?.addPage();
		if (id) startRename(id);
	}

	function onTabKey(e: KeyboardEvent) {
		const ids = screen.pages.map((p) => p.id);
		const i = ids.indexOf(page.id);
		let next = -1;
		if (e.key === 'ArrowRight') next = (i + 1) % ids.length;
		else if (e.key === 'ArrowLeft') next = (i - 1 + ids.length) % ids.length;
		else if (e.key === 'Home') next = 0;
		else if (e.key === 'End') next = ids.length - 1;
		else if (e.key === 'F2') {
			e.preventDefault();
			startRename(page.id);
			return;
		}
		if (next < 0) return;
		e.preventDefault();
		screen.selectPage(ids[next]);
		focusTab(ids[next]);
	}

	function popout() {
		menuOpen = false;
		blocked = onpopout ? !onpopout(page.id) : false;
	}

	function closeMenu() {
		menuOpen = false;
	}

	/** The cells a dragged plot lands on, by how many there are across the page and down it. */
	const STEP_WORDS: Record<(typeof GRID_SIZES)[number], string> = { 6: 'Coarse (1/6 of the page)', 12: 'Medium (1/12 of the page)', 24: 'Fine (1/24 of the page)' };
</script>

<div class="tabs" role="toolbar" aria-label="Pages" data-testid="page-bar">
	<div class="sheets" role="tablist" aria-label="Pages" data-testid="page-tabs" bind:this={tablist}>
		{#each screen.pages as p (p.id)}
			{#if screen.renaming === p.id}
				<input class="field name" aria-label="Page name" data-testid="page-name" bind:this={nameInput} bind:value={nameText} maxlength="40" onkeydown={onNameKey} onblur={commitRename} />
			{:else}
				<button
					role="tab"
					class="sheet"
					aria-selected={p.id === page.id}
					tabindex={p.id === page.id ? 0 : -1}
					data-page={p.id}
					data-testid="page-tab-{p.id}"
					title="Double-click to rename"
					onclick={() => screen.selectPage(p.id)}
					ondblclick={() => startRename(p.id)}
					onkeydown={onTabKey}>{p.name}</button
				>
			{/if}
		{/each}
		<button class="btn ghost icon sm" bind:this={newBtn} data-testid="page-add" aria-haspopup={kinds ? 'menu' : undefined} aria-expanded={kinds ? choosing : undefined} aria-label="Add a page" title={screen.canAddPage ? 'Add a page' : 'At most 12 pages.'} disabled={!screen.canAddPage} onclick={addPage}>
			<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M2 6h8M6 2v8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>
		</button>
	</div>

	{#if screen.error}
		<p class="note" role="alert" data-testid="display-error">{screen.error}</p>
	{:else if blocked}
		<p class="note" role="alert">The browser did not open the window. Allow pop-up windows for this page, then try again.</p>
	{/if}

	{#if 'notice' in screen && screen.notice}
		<div class="lost">
			<p role="status" data-testid="layout-notice">{screen.notice}</p>
			<button class="btn ghost sm" data-testid="layout-notice-dismiss" onclick={() => (screen.notice = null)}>Dismiss</button>
		</div>
	{/if}

	<div class="tools">
		{#if plots}
			<button class="btn ghost sm" bind:this={addBtn} data-testid="plot-add" aria-haspopup="menu" aria-expanded={adding} disabled={!plots.canAddPlot} title={plots.canAddPlot ? 'Add a plot to this page' : 'This page is full.'} onclick={() => (adding = !adding)}>
				<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M2 6h8M6 2v8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>
				Plot
			</button>
			<button class="btn ghost sm" data-testid="page-arrange" disabled={plots.page.panels.length === 0} title="Tile this page's plots evenly, stacked in rows first. Drag a plot by its title to move it, or by its corner to resize it." onclick={() => plots.arrangeEvenly()}>
				<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><rect x="1.5" y="1.5" width="4.6" height="4.6" rx="0.8" fill="none" stroke="currentColor" stroke-width="1.3" /><rect x="7.9" y="1.5" width="4.6" height="4.6" rx="0.8" fill="none" stroke="currentColor" stroke-width="1.3" /><rect x="1.5" y="7.9" width="4.6" height="4.6" rx="0.8" fill="none" stroke="currentColor" stroke-width="1.3" /><rect x="7.9" y="7.9" width="4.6" height="4.6" rx="0.8" fill="none" stroke="currentColor" stroke-width="1.3" /></svg>
				Arrange Evenly
			</button>
		{/if}
		<button class="btn ghost icon sm" bind:this={menuBtn} data-testid="page-menu" aria-haspopup="menu" aria-expanded={menuOpen} aria-label="Page menu" title="Page menu" onclick={() => (menuOpen ? closeMenu() : (menuOpen = true))}>
			<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><g fill="currentColor"><circle cx="3" cy="7" r="1.3" /><circle cx="7" cy="7" r="1.3" /><circle cx="11" cy="7" r="1.3" /></g></svg>
		</button>
	</div>
</div>

{#if choosing && kinds}
	<Popover anchor={newBtn} label="Add a page" menu up testid="page-add-pop" onclose={() => (choosing = false)}>
		{#each kinds as k (k.id)}
			<MenuItem label={k.words} testid="page-add-{k.id}" onclick={() => ((choosing = false), screen.addPage(k.id))} />
		{/each}
	</Popover>
{/if}

{#if adding && plots}
	<Popover anchor={addBtn} label="Add a plot" align="end" up testid="plot-add-pop" onclose={() => (adding = false)}>
		<AddPlotMenu
			types={plots.hooks.types}
			onpick={(t) => {
				adding = false;
				plots.addPlot(t);
			}}
			onclose={() => (adding = false)}
		/>
	</Popover>
{/if}

{#if menuOpen}
	<Popover anchor={menuBtn} label="Page menu" menu align="end" up testid="page-menu-pop" onclose={closeMenu}>
			<MenuItem label="Rename" keys="F2" testid="page-rename" onclick={() => (closeMenu(), startRename(page.id))} />
			<MenuItem label="Move Left" disabled={screen.pages[0]?.id === page.id} onclick={() => screen.movePage(page.id, -1)} />
			<MenuItem label="Move Right" disabled={screen.pages[screen.pages.length - 1]?.id === page.id} onclick={() => screen.movePage(page.id, 1)} />
			<MenuItem label="Remove Page" danger testid="page-remove" disabled={!screen.canRemovePage} reason={screen.pages.length > 1 ? 'This page stays.' : 'The last page stays.'} onclick={() => (closeMenu(), screen.removePage(page.id))} />
			{#if plots}
				<hr class="ws-sep" />
				<div class="ws-mh">Arrange Plots</div>
				<MenuItem label="Stacked in One Column" testid="page-arrange-column" disabled={plots.page.panels.length < 2 || plots.page.panels.length > plots.page.rows} onclick={() => plots.arrangeIn('column')} />
				<MenuItem label="Side by Side in One Row" testid="page-arrange-row" disabled={plots.page.panels.length < 2 || plots.page.panels.length > plots.page.cols} onclick={() => plots.arrangeIn('row')} />
				<hr class="ws-sep" />
				<div class="ws-mh">Drag and Resize Steps</div>
				{#each GRID_SIZES as n (n)}
					<MenuItem kind="radio" label={STEP_WORDS[n]} checked={plots.page.cols === n && plots.page.rows === n} testid="page-grid-{n}" onclick={() => plots.setGrid(n)} />
				{/each}
			{/if}
			<hr class="ws-sep" />
			<div class="ws-mh">Updates</div>
			{#each RATES as r (r)}
				<MenuItem kind="radio" label="{r} per s" checked={screen.layout.rate === r} testid="page-rate-{r}" onclick={() => screen.setRate(r)} />
			{/each}
			{#if plots && hasTime}
				<hr class="ws-sep" />
				<MenuItem kind="check" label="Link Time Axes" checked={plots.page.linkTime} testid="page-link-time" onclick={() => plots.setLinkTime(!plots.page.linkTime)} />
			{/if}
			{#if onpopout}
				<hr class="ws-sep" />
				<MenuItem label="Open in a New Window" testid="page-popout" onclick={popout} />
			{/if}
	</Popover>
{/if}

<style>
	.tabs {
		display: flex;
		align-items: center;
		gap: var(--sp-3);
		min-height: 30px;
		padding: 2px 0 0;
	}

	/* a line of its own over the tabs, so no tab leaves the bar for it */
	.tabs:has(> .lost) {
		flex-wrap: wrap;
		row-gap: 2px;
	}

	.lost {
		display: flex;
		flex: 0 0 100%;
		order: -1;
		align-items: center;
		gap: var(--sp-3);
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.lost p {
		margin: 0;
	}

	.sheets {
		display: flex;
		flex: 1;
		align-items: center;
		gap: 2px;
		min-width: 0;
		overflow-x: auto;
		scrollbar-width: none;
	}

	.sheet {
		position: relative;
		flex: none;
		height: 26px;
		max-width: 22ch;
		padding: 0 12px;
		overflow: hidden;
		font-size: var(--text-sm);
		color: var(--text-3);
		text-overflow: ellipsis;
		white-space: nowrap;
		background: transparent;
		border: 1px solid transparent;
		border-radius: 0 0 var(--radius-md) var(--radius-md);
	}

	.sheet:hover {
		color: var(--text-1);
		background: var(--bg-2);
	}

	/* The page on show: raised to the plots above it, its name bold and underlined. */
	.sheet[aria-selected='true'] {
		font-weight: var(--weight-strong);
		color: var(--text-1);
		background: var(--bg-1);
		border-color: var(--line-1);
		border-top-color: transparent;
	}

	.sheet[aria-selected='true']::after {
		content: '';
		position: absolute;
		left: 10px;
		right: 10px;
		bottom: 3px;
		height: 2px;
		background: var(--blue-2);
		border-radius: 1px;
	}

	.name {
		flex: none;
		width: 16ch;
		height: 26px;
	}

	.tools {
		display: flex;
		flex: none;
		align-items: center;
		gap: 2px;
	}

	.note {
		flex: none;
		max-width: 40%;
		overflow: hidden;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		color: var(--amber-1);
		text-overflow: ellipsis;
		white-space: nowrap;
	}
</style>
