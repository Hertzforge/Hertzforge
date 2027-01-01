<script lang="ts">
	/**
	 * The matrix grid page: a window of up to 8 controls drawn as an 8 by 8 grid (spectra on the
	 * diagonal, coherence above, phase below, or the cross-spectrum magnitude), the window scrolled
	 * through the run's controls with pinned controls kept in place by name, and any cell opened
	 * full size with the single-output plot's tools. With the cross terms off, every control's
	 * autospectrum is a tile of its own, up to `TILE_MAX` on the page at once.
	 */
	import { counted } from '$lib/viz/format';
	import Icon from '$lib/shell/Icon.svelte';
	import { escapeRestores } from '$lib/shell/enlarge';
	import type { MimoPageSpec } from '$lib/acquire/display/mimoLayout';
	import type { SdmView, SpectrumView } from '$lib/protocol/types';
	import MatrixGrid from '$lib/viz/MatrixGrid.svelte';
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import { cellKind, CELL_WORDS, steppedCellView, gridGeometry, maxOffset, scrollWindow, shownWindow, tileGeometry, togglePin, windowControls, type GridWindowSpec, type OffDiagonal } from '$lib/viz/matrixGrid';
	import { bandedView, bandWidth, bandWidths, hasBands, LINES_ALPHA, widthName } from '$lib/viz/bandView';
	import { runLook } from '$lib/viz/runLook';
	import type { MimoViewsState } from './mimoViews.svelte';
	import { gridSettings, plotId } from './pages';

	interface Props {
		views: MimoViewsState;
		page: MimoPageSpec;
	}
	let { views, page }: Props = $props();

	const s = $derived(gridSettings(page));
	const labels = $derived(views.labels);
	const shown = $derived(shownWindow(s.window, s.off));
	const win = $derived(windowControls(labels, shown));
	const names = $derived(win.map((i) => labels[i]));
	const pinnedFlags = $derived(names.map((n) => s.window.pinned.includes(n)));
	const free = $derived(win.filter((i) => !s.window.pinned.includes(labels[i])));
	const sdm = $derived((views.plotData(plotId(page, 'sdm'))?.views[0] as SdmView | undefined) ?? null);
	const spectra = $derived(win.map((i) => (views.plotData(plotId(page, `psd:${i}`))?.views[0] as SpectrumView | undefined) ?? null));
	const unit = $derived(sdm?.unit ?? 'g²/Hz');
	const bandable = $derived(spectra.some((v) => v && hasBands(v)));
	// every control's spectrum is on the same widths: the first one with bands says which
	const firstBanded = $derived(spectra.find((v): v is SpectrumView => !!v && hasBands(v)) ?? null);
	const widths = $derived(firstBanded ? bandWidths(firstBanded) : []);
	const width = $derived(firstBanded ? bandWidth(firstBanded, s.perOctave) : null);
	const openView = $derived.by(() => {
		const v = s.open ? (views.plotData(plotId(page, 'open'))?.views[0] as SpectrumView | undefined) : undefined;
		if (!v || !s.open) return null;
		// on octave bands when asked, the lines translucent behind (`bandView.ts`)
		const drawn = s.spacing === 'bands' ? bandedView(v, s.perOctave) : { view: v, lines: 0 };
		const run = runLook(steppedCellView(drawn.view, s.open.kind));
		const n = run.view.series.length;
		return { ...run, styles: run.styles.map((st, k) => (k >= n - drawn.lines ? { ...st, alpha: LINES_ALPHA } : st)) };
	});
	const openTitle = $derived(
		s.open ? `${CELL_WORDS[s.open.kind]}: ${s.open.row === s.open.col ? labels[s.open.row] : `${labels[s.open.row]} with ${labels[s.open.col]}`}` : ''
	);
	let selected = $state<{ r: number; c: number } | null>(null);
	let pinChoice = $state('');

	let box = $state<HTMLDivElement | null>(null);
	let full = $state<HTMLDivElement | null>(null);

	function setWindow(w: GridWindowSpec) {
		views.patch(page.id, { window: w });
	}

	function scroll(by: number) {
		setWindow({ ...s.window, offset: scrollWindow(labels, shown, by * Math.max(1, free.length)).offset });
	}

	function pin(name: string) {
		if (name) setWindow({ ...s.window, pinned: togglePin(shown, name).pinned });
	}

	function setOff(off: OffDiagonal) {
		selected = null;
		views.patch(page.id, { off, open: null });
	}

	function open(r: number, c: number) {
		views.patch(page.id, { open: { row: win[r], col: win[c], kind: cellKind(r, c, s.off) } });
	}

	function setWidth(perOctave: number) {
		views.patch(page.id, { perOctave });
	}

	function setSpacing(spacing: 'lines' | 'bands') {
		views.patch(page.id, { spacing });
	}

	function close() {
		views.patch(page.id, { open: null });
	}

	/** The way back takes the focus as a cell fills the page, and the grid has it again after. */
	function keep(node: HTMLElement) {
		node.querySelector<HTMLElement>('[data-first]')?.focus({ preventScroll: true });
		return {
			destroy() {
				const now = document.activeElement;
				if (!now || now === document.body || node.contains(now)) box?.querySelector<HTMLElement>('canvas')?.focus({ preventScroll: true });
			}
		};
	}

	// The cells' width, so the service decimates to what is drawn.
	$effect(() => {
		if (!box) return;
		const el = box;
		const n = Math.max(1, win.length);
		const measure = () => {
			const g =
				s.off === 'none'
					? tileGeometry(el.clientWidth - 16, el.clientHeight - 70, n, { left: 4, top: 0, bottom: 30 })
					: gridGeometry(el.clientWidth - 16, el.clientHeight - 70, n, { left: 96, top: 26, bottom: 30 });
			views.setWidth(page.id, 'cell', Math.max(64, g.cell));
		};
		const obs = new ResizeObserver(measure);
		obs.observe(el);
		measure();
		return () => obs.disconnect();
	});

	$effect(() => {
		if (!full) return;
		const el = full;
		const obs = new ResizeObserver(() => views.setWidth(page.id, 'full', el.clientWidth - 80));
		obs.observe(el);
		return () => obs.disconnect();
	});

	const first = $derived(free.length ? free[0] + 1 : 0);
	const last = $derived(free.length ? free[free.length - 1] + 1 : 0);
