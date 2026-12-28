<script lang="ts">
	/**
	 * The one way the shell draws a view: dispatch on `view.view`. No workspace draws its own
	 * charts. Unknown kinds render a short note instead of failing the page.
	 */
	import type { ParamValues } from '$lib/forms/params';
	import type { ElementColors, ElementMax, Region, Series, SpectrumView, View, SpectrumHandle, TableEdit } from '$lib/protocol/types';
	import { rowsSaid, viewSaid } from '$lib/project/runNames';
	import { apartLook, type SourceMark } from './apartLook';
	import BarsPane from './BarsPane.svelte';
	import CoherenceMapPane from './CoherenceMapPane.svelte';
	import ImagePane from './ImagePane.svelte';
	import MatrixPane from './MatrixPane.svelte';
	import PairPane from './PairPane.svelte';
	import { pairsOf } from './pairs';
	import ReadingPane from './ReadingPane.svelte';
	import { levelLook, limitLook, marksApart, overRunLook } from './runLook';
	import ScatterPane from './ScatterPane.svelte';
	import SpectrumPane from './SpectrumPane.svelte';
	import TablePane from './TablePane.svelte';

	interface Props {
		view: View;
		/** Live data: hold axes steady between updates. */
		live?: boolean;
		/** Reading layout. */
		layout?: 'list' | 'strip';
		showTitle?: boolean;
		minHeight?: number;
		/** A decimated series' smallest values drawn as a second line. Not given, a view against time does. */
		lowLine?: boolean;
		/** Drawn on a report's page, where a specification alone is what its plot is of. */
		printed?: boolean;
		/** Selected mode for shape3d views. */
		mode?: number;
		/** Run the view's operation again with these params (an `in_view` choice made in the view). */
		onparams?: (patch: ParamValues) => void;
		/** A matrix that selects a shape view: the cell chosen, and how to choose another. */
		selected?: { row: number; column: number } | null;
		/** Every picked cell of such a matrix. */
		picks?: { row: number; column: number }[];
		onselect?: (cell: { row: number; column: number }, extend?: boolean) => void;
		/** A matrix drawn as 3-D bars, the default for a MAC, instead of the flat grid. */
		bars?: boolean;
		/** Index into a shape3d view's overlays, drawn over its mode. */
		overlay?: number | null;
		/** The result the view belongs to: a playback `link` ties views within it only. */
		scope?: string;
		/** A Lin/Log choice on a flat plot's frequency axis, kept for the `scope`. */
		scaleToggle?: boolean;
		/** What a flat plot shows, as its choice of scales is kept: the kinds of the objects selected. */
		scaleOf?: string;
		/** A draggable region released at new edges. */
		onspan?: (region: number, x0: number, x1: number) => void;
		/** A draggable region on a flat plot moved, still held. */
		onspanmove?: (region: number, x0: number, x1: number) => void;
		/** Regions drawn on a spectrum or a stage in place of the view's own. */
		regions?: Region[] | null;
		/** An editable table's cell typed into; resolves to the refusal's words, or null. */
		onedit?: (row: number, column: string, value: string) => Promise<string | null>;
		/** A cell typed into the table under an opened row of a table, with that table's own `edit`. */
		onnested?: (edit: TableEdit, row: number, column: string, value: string) => Promise<string | null>;
		/** A table whose rows are entities: the selected rows' ids, removed; resolves to the refusal's words, or null. */
		onremove?: (ids: string[]) => Promise<string | null>;
		/** A table that sent its first rows: the rest, asked for as they scroll into view. */
		onrows?: (start: number, count: number) => Promise<string[][]>;
		/** A table with `select`: one row picked, by its id. */
		onrowpick?: (id: string, more?: Record<string, unknown>) => void;
		/** A click in a 3-D view with `pick`: what it chose, to run the pick's operation with. */
		onpick?: (patch: Record<string, unknown>) => void;
		/** A spectrum's handle let go at `decibels`. */
		onhandle?: (handle: SpectrumHandle, decibels: number) => void;
		/** A gizmo let go: the operation to run, with what the drag adds. */
		ongizmo?: (act: { op: string; params: Record<string, unknown> }, patch: Record<string, unknown>) => void;
		/** A table drawn whole, as a page shows it: every row, no scrolling, each row one line of text. */
		whole?: boolean;
		/** A table or a reading a person signs: every word shown, wrapped or stacked, with nothing shortened and nothing to scroll to. */
		uncut?: boolean;
		/** A table whose every cell is shown whole in the width there is (`TablePane`). */
		fit?: boolean;
		/** A spectrum's frequency line, dragged or clicked to a new place: the line a stage beside it is drawn at. */
		line?: number | null;
		online?: (x: number) => void;
		/** A `shape3d` of an element shape set: the colors chosen on it since it was drawn, and what choosing another, or typing the top of its scale, does. */
		chosenColors?: ElementColors | null;
		onelementcolor?: (choice: string) => void;
		onelementmax?: (max: ElementMax) => void;
		/** A spectrum's legend: under the plot when omitted, or none where one legend serves several plots. */
		legend?: 'outside' | 'off';
		/** A spectrum whose every curve is told apart without its color: what the source a curve is of is, or null (`apartLook.ts`). */
		sourceOf?: (series: Series, view: SpectrumView) => SourceMark | null;
	}

	let { view: given, live = false, layout = 'list', showTitle = true, minHeight = 180, printed = false, lowLine = undefined, mode = $bindable(0), onparams, selected = null, picks = [], onselect, bars = false, overlay = undefined, scope, scaleToggle = false, scaleOf, onedit, onnested, onremove, onrows, onrowpick, onspan, onspanmove, regions = null, onpick, onhandle, ongizmo, whole = false, uncut = false, fit = false, line = null, online, chosenColors = null, onelementcolor, onelementmax, legend = 'outside', sourceOf }: Props = $props();

	// what a run keeps is named in words, wherever a view shows it
	const view = $derived(viewSaid(given));
	const restOfRows = $derived(onrows && given.view === 'table' && !given.edit && !given.select ? async (start: number, count: number) => rowsSaid(await onrows(start, count)) : onrows);

	// three.js is most of the bundle; load it only when a shape view first appears.
	const shape3d = () => import('./Shape3DPane.svelte');
	const waterfall = () => import('./WaterfallPane.svelte');
	const macBars = () => import('./MacBarsPane.svelte');