</script>

<div class="gridpage" data-testid="mimo-grid-page">
	<div class="tools" role="toolbar" aria-label="Matrix grid">
		<div class="group">
			<button class="btn ghost icon sm" aria-label="Previous controls" title="Previous controls (Page Up)" disabled={s.window.offset <= 0} onclick={() => scroll(-1)}>
				<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M7.5 2.5L4 6l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
			</button>
			<span class="num where" data-testid="grid-window">
				{#if labels.length}
					{labels.length <= shown.size ? `All ${counted(labels.length, 'control')}` : `Controls ${first} to ${last} of ${labels.length}`}
				{:else}
					No controls yet
				{/if}
			</span>
			<button class="btn ghost icon sm" aria-label="Next controls" title="Next controls (Page Down)" disabled={s.window.offset >= maxOffset(labels, shown)} onclick={() => scroll(1)}>
				<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M4.5 2.5L8 6l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
			</button>
		</div>

		<label class="group">
			<span class="eyebrow">Pin</span>
			<select class="field" data-testid="grid-pin" bind:value={pinChoice} onchange={() => ((pin(pinChoice), (pinChoice = '')))} disabled={!labels.length}>
				<option value="">Keep a control in view</option>
				{#each labels as l (l)}<option value={l} disabled={s.window.pinned.length >= shown.size && !s.window.pinned.includes(l)}>{s.window.pinned.includes(l) ? `${l} (pinned)` : l}</option>{/each}
			</select>
		</label>
		{#if s.window.pinned.length}
			<div class="pins" aria-label="Pinned controls">
				{#each s.window.pinned as p (p)}
					<button class="chip" title="Unpin {p}" onclick={() => pin(p)}>
						{p}
						<svg viewBox="0 0 10 10" width="9" height="9" aria-hidden="true"><path d="M2 2l6 6M8 2L2 8" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" /></svg>
					</button>
				{/each}
			</div>
		{/if}

		<div class="aq-seg sm" role="radiogroup" aria-label="Off the diagonal">
			<button role="radio" aria-checked={s.off === 'coh_phase'} data-testid="grid-coh" onclick={() => setOff('coh_phase')}>Coherence and Phase</button>
			<button role="radio" aria-checked={s.off === 'csd'} data-testid="grid-csd" onclick={() => setOff('csd')}>Cross Spectrum</button>
			<button role="radio" aria-checked={s.off === 'none'} data-testid="grid-asd" title="Each control's autospectrum as a tile of its own, the cross terms left out" onclick={() => setOff('none')}>ASDs Only</button>
		</div>
		{#if bandable}
			<div class="aq-seg sm" role="radiogroup" aria-label="Spectra drawn on">
				<button role="radio" aria-checked={s.spacing === 'lines'} data-testid="grid-lines" title="Each spectral line" onclick={() => setSpacing('lines')}>Lines</button>
				<button role="radio" aria-checked={s.spacing === 'bands'} data-testid="grid-bands" title="Octave bands, each control's lines translucent behind" onclick={() => setSpacing('bands')}>Bands</button>
			</div>
			{#if s.spacing === 'bands' && widths.length > 1}
				<select class="field width" data-testid="grid-band-width" aria-label="Band width" title="The width of the bands drawn; the run is judged on its lines" value={width} onchange={(e) => setWidth(Number(e.currentTarget.value))}>
					{#each widths as n (n)}
						<option value={n}>{widthName(n)}</option>
					{/each}
				</select>
			{/if}
		{/if}
	</div>

	<div class="body" bind:this={box}>
		{#if labels.length}
			<!-- under a cell that fills the page the grid takes no key -->
			<div class="under" inert={!!s.open}>
			<MatrixGrid labels={names} pinned={pinnedFlags} {sdm} {spectra} off={s.off} spacing={s.spacing} perOctave={s.perOctave} {unit} bind:selected onopen={open} onpin={(k) => pin(names[k])} onscroll={scroll} />
			</div>
		{:else}
			<div class="waiting">The grid fills once the run has named its controls.</div>
		{/if}

		{#if s.open}
			<div class="full" bind:this={full} role="region" aria-label={openTitle} data-testid="grid-open" use:keep use:escapeRestores={{ on: true, restore: close }}>
				<div class="fullhead">
					<h3>{openTitle}</h3>
					<button class="btn ghost icon sm" data-testid="grid-close" onclick={close} aria-label="Restore the Grid" title="Restore (Esc)" data-first><Icon name="restore" size={13} /></button>
				</div>
				<div class="fullplot">
					{#if openView}
						<SpectrumPane view={openView.view} styles={openView.styles} live minHeight={260} showTitle={false} yFixed={s.open.kind === 'coh' ? [0, 1.05] : s.open.kind === 'phase' ? [-180, 180] : null} />
					{:else}
						<div class="waiting">Waiting for the run.</div>
					{/if}
				</div>
			</div>
		{/if}
	</div>
</div>

<style>
	.gridpage {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		height: 100%;
		min-height: 0;
	}

	.tools {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2) var(--sp-4);
	}

	.group {
		display: inline-flex;
		align-items: center;
		gap: 4px;
	}

	.where {
		min-width: 13em;
		font-size: var(--text-sm);
		text-align: center;
	}

	.eyebrow {
		margin-right: 4px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.06em;
		color: var(--text-3);
		text-transform: uppercase;
	}

	.pins {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
	}

	.chip {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		padding: 2px 8px;
		font-size: var(--text-xs);
		color: var(--text-1);
		background: var(--bg-3);
		border: 1px solid var(--line-2);
		border-radius: 999px;
		cursor: pointer;
	}

	/* as wide as its longest choice, beside Lines/Bands */
	.width {
		width: auto;
		flex: none;
	}

	.body {
		position: relative;
		flex: 1;
		min-height: 360px;
	}

	.under {
		display: contents;
	}

	.full {
		position: absolute;
		inset: 24px 32px;
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-3);
		background: var(--bg-1);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-pop);
	}

	.fullhead {
		display: flex;
		align-items: center;
		justify-content: space-between;
	}

	.fullhead h3 {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}

	.fullplot {
		flex: 1;
		min-height: 0;
	}

	.waiting {
		display: grid;
		place-items: center;
		height: 100%;
		min-height: 200px;
		color: var(--text-3);
		font-size: var(--text-sm);
		background: var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}
</style>