</script>

{#if view.view === 'spectrum'}
	<!-- told apart without color, a limit stays a line under its name: a shaded zone has none -->
	{@const looked = sourceOf ? { view, styles: [] } : marksApart(printed ? levelLook(limitLook(view)) : limitLook(view))}
	{@const apart = sourceOf ? apartLook(looked.view, sourceOf) : null}
	{#if pairsOf(view)}
	<PairPane {view} styles={(apart ?? apartLook(view, () => null)).styles} {showTitle} {scope} {scaleOf} />
	{:else}
	<SpectrumPane view={apart?.view ?? looked.view} styles={apart ? overRunLook(apart.view.series.map((_, i) => looked.styles[i]), apart.styles) : looked.styles} {live} {showTitle} {minHeight} {lowLine} {scope} {scaleToggle} {scaleOf} {onspan} {onspanmove} {onhandle} {regions} {legend} named={fit}
		marker={online ? line : null}
		onMarkerDrag={online ? (x, _fraction, moved) => { if (moved.x) online(x); } : undefined}
		onPick={online} />
	{/if}
{:else if view.view === 'reading'}
	<ReadingPane {view} {layout} {showTitle} {uncut} />
{:else if view.view === 'shape3d'}
	{#await shape3d()}
		<div class="loading">Loading the 3-D view.</div>
	{:then { default: Shape3DPane }}
		{#key view}
			<Shape3DPane {view} bind:mode {overlay} {scope} {onpick} {ongizmo} {chosenColors} {onelementcolor} {onelementmax} />
		{/key}
	{:catch err}
		<p class="unknown">The 3-D view failed to load: {err.message}</p>
	{/await}
{:else if view.view === 'waterfall'}
	{#await waterfall()}
		<div class="loading">Loading the 3-D view.</div>
	{:then { default: WaterfallPane }}
		{#key view}
			<WaterfallPane {view} {onparams} {onspan} {scope} {scaleOf} {regions} />
		{/key}
	{:catch err}
		<p class="unknown">The 3-D view failed to load: {err.message}</p>
	{/await}
{:else if view.view === 'matrix' && bars}
	{#await macBars()}
		<div class="loading">Loading the 3-D view.</div>
	{:then { default: MacBarsPane }}
		<MacBarsPane {view} {showTitle} {selected} {picks} {onselect} />
	{:catch err}
		<p class="unknown">The 3-D view failed to load: {err.message}</p>
	{/await}
{:else if view.view === 'matrix'}
	<MatrixPane {view} {showTitle} {selected} {picks} {onselect} />
{:else if view.view === 'table'}
	<TablePane {view} {showTitle} {onedit} {onnested} {onremove} onrows={restOfRows} {onrowpick} {whole} {uncut} {fit} />
{:else if view.view === 'image'}
	<ImagePane {view} {showTitle} />
{:else if view.view === 'bars'}
	<BarsPane {view} {showTitle} />
{:else if view.view === 'scatter'}
	<ScatterPane {view} {showTitle} {minHeight} controls={!whole} />
{:else if view.view === 'heatmap' && !view.row_bands.length}
	<CoherenceMapPane {view} {showTitle} {minHeight} {scaleOf} />
{:else}
	<p class="unknown" data-testid="view-unknown">This shell has no renderer for the view "{(view as { view: string }).view}".</p>
{/if}

<style>
	.loading {
		display: grid;
		place-items: center;
		height: 100%;
		color: var(--text-3);
		background: var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}

	.unknown {
		padding: var(--sp-4);
		color: var(--text-3);
		font-size: var(--text-sm);
	}
</style>
