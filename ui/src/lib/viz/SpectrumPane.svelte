<script lang="ts">
	import { namesApart } from './segments';
	import { bandEdges, keptRange, niceTicks, oneX, openingFoot, rangedColumns, snappedRange } from './axes';
	import LinLog from './LinLog.svelte';
	import CopyImage from './CopyImage.svelte';
	import { copyCanvas, plotBackground } from './copyImage';
	import { chooseScale, scaleChoice, scaleKey } from './plotScales.svelte';
	/**
	 * x-y line view (spectra and anything else on two axes), drawn with uPlot.
	 *
	 * Log or linear axes come from the view, or with `scaleToggle` from the choice kept for what
	 * is plotted (`plotScales`). Each series' role sets its dash pattern and width;
	 * color is the second cue, and the legend names the line style in words. Panes with the same
	 * `link` share a cursor on x through the CursorHub, and a shape view of the same result with
	 * that `link` puts its playback time on the plot as a line that drags to seek. Live updates keep the axes still: the
	 * plot is rebuilt only when the structure changes, and the y range only moves when the data
	 * leaves it.
	 */
	import uPlot from 'uplot';
	import 'uplot/dist/uPlot.min.css';
	import { onDestroy, onMount, untrack } from 'svelte';
	import type { Series, SpectrumView, SpectrumHandle } from '$lib/protocol/types';
	import { cssVar, theme } from '$lib/theme/theme.svelte';
	import { glyphBox, windowStrips, draggedSpan, framesText, previewFrames, railShare, windowGlyph, windowGradient, type DragPart } from './frames';
	import type { Region } from '$lib/protocol/types';
	import { alignSeries, nearestLine, valueAt } from './align';
	import { cursors, playheadGroup, playheads, withinData } from './cursor';
	import { formatFixed, formatTick, titled } from './format';
	import { atLeastTwo, decadeStride, linearTicks, logRange, logTicks, mantissasFor } from './logTicks';
	import { drawLows, isTimeHistory } from './lows';
	import { drawBox, drawMarker, haloText, labelRows, markerSvgPath, type Area, type BoxRow } from './paneDraw';
	import { drawnEdges, heldIn, heldWithin, letGo, pressed, pressedPart, previewCuts, settled, spanText } from './keptSpan';
	import { axesAt, CLICK_PX, dragScale, panFractions, wheelScale } from './mouseModel';
	import { limitKey, MARK_ALPHA, stackedAlpha, ZONE_COLORS, zoneCount } from './runLook';
	import { markerIndices, minorSplits, panBy, PLOT_KEYS_SAID, plotKey, TICK_SPACE, translucent, zoomAbout, type Corner, type GridMode, type LegendMode, type PaneMarks, type PaneNote, type SeriesOverride, type TickDensity, type ZoomChange } from './paneOptions';
	import { MARKER_WORDS, roleWords, seriesLooks, type MarkerShape } from './roles';
	import { widthName } from './bandView';
	import { stepsPath } from './steps';
	import { showsWhole, spanAsker, spanSeries } from './spanSource';

	interface Props {
		view: SpectrumView;
		/** Hold the y range steady across updates (live data). */
		live?: boolean;
		/**
		 * A time history whose x moves with the data (station time): each frame is drawn over its
		 * own x range, and the range of the frame before is not kept.
		 */
		followX?: boolean;
		/** Minimum plot height in px. */
		minHeight?: number;
		/** Show the view's title above the legend. */
		showTitle?: boolean;
		/** A y range the operator fixed; null lets the pane range itself. */
		yFixed?: [number, number] | null;
		/** A range held where an earlier zoom left it (kept with the plot): the A shows so it can be let go. */
		held?: boolean;
		/** The result the view belongs to, which a playhead is scoped to. */
		scope?: string;
		/** A click on the plot (not a drag), with the x it landed on: a cursor the caller places. */
		onPick?: (x: number) => void;
		/** A draggable region released at new edges: its index in the regions drawn, and the edges in x. */
		onspan?: (region: number, x0: number, x1: number) => void;
		/** A draggable region moved, still held: its index and its edges in x as they stand. */
		onspanmove?: (region: number, x0: number, x1: number) => void;
		/** Regions drawn in place of the view's own: they change without the plot being built again. */
		regions?: Region[] | null;
		/** The x range on screen, each time it changes: a zoom the caller reads as a band. */
		onRange?: (low: number, high: number) => void;
		/** An x to mark with a line, such as the cursor a fit is at; null for none. */
		marker?: number | null;
		/** Thin lines at these x values: a reading's crossings beside the marker. */
		guides?: number[];
		/** The marker can be dragged: `x` where it is, `fraction` of the way down the plot. `done` on release. */
		onMarkerDrag?: (x: number, fraction: number, moved: { x: boolean; y: boolean }, done: boolean) => void;
		/** The marker's drag up and down sets a damping, so its grip says so; otherwise it only moves across. */
		markerDamping?: boolean;
		/** A handle let go at `decibels`. */
		onhandle?: (handle: SpectrumHandle, decibels: number) => void;

		/** Grid lines at the ticks, with minor lines between them as well, or none. */
		grid?: GridMode;
		/** The legend above the plot, drawn inside it at `legendCorner`, or none. */
		legend?: LegendMode;
		legendCorner?: Corner;
		/** With the legend switched off, the alarm and abort lines are still named. */
		keyLimits?: boolean;
		/**
		 * Every curve can be named: the title and the legend under the plot take the lines they need,
		 * a long legend says how many it lists, and a curve is named by pointing at it or from a list.
		 */
		named?: boolean;
		/** The cursor's readout: the x it is at, and each line's value there. */
		readout?: boolean;
		/** The Copy Image button above the plot. */
		copyButton?: boolean;
		/**
		 * A Lin/Log choice for each axis above the plot, kept for what is plotted (`scaleOf`) and
		 * not for the window: a PSD's log axes say nothing of a time history's.
		 */
		scaleToggle?: boolean;
		/** On a page that scrolls: the wheel scrolls it, and zooms the plot only with Ctrl, Cmd or Shift held. */
		wheelNeedsKey?: boolean;
		/** What is plotted, as the choice of scales is kept: the kinds of the objects selected. */
		scaleOf?: string;
		/**
		 * A run's density drawn on its lines or on octave bands: with `onspacing`, a Lines/Bands
		 * choice above the plot. The caller draws the view the choice asks for (`bandView.ts`).
		 */
		spacing?: 'lines' | 'bands';
		onspacing?: (spacing: 'lines' | 'bands') => void;
		/**
		 * On bands: the widths offered (bands to the octave, coarsest first) and the one drawn;
		 * with `onbandwidth`, a choice of width beside Lines/Bands while Bands is picked.
		 */
		bandWidths?: number[];
		bandWidth?: number | null;
		onbandwidth?: (perOctave: number) => void;
		/** Each series' look in place of its role's, by index into `view.series`. */
		styles?: (SeriesOverride | undefined)[];
		/** A legend entry pressed, by series index; with it the entries are buttons. */
		onlegend?: (index: number) => void;
		/** An x range the caller holds; null lets the pane range itself. */
		xFixed?: [number, number] | null;
		/**
		 * Zooms and pans (the mouse model, `mouseModel.ts`) are reported and not applied: the
		 * caller holds the ranges through `xFixed` and `yFixed`.
		 */
		onZoom?: (change: ZoomChange) => void;
		/** Keep drawing the view as it was when this turned on. */
		frozen?: boolean;
		/** Cursor lines, marked points and the lines of their readout. */
		marks?: PaneMarks | null;
		/** Notes over the plot. */
		notes?: PaneNote[];
		/** A note dragged to a new place, at fractions of the plot area. */
		onnote?: (id: string, fx: number, fy: number) => void;
		/** How close the ticks sit on each axis. */
		xTicks?: TickDensity;
		yTicks?: TickDensity;
		/** Axis labels in place of the view's; null keeps the view's. */
		xLabel?: string | null;
		yLabel?: string | null;
		/** Draw a decimated series from its minimum to its maximum, as a band. */
		envelope?: boolean;
		/** Without the band, draw a decimated series' minimum as a second line. Not given, a view against time does. */
		lowLine?: boolean;
	}

	let {
		view: viewIn,
		live = false,
		followX = false,
		minHeight = 180,
		showTitle = true,
		yFixed = null,
		held = false,
		scope,
		onPick,
		onRange,
		marker = null,
		guides = [],
		onMarkerDrag,
		markerDamping = false,
		onhandle,
		onspan,
		onspanmove,
		regions = null,
		grid = 'major',
		legend = 'outside',
		legendCorner = 'top-right',
		keyLimits = false,
		readout = true,
		copyButton = true,
		scaleToggle = false,
		wheelNeedsKey = false,
		spacing = 'lines',
		onspacing,
		bandWidths = [],
		bandWidth = null,
		onbandwidth,
		scaleOf,
		styles = [],
		onlegend,
		xFixed = null,
		onZoom,
		frozen = false,
		marks = null,
		notes = [],
		onnote,
		xTicks = 'normal',
		yTicks = 'normal',
		xLabel = null,
		yLabel = null,
		envelope = false,
		lowLine: askedLowLine,
		named = false
	}: Props = $props();

	/** The view as it was when the pane froze; null while live. */
	let frozenView = $state.raw<SpectrumView | null>(null);
	$effect.pre(() => {
		if (!frozen) frozenView = null;
		else if (!untrack(() => frozenView)) frozenView = untrack(() => viewIn);
	});
	/** The view as the caller gave it (or as it froze). */
	const baseView = $derived(frozenView ?? viewIn);
	/** The curves the service sent for the x range shown, while the plot is zoomed (`SpectrumView.span`). */
	let spanned = $state.raw<{ of: SpectrumView; series: Series[] } | null>(null);
	/** What is drawn: the view, with the samples of the span shown in place of its thinned curves. */
	const view = $derived(spanned && spanned.of === baseView ? { ...baseView, series: spanned.series } : baseView);
	/** The regions drawn: the caller's when it gives some, else the view's own. */
	const shownRegions = $derived(regions ?? view.regions ?? []);
	/**
	 * While a span of frames is there to drag (the Averaging form is open) the pointer reads nothing:
	 * a cursor line following it hides the edges it is reaching for.
	 */
	const quiet = $derived(shownRegions.some((r) => r.snap));

	/** Zooms are taken in by the pane itself and not left to uPlot: y zooms, wheel zooms, or the caller holds the ranges. */
	/** A y range zoomed to on the pane, when the pane holds its own zoom. */
	let yZoom: [number, number] | null = null;

	const paneId = `sp-${Math.random().toString(36).slice(2, 9)}`;

	let plotEl: HTMLDivElement;
	let plot: uPlot | null = null;
	let structureKey = '';
	/** The title of the plot last built, whose x range a rebuild of the same plot keeps. */
	let keptTitle: string | null = null;
	/** The x range shown is one zoomed to on this pane, which a rebuild keeps. */
	let zoomedX = false;
	let yRange: [number, number] | null = null;
	let resizeObs: ResizeObserver | null = null;
	let unsubscribeCursor: (() => void) | null = null;
	let subscribedLink: string | undefined;

	/** The playback line, its time, and the group it is shared in. */
	let playLine: HTMLDivElement | null = null;
	let playX: number | null = null;
	let dragging = false;
	let unsubscribePlayhead: (() => void) | null = null;
	let playGroup: string | undefined;

	let cursorX = $state<number | null>(null);
	let cursorIsLocal = $state(false);

	/** With `groups`, the one shown; the others' series stay out of sight but in the ranges. */
	let group = $state(0);
	const shownGroup = $derived(view.groups?.length ? view.groups[Math.min(group, view.groups.length - 1)] : null);
	const inGroup = (i: number) => !shownGroup || shownGroup.series.includes(i);

	/** The scales chosen on the plot for what it shows; an axis never chosen takes the view's. */
	const scalesAt = $derived(scaleKey(scaleOf ?? scope, view.x.unit ?? ''));
	const chosen = $derived(scaleChoice(scalesAt));
	const choosesX = $derived(scaleToggle);
	/** Values at or under zero cannot go on a log axis, so it is offered only where none are, or where the view is log already. */
	const choosesY = $derived(scaleToggle && (view.y.scale === 'log' || view.series.every((s, i) => !inGroup(i) || s.y.every((value) => !(value <= 0)))));
	const logX = $derived(choosesX && chosen.x !== undefined ? chosen.x : view.x.scale === 'log');
	const logY = $derived(choosesY && chosen.y !== undefined ? chosen.y : view.y.scale === 'log');

	const atOneX = (s: Series) => s.shape !== 'steps' && oneX(s.x) !== null;
	/** The one frequency everything drawn is at, which the axis is centered on and labels; null for a plot with a length. */
	const onlyX = $derived.by(() => {
		const at = view.series.map((s) => oneX(s.x));
		return at.length && at.every((x) => x !== null && Math.abs(x - at[0]!) <= 1e-4 * at[0]!) ? at[0] : null;
	});
	/** The range of x a plot opens on and View All goes back to, where that is not the data's own. */
	const homeX = $derived<[number, number] | null>(view.x_home && (!logX || view.x_home[0] > 0) ? view.x_home : onlyX !== null ? [onlyX / 1.5, onlyX * 1.5] : null);

	/**
	 * Per-series style, with measured series stepping through the blue family and followers dashed;
	 * then the caller's looks, which keep a dash or a marker beside any colour they give.
	 */
	const styled = $derived.by(() => {
		const looks = seriesLooks(view.series);
		return view.series.map((s, i) => {
			const look = looks[i];
			const o = styles[i];
			const style = o ? { ...look.style, width: o.width ?? look.style.width, dash: o.dash ? [...o.dash] : look.style.dash, styleName: o.dashName ?? look.style.styleName } : look.style;
			// a translucent line is drawn behind every other, and a crowd behind what is drawn over it
			// (a crowd of limits stays over what it bounds)
			if (o?.z !== undefined) style.z = o.z;
			if (o?.alpha !== undefined || (o?.crowd && (s.role === 'measured' || s.role === 'other'))) style.z = -1;
			const colorVar = o?.colorVar ?? look.colorVar;
			const plain = o?.color ?? (o?.offRamp ? undefined : look.color);
			const color = o?.alpha !== undefined ? translucent(plain ?? cssVar(colorVar), o.alpha) : plain;
			// a curve at one frequency (a tone that dwells) has no length to draw: its marker is all of it
			const markerShape: MarkerShape | null = o?.marker ?? (atOneX(s) ? 'circle' : null);
			const styleWords = markerShape ? `${style.styleName}, ${MARKER_WORDS[markerShape]}` : style.styleName;
			const kept = o?.visible !== false;
			const halo = o?.halo === true;
			return { series: s, index: i, ...look, style, colorVar, color, markerShape, styleWords, markEvery: o?.markEvery === true, kept, halo, crowd: o?.crowd, grouped: inGroup(i), shown: kept && inGroup(i) };
		});
	});

	/** Plot order: low-z roles first, so a broken line is seen over the solid one it lies on. */
	const drawOrder = $derived([...styled].sort((a, b) => a.style.z - b.style.z || a.index - b.index));
	const lowLine = $derived(askedLowLine ?? isTimeHistory(view));

	/**
	 * The line the cursor rests on near `x`: one of the first curve shown that was computed per
	 * line, so the readout gives values computed there and not ones read between two lines.
	 * Null where no such curve reaches `x`, and the cursor then follows the pointer.
	 */
	function snapX(x: number): number | null {
		const first = styled.find((e) => e.shown && (e.series.shape ?? 'line') === 'line');
		return first ? nearestLine(first.series, x, logX) : null;
	}

	const readouts = $derived(
		styled.map(({ series }) => (cursorX === null ? null : valueAt(series, cursorX, logX, logY)))
	);

	/** An axis's name with its unit; none for an axis without a name, which then takes no room for one. */
	function axisTitle(label: string, unit: string | null): string | undefined {
		return titled(label, unit) || undefined;
	}

	/** What, beyond the view, changes how the plot is built: a change rebuilds it. */
	const optionsKey = $derived(JSON.stringify([styles, grid, xTicks, yTicks, xLabel, yLabel, envelope, lowLine, shownGroup?.label ?? null]));

	function keyOf(v: SpectrumView): string {
		const xs = v.series.map((s) => [s.name, s.role, s.shape ?? 'line', s.x.length, s.x[0], s.x[s.x.length - 1]]);
		return JSON.stringify([v.x, v.y, xs, theme.version, optionsKey, logX, logY]);
	}

	/**
	 * The columns of the series drawn, which the y range is taken from: every group's, so
	 * choosing another group keeps the axes where they were.
	 */
	function shownCols(cols: ArrayLike<number | null>[]): ArrayLike<number | null>[] {
		return rangedColumns(view.series, cols, (i) => styled[i]?.kept !== false);
	}

	function finiteExtent(values: ArrayLike<number | null>[], positive: boolean): [number, number] | null {
		let lo = Infinity;
		let hi = -Infinity;
		for (const col of values) {
			for (let i = 0; i < col.length; i++) {
				const v = col[i];
				if (v === null || !Number.isFinite(v) || (positive && v <= 0)) continue;
				if (v < lo) lo = v;
				if (v > hi) hi = v;
			}
		}
		return lo <= hi ? [lo, hi] : null;
	}

	/** Where the log axis opens at its foot when some of a curve lies far under it (`openingFoot`), and whether all of it was asked for. */
	let foot = $state.raw<number | null>(null);
	let showsAll = $state(false);
	function showAllLow() {
		showsAll = true;
		applyZoom({ y: null });
	}

	/** y range for data, snapped; with `live`, only moves when the data leaves it or shrinks far inside. */
	function nextYRange(cols: ArrayLike<number | null>[], xs?: ArrayLike<number>): [number, number] {
		if (yFixed) return yFixed;
		if (yZoom) return yZoom;
		// a plot that opens on part of its x (`x_home`) is ranged on what that part holds
		const home = view.x_home;
		const within = home && xs ? shownCols(cols).map((col) => Array.from(col, (value, i) => (xs[i] >= home[0] && xs[i] <= home[1] ? value : null))) : shownCols(cols);
		// a decimated series drawn with its smallest values (a band or a second line) is ranged on them too
		const lows = envelope || lowLine ? view.series.filter((sr, i) => sr.y_min && styled[i]?.kept !== false && sr.autoscale !== false).map((sr) => sr.y_min as ArrayLike<number>) : [];
		const ext = finiteExtent([...within, ...lows, ...bandEdges(view.bands, home)], logY) ?? (logY ? [1e-4, 1] : [0, 1]);
		// worked out aside and set once: read back here, it would run this effect again
		let opens: number | null = null;
		if (logY && !live && !showsAll) {
			// (a `limit` is computed from the records and falls away with them)
			const whole = (i: number) => ['reference', 'tolerance', 'abort'].includes(view.series[i]?.role ?? '');
			const at = view.series.map((_, i) => i).filter((i) => styled[i]?.kept !== false && view.series[i].autoscale !== false);
			opens = openingFoot(within.filter((_, k) => !whole(at[k])), [...within.filter((_, k) => whole(at[k])), ...bandEdges(view.bands, home)]);
			if (opens !== null) ext[0] = opens;
		}
		foot = opens;
		let target = logY ? logRange(ext[0], ext[1]) : snappedRange(ext[0], ext[1]);
		// the windows of averaging frames stand on a rail along the top: the curves keep clear of it
		const rail = logY ? 0 : railShare(shownRegions);
		if (rail) target = [target[0], target[0] + (target[1] - target[0]) / (1 - rail)];
		if (!live || !yRange) return target;
		const [a, b] = yRange;
		const inside = ext[0] >= a && ext[1] <= b;
		const tooLoose = logY ? Math.log10(b / a) > Math.log10(target[1] / target[0]) + 1.01 : b - a > (target[1] - target[0]) * 2.5;
		return inside && !tooLoose ? yRange : target;
	}

	function font(size: number, mono = true) {
		return `${Math.round(size)}px ${mono ? cssVar('--font-mono') : cssVar('--font-ui')}`;
	}

	/** Pixels each decade gets on this axis. */
	function pxPerDecade(u: uPlot, axis: 0 | 1, min: number, max: number): number {
		const px = (axis === 0 ? u.bbox.width : u.bbox.height) / devicePixelRatio;
		const decades = Math.max(0.3, Math.log10(Math.max(max, 1e-300) / Math.max(min, 1e-300)));
		return px / decades;
	}

	/** Ticks for a log axis, as dense as its pixels (and the tick density asked for) allow and never denser. */
	function logSplits(u: uPlot, axis: 0 | 1, min: number, max: number): number[] {
		const ppd = pxPerDecade(u, axis, min, max) / TICK_SPACE[axis === 0 ? xTicks : yTicks];
		return atLeastTwo(logTicks(min, max, mantissasFor(ppd), decadeStride(ppd)), min, max, (axis === 0 ? u.bbox.width : u.bbox.height) / devicePixelRatio);
	}

	/** The labels of an axis about one frequency: that frequency, and round values clear of it. */
	function aroundOneX(min: number, max: number): number[] {
		const at = Number((onlyX ?? 1).toPrecision(4));
		const clear = niceTicks(min, max, 4).values.filter((v) => Math.abs(v - at) > 0.12 * (max - min));
		return [...clear, ...(at >= min && at <= max ? [at] : [])].sort((a, b) => a - b);
	}

	let measureCtx: CanvasRenderingContext2D | null = null;
	function textWidth(text: string, f: string): number {
		measureCtx ??= document.createElement('canvas').getContext('2d');
		if (!measureCtx) return text.length * 7;
		measureCtx.font = f;
		return measureCtx.measureText(text).width;
	}

	/** The plot, axes and curves, as an image on the clipboard. */
	function copyImage() {
		if (!plot) return null;
		// the regions are elements over the canvas: they are painted onto a copy of it
		let source = plot.ctx.canvas;
		if (drawnRegions.length) {
			const copy = document.createElement('canvas');
			copy.width = source.width;
			copy.height = source.height;
			const ctx = copy.getContext('2d');
			if (ctx) {
				ctx.drawImage(source, 0, 0);
				paintRegions(ctx, { left: plot.bbox.left, top: plot.bbox.top, width: plot.bbox.width, height: plot.bbox.height }, devicePixelRatio || 1);
				source = copy;
			}
		}
		return copyCanvas(source, plotBackground(plotEl), undefined, view.title);
	}

	/** The marker line, placed at `marker`. */
	let markerLine: HTMLDivElement | null = null;
	/** The view's regions, shaded behind the curves, one element each. */
	let regionEls: HTMLDivElement[] = [];
	/** The regions `regionEls` draw, one for one: the ones shown, or the frames a drag would leave. */
	let drawnRegions: Region[] = [];
	/** The share of the plot's height the window rail had when the plot was built. */
	let builtRail = 0;
	/** Where a press on the plot began, to tell a click from a drag. */
	let pressedAt: number | null = null;

	function build() {
		// the same plot rebuilt for a new series (a fit's synthesis arriving) keeps the x range the
		// person zoomed to: the view belongs to them
		const kept = keptRange({ shown: plot?.scales.x ?? null, zoomedX, sameTitle: keptTitle === view.title, followX });
		if (keptTitle !== view.title) {
			// another plot: what was zoomed by hand on the last one is not this one's
			zoomed = false;
			zoomedX = false;
			showsAll = false;
			yZoom = null;
		}
		keptTitle = view.title;
		destroyPlot();
		const data = alignSeries(view.series, logX, logY);
		const [xs, ...cols] = data;
		yRange = nextYRange(cols, xs as ArrayLike<number>);
		const axisColor = cssVar('--plot-axis');
		const gridColor = cssVar('--plot-grid');
		const tickFont = font(11);
		// Whole pixels only: uPlot scales the integer part of the size for HiDPI.
		const labelFont = font(12, false);

		const ordered = drawOrder;
		const plotData = [xs, ...ordered.map((o) => cols[o.index])] as uPlot.AlignedData;
		const gridShown = grid !== 'none';

		const opts: uPlot.Options = {
			width: Math.max(100, plotEl.clientWidth),
			height: Math.max(minHeight, plotEl.clientHeight),
			pxAlign: false,
			legend: { show: false },
			focus: { alpha: 0.25 },
			padding: [10, 24, 0, 0],
			cursor: {
				y: false,
				points: { show: false },
				// the mouse is the pane's own (pyqtgraph's model, `mouseModel.ts`), not uPlot's box
				drag: { x: false, y: false, setScale: false },
				focus: { prox: -1 },
				// a double-click views all, as the menu's View All does
				bind: { dblclick: () => () => (resetZoom(), null) },
				// the line drawn rests on the nearest computed line, as the readout does
				move: (u, left, top) => {
					if (left < 0 || quiet) return [left, top];
					const x = snapX(u.posToVal(left, 'x'));
					return [x === null ? left : u.valToPos(x, 'x'), top];
				}
			},
			scales: {
				x: {
					time: false,
					distr: logX ? 3 : 1,
					log: 10,
					range: (_u, min, max) => {
						if (logX) {
							const lo = Number.isFinite(min) && min > 0 ? min : 1;
							const hi = Number.isFinite(max) && max > lo ? max : lo * 10;
							return [lo, hi];
						}
						return min === max ? [min - 1, max + 1] : [min, max];
					}
				},
				y: {
					distr: logY ? 3 : 1,
					log: 10,
					range: (_u, min, max) => {
						// uPlot passes the data extent on its own resets; zooms come through setScale.
						if (yRange && (!Number.isFinite(min) || !Number.isFinite(max))) return yRange;
						return yRange ?? [min, max];
					}
				}
			},
			axes: [
				{
					scale: 'x',
					stroke: axisColor,
					font: tickFont,
					labelFont,
					label: axisTitle(xLabel ?? view.x.label, view.x.unit),
					labelSize: 22,
					labelGap: 2,
					size: 34,
					gap: 4,
					space: (logX ? 36 : 56) * TICK_SPACE[xTicks],
					grid: { show: gridShown, stroke: gridColor, width: 1 },
					ticks: { stroke: gridColor, width: 1, size: 4 },
					splits: onlyX !== null ? (_u, _i, min, max) => aroundOneX(min, max) : logX ? (u, _i, min, max) => logSplits(u, 0, min, max) : undefined,
					filter: logX ? (_u, splits) => splits : undefined,
					values: (_u, splits) => splits.map((v) => (v == null ? '' : formatTick(v)))
				},
				{
					scale: 'y',
					stroke: axisColor,
					font: tickFont,
					labelFont,
					label: axisTitle(yLabel ?? view.y.label, view.y.unit),
					labelSize: 20,
					labelGap: 0,
					gap: 6,
					space: 28 * TICK_SPACE[yTicks],
					grid: { show: gridShown, stroke: gridColor, width: 1 },
					ticks: { stroke: gridColor, width: 1, size: 4 },
					splits: logY ? (u, _i, min, max) => logSplits(u, 1, min, max) : (_u, _i, min, max, step) => linearTicks(min, max, step),
					filter: logY ? (_u, splits) => splits : undefined,
					values: (_u, splits) => splits.map((v) => (v == null ? '' : formatTick(v))),
					size: (_u, values) => {
						const widest = Math.max(24, ...(values ?? []).map((v) => textWidth(String(v), tickFont)));
						return Math.ceil(widest + 14);
					}
				}
			],
			series: [
				{},
				...ordered.map(({ series, index, style, colorVar, color, shown }) => ({
					label: series.name,
					show: shown,
					stroke: color ?? cssVar(colorVar),
					width: style.width,
					dash: style.dash,
					spanGaps: true,
					points: { show: false },
					paths: series.shape === 'steps' && series.edges ? stepsPath(() => view.series[index], logX, logY) : undefined
				}))
			],
			hooks: {
				drawAxes: [drawMinorGrid, drawBands, drawEnvelopes],
				drawSeries: [(u, si) => drawHalo(u, si, ordered)],
				draw: [placePlayLine, placeMarker, placeGuides, placeRegions, placeHandles, drawSeriesMarkers, drawMarks],
				setScale: [
					(u, key) => {
						// the range shown, on the area, for scripts that picture a plot zoomed to a range
						if ((key === 'x' || key === 'y') && u.scales[key].min != null && u.scales[key].max != null) {
							u.over.dataset[key] = `${u.scales[key].min} ${u.scales[key].max} ${key === 'x' ? logX : logY}`;
						}
						if (key === 'x' && !keepingX && onRange && u.scales.x.min != null && u.scales.x.max != null) onRange(u.scales.x.min, u.scales.x.max);
						if (key === 'x' && !keepingX) askSpan();
					}
				],
				setSize: [measureArea],
				setCursor: [
					(u) => {
						const left = u.cursor.left ?? -1;
						if (named) pointed = left < 0 || quiet ? null : curveAt(u, left, u.cursor.top ?? -1);
						if (left < 0 || quiet) {
							cursorIsLocal = false;
							if (view.link) cursors.clear(view.link, paneId);
							else cursorX = null;
							return;
						}
						const raw = u.posToVal(left, 'x');
						const x = snapX(raw) ?? raw;
						cursorIsLocal = true;
						if (view.link) cursors.set(view.link, x, paneId);
						else cursorX = x;
					}
				]
			}
		};

		plot = new uPlot(opts, plotData, plotEl);
		// the area the mouse zooms and pans, for scripts that picture a zoomed plot
		plot.over.dataset.testid = 'spectrum-area';
		structureKey = keyOf(baseView);
		playLine = document.createElement('div');
		playLine.className = 'playline';
		playLine.title = 'Drag to move playback';
		// the line's own drag, not the plot's zoom
		playLine.addEventListener('mousedown', (e) => e.stopPropagation());
		playLine.addEventListener('pointerdown', startDrag);
		plot.over.appendChild(playLine);
		placePlayLine();
		// a rebuild mid-drag (a reply adding the pending mode's curve) keeps the line in hand where
		// the drag has it, and the drag goes on
		if (markerLine && markerHeld) {
			plot.over.appendChild(markerLine);
		} else {
			markerLine = document.createElement('div');
			markerLine.className = 'marker';
			if (onMarkerDrag) {
				// a thing to grab, solid and red as the earlier toolset drew it: at a dashed pixel
				// it read as a grid line (Brandon, 2026-11-14)
				markerLine.classList.add('draggable');
				const grip = document.createElement('div');
				grip.className = markerDamping ? 'marker-grip damping' : 'marker-grip';
				grip.title = markerDamping
					? 'Drag across to move the cursor, up and down to set the damping'
					: 'Drag to move the line';
				// the line's own drag, not the plot's zoom
				grip.addEventListener('mousedown', (e) => e.stopPropagation());
				grip.addEventListener('click', (e) => e.stopPropagation());
				grip.addEventListener('pointerdown', startMarkerDrag);
				markerLine.appendChild(grip);
			}
			plot.over.appendChild(markerLine);
			placeMarker();
		}
		guideEls = [];
		placeGuides();
		regionEls = [];
		builtRail = logY ? 0 : railShare(shownRegions);
		// a rebuild under a span being dragged keeps the span in hand, as it does the cursor line
		if (spanInHand) plot.over.appendChild(spanInHand);
		drawRegions(shownRegions, spanInHand);
		handleEls = [];
		placeHandles();
		plot.over.addEventListener('mousedown', (e) => (pressedAt = e.clientX));
		plot.over.addEventListener('click', (e) => {
			const moved = pressedAt === null ? 0 : Math.abs(e.clientX - pressedAt);
			pressedAt = null;
			if (named && moved <= 3) heldCurve = heldCurve === pointed ? null : pointed;
			if (!plot || !onPick || moved > 3) return;
			const raw = plot.posToVal(e.clientX - plot.over.getBoundingClientRect().left, 'x');
			onPick(withinData(snapX(raw) ?? raw, view.series));
		});
		if (xFixed) plot.setScale('x', { min: xFixed[0], max: xFixed[1] });
		else if (kept) plot.setScale('x', kept);
		// it opens on the range the view names (a requirement's own band), not on all its data
		else if (homeX) plot.setScale('x', { min: homeX[0], max: homeX[1] });
		appliedX = xFixed;
		measureArea();
		resizeObs = new ResizeObserver(() => {
			if (!plot) return;
			const w = Math.max(100, plotEl.clientWidth);
			const h = Math.max(minHeight, plotEl.clientHeight);
			if (w !== plot.width || h !== plot.height) plot.setSize({ width: w, height: h });
		});
		resizeObs.observe(plotEl);
	}

	function update() {
		if (!plot) return;
		if (keyOf(baseView) !== structureKey) return build();
		const [xs, ...cols] = alignSeries(view.series, logX, logY);
		const next = nextYRange(cols, xs as ArrayLike<number>);
		const plotData = [xs, ...drawOrder.map((o) => cols[o.index])] as uPlot.AlignedData;
		// Without its scale reset, setData only swaps the data and draws nothing; setting the y range
		// (held for live data, or moved) is what draws it. `redraw()` is not used: before the first
		// draw it would set the x range from a scale not yet computed.
		plot.setData(plotData, false);
		// uPlot finds the samples inside the x range when x is set, not on setData: data of another
		// length (a span's samples in place of the outline) is drawn only to where the old ended
		// unless x is set again, here to where it was
		const sx = plot.scales.x;
		if (sx.min != null && sx.max != null) {
			keepingX = true;
			plot.setScale('x', { min: sx.min, max: sx.max });
			keepingX = false;
		}
		yRange = next;
		plot.setScale('y', { min: next[0], max: next[1] });
	}

	/** While update() sets x back to where it was: the range has not moved, so no span is asked for. */
	let keepingX = false;

	/** The plot's drawing area inside the pane, CSS pixels: where the legend, readouts and notes sit. */
	let area = $state<{ left: number; top: number; width: number; height: number } | null>(null);
	function measureArea() {
		if (!plot) return;
		const r = devicePixelRatio || 1;
		const b = plot.bbox;
		const next = { left: b.left / r, top: b.top / r, width: b.width / r, height: b.height / r };
		if (!area || area.left !== next.left || area.top !== next.top || area.width !== next.width || area.height !== next.height) area = next;
	}

	/** The x range last set from `xFixed`, so a release of it puts the data's own range back. */
	let appliedX: [number, number] | null = null;
	function applyXFixed() {
		if (!plot) return;
		if (xFixed) {
			if (!appliedX || appliedX[0] !== xFixed[0] || appliedX[1] !== xFixed[1]) plot.setScale('x', { min: xFixed[0], max: xFixed[1] });
		} else if (appliedX) {
			const xs = plot.data[0];
			if (xs.length) plot.setScale('x', { min: xs[0], max: xs[xs.length - 1] });
		}
		appliedX = xFixed;
	}

	/** A zoom made on the pane: to the caller when it holds the ranges, else applied here. */
	function applyZoom(change: ZoomChange) {
		if (onZoom) return onZoom(change);
		if (!plot) return;
		if (change.x !== undefined) zoomedX = change.x !== null;
		if (change.x) plot.setScale('x', { min: change.x[0], max: change.x[1] });
		else if (change.x === null) {
			// View All goes back to the range the plot opened on: a requirement's own band when it names one
			const xs = plot.data[0];
			if (homeX) plot.setScale('x', { min: homeX[0], max: homeX[1] });
			else if (xs.length) plot.setScale('x', { min: xs[0], max: xs[xs.length - 1] });
		}
		if (change.y !== undefined) {
			yZoom = change.y;
			if (!yZoom) yRange = null;
			const [xs, ...cols] = alignSeries(view.series, logX, logY);
			const next = nextYRange(cols, xs as ArrayLike<number>);
			yRange = next;
			plot.setScale('y', { min: next[0], max: next[1] });
		}
	}

	function resetZoom() {
		zoomed = false;
		showsAll = false;
		applyZoom({ x: null, y: null });
	}

	/** The ranges moved by hand since the last View All: the A at the corner shows while they are. */
	let zoomed = $state(false);
	/** The menu a right click opens, where it opened in the pane; null while closed. */
	let menuAt = $state<{ left: number; top: number } | null>(null);
	/** Presses that belong to the plot's own pieces: the cursor, a region or handle, the playback line, a note. */
	const OWN_PRESSES = '.marker-grip, .region.drag, .band-handle, .playline, .inbox, .note, .autorange, .menu, button';

	/** The plotting area on screen, which the mouse model measures from. */
	function areaBox() {
		return plot ? plot.over.getBoundingClientRect() : null;
	}

	/** A change of the axes in `axes` to these ranges, applied or handed to the caller. */
	function moveBy(axes: { x: boolean; y: boolean }, x: (lo: number, hi: number) => [number, number], y: (lo: number, hi: number) => [number, number]) {
		if (!plot) return;
		const change: ZoomChange = {};
		const sx = plot.scales.x;
		const sy = plot.scales.y;
		if (axes.x && sx.min != null && sx.max != null) change.x = x(sx.min, sx.max);
		if (axes.y && sy.min != null && sy.max != null) change.y = y(sy.min, sy.max);
		if (change.x === undefined && change.y === undefined) return;
		zoomed = true;
		applyZoom(change);
	}

	/**
	 * A press on the plot or an axis (pyqtgraph's ViewBox): a left or middle drag pans, a right drag
	 * stretches each axis about the press, over an axis only that axis, and a right click with no
	 * drag opens the menu. A left click with no drag is left to `onPick`.
	 */
	function onPress(e: PointerEvent) {
		if (!plot || (e.target as HTMLElement | null)?.closest?.(OWN_PRESSES)) return;
		menuAt = null;
		const box = areaBox();
		const axes = box && axesAt(e.clientX, e.clientY, box);
		if (!box || !axes) return;
		const scaling = e.button === 2;
		if (e.button !== 0 && e.button !== 1 && !scaling) return;
		if (scaling || e.button === 1) e.preventDefault();
		const at = { x: plot.posToVal(e.clientX - box.left, 'x'), y: plot.posToVal(e.clientY - box.top, 'y') };
		const from = { x: e.clientX, y: e.clientY };
		let last = from;
		let dragged = false;
		const move = (ev: PointerEvent) => {
			if (!dragged && Math.hypot(ev.clientX - from.x, ev.clientY - from.y) <= CLICK_PX) return;
			dragged = true;
			const dx = ev.clientX - last.x;
			const dy = ev.clientY - last.y;
			last = { x: ev.clientX, y: ev.clientY };
			if (!dx && !dy) return;
			if (scaling) {
				const [fx, fy] = dragScale(dx, dy);
				moveBy(axes, (lo, hi) => zoomAbout(lo, hi, at.x, fx, logX), (lo, hi) => zoomAbout(lo, hi, at.y, fy, logY));
			} else {
				const [px, py] = panFractions(dx, dy, box.width, box.height);
				moveBy(axes, (lo, hi) => panBy(lo, hi, px, logX), (lo, hi) => panBy(lo, hi, py, logY));
			}
		};
		const up = () => {
			window.removeEventListener('pointermove', move);
			window.removeEventListener('pointerup', up);
			window.removeEventListener('pointercancel', up);
			if (scaling && !dragged && plotEl) {
				const host = plotEl.getBoundingClientRect();
				menuAt = { left: from.x - host.left, top: from.y - host.top };
			}
		};
		window.addEventListener('pointermove', move);
		window.addEventListener('pointerup', up);
		window.addEventListener('pointercancel', up);
	}

	/** The wheel zooms both axes about the pointer, or over an axis that axis alone; turned sideways, it pans x. */
	function onWheel(e: WheelEvent) {
		if (!plot || (wheelNeedsKey && !(e.ctrlKey || e.metaKey || e.shiftKey)) || (e.target as HTMLElement | null)?.closest?.('.inbox, .menu')) return;
		const box = areaBox();
		const axes = box && axesAt(e.clientX, e.clientY, box);
		if (!box || !axes) return;
		e.preventDefault();
		menuAt = null;
		if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) {
			// a trackpad's sideways swipe, which a wheel does not have: across the x range
			const d = (e.deltaMode === 1 ? 16 : 1) * e.deltaX;
			moveBy({ x: axes.x, y: false }, (lo, hi) => panBy(lo, hi, d / box.width, logX), (lo, hi) => [lo, hi]);
			return;
		}
		const at = { x: plot.posToVal(e.clientX - box.left, 'x'), y: plot.posToVal(e.clientY - box.top, 'y') };
		const s = wheelScale(e.deltaY, e.deltaMode);
		moveBy(axes, (lo, hi) => zoomAbout(lo, hi, at.x, s, logX), (lo, hi) => zoomAbout(lo, hi, at.y, s, logY));
	}

	/** The reading as it is said after a key moves it; the pointer's own is not said, or every move of the mouse would be. */
	let keySaid = $state('');

	/** Put the reading at `x`, on the nearest computed line. */
	function readAt(x: number) {
		if (!plot) return;
		const left = plot.valToPos(x, 'x');
		plot.setCursor({ left: Math.min(plot.over.clientWidth, Math.max(0, left)), top: plot.over.clientHeight / 2 });
	}

	/** The keys of a plot with the focus (`plotKey`): the reading, the zoom and the pan a mouse has. */
	function onKey(e: KeyboardEvent) {
		if (!plot || e.target !== plotEl) return;
		const did = plotKey(e);
		const { min, max } = plot.scales.x;
		if (!did || min == null || max == null || ('clear' in did && cursorX === null)) return;
		e.preventDefault();
		e.stopPropagation();
		const y = plot.scales.y;
		if ('read' in did) {
			const xs = (styled.find((s) => s.shown)?.series.x ?? plot.data[0]) as ArrayLike<number>;
			const inView = Array.from(xs).filter((x) => x >= min && x <= max);
			if (!inView.length) return;
			if (did.read === 'first' || did.read === 'last') readAt(inView[did.read === 'first' ? 0 : inView.length - 1]);
			else {
				// a computed line a press, and never less than a pixel, so a press always moves the reading
				const u = plot;
				const from = cursorX ?? u.posToVal(u.over.clientWidth / 2, 'x');
				const px = u.valToPos(from, 'x') + did.read * ('far' in did && did.far ? 40 : 1);
				const ahead = did.read > 0 ? inView.filter((x) => x > from) : inView.filter((x) => x < from).reverse();
				readAt(ahead.find((x) => did.read === 1 ? u.valToPos(x, 'x') >= px : u.valToPos(x, 'x') <= px) ?? ahead[ahead.length - 1] ?? from);
			}
			queueMicrotask(() => {
				const said = styled.filter((s) => s.shown && !s.crowd).slice(0, 6).map((s) => `${s.series.name} ${readoutText(readouts[s.index]) || 'no value'}`);
				keySaid = `${view.x.label} ${xReadout ?? ''} ${view.x.unit ?? ''}: ${said.join('; ')}`;
			});
		} else if ('pan' in did) {
			const step = did.pan * 0.15;
			moveBy({ x: did.axis === 'x', y: did.axis === 'y' }, (lo, hi) => panBy(lo, hi, step, logX), (lo, hi) => panBy(lo, hi, step, logY));
		} else if ('zoom' in did) {
			const factor = did.zoom === 'in' ? 0.7 : 1 / 0.7;
			const mid = (lo: number, hi: number, log: boolean) => (log ? Math.sqrt(lo * hi) : (lo + hi) / 2);
			const about = cursorX !== null && cursorX >= min && cursorX <= max ? cursorX : mid(min, max, logX);
			moveBy({ x: did.axis === 'x', y: did.axis === 'y' }, (lo, hi) => zoomAbout(lo, hi, about, factor, logX), (lo, hi) => zoomAbout(lo, hi, mid(y.min ?? lo, y.max ?? hi, logY), factor, logY));
		} else if ('all' in did) viewAll();
		else if ('pick' in did) {
			if (cursorX !== null) onPick?.(withinData(cursorX, view.series));
		} else {
			plot.setCursor({ left: -10, top: -10 });
			keySaid = '';
		}
	}

	function viewAll() {
		menuAt = null;
		resetZoom();
	}

	/** Lines between the major grid lines, fainter, when the grid has its minor lines. */
	function drawMinorGrid(u: uPlot) {
		if (grid !== 'minor') return;
		const ctx = u.ctx;
		const r = devicePixelRatio || 1;
		const { left, top, width, height } = u.bbox;
		ctx.save();
		ctx.strokeStyle = cssVar('--plot-grid');
		ctx.globalAlpha = 0.55;
		ctx.lineWidth = r;
		ctx.beginPath();
		([0, 1] as const).forEach((k) => {
			const key = k === 0 ? 'x' : 'y';
			const { min, max } = u.scales[key];
			if (min == null || max == null) return;
			const majors = (u.axes[k] as { _splits?: number[] })._splits ?? [];
			for (const v of minorSplits(min, max, k === 0 ? logX : logY, majors)) {
				const p = u.valToPos(v, key, true);
				if (k === 0) {
					ctx.moveTo(p, top);
					ctx.lineTo(p, top + height);
				} else {
					ctx.moveTo(left, p);
					ctx.lineTo(left + width, p);
				}
			}
		});
		ctx.stroke();
		ctx.restore();
	}

	/** The zones a response must not be in (`view.bands`), shaded under the curves: warm past an alarm limit, red over an abort and blue under one. */
	const BAND_COLORS = ZONE_COLORS;
	function drawBands(u: uPlot) {
		const bands = view.bands;
		if (!bands?.length) return;
		const ctx = u.ctx;
		const { left, top, width, height } = u.bbox;
		ctx.save();
		ctx.beginPath();
		ctx.rect(left, top, width, height);
		ctx.clip();
		// several records' zones over one another add up to one record's shade, not a solid block
		const count = zoneCount(bands);
		for (const band of bands) fillBand(u, band, stackedAlpha(band.kind, count));
		// a line past abort is marked from the abort line to the plot's edge, across its bin, as
		// the report marks it: its own side's zone, shaded again over the bin
		for (const r of shownRegions) {
			if (r.kind !== 'over' && r.kind !== 'under') continue;
			const band = bands.find((b) => b.kind === r.kind);
			if (!band) continue;
			const a = u.valToPos(r.x0, 'x', true);
			const b = u.valToPos(r.x1, 'x', true);
			ctx.save();
			ctx.beginPath();
			ctx.rect(Math.min(a, b), top, Math.max(Math.abs(b - a), 1), height);
			ctx.clip();
			fillBand(u, band, MARK_ALPHA);
			ctx.restore();
		}
		ctx.globalAlpha = 1;
		ctx.restore();
	}

	/** Shade one zone: each run of points where every edge it has is drawn, its far side the plot's own (its top, or its bottom) for a zone with one edge. */
	function fillBand(u: uPlot, band: NonNullable<SpectrumView['bands']>[number], alpha: number) {
		const ctx = u.ctx;
		const { top, height } = u.bbox;
		const usable = (values: (number | null)[] | null, i: number) => {
			if (!values) return true;
			const value = values[i];
			return value !== null && value !== undefined && Number.isFinite(value) && (!logY || value > 0);
		};
		const runs: number[][] = [];
		let run: number[] = [];
		band.x.forEach((x, i) => {
			if (x !== null && !(logX && x <= 0) && usable(band.upper, i) && usable(band.lower, i)) run.push(i);
			else if (run.length) (runs.push(run), (run = []));
		});
		if (run.length) runs.push(run);
		const at = (values: (number | null)[] | null, i: number, fallback: number) =>
			values ? u.valToPos(values[i] as number, 'y', true) : fallback;
		for (const indices of runs) {
			if (indices.length < 2) continue;
			ctx.beginPath();
			indices.forEach((i, k) => {
				const x = u.valToPos(band.x[i] as number, 'x', true);
				const y = at(band.upper, i, top);
				if (k) ctx.lineTo(x, y);
				else ctx.moveTo(x, y);
			});
			for (let k = indices.length - 1; k >= 0; k--) {
				const i = indices[k];
				ctx.lineTo(u.valToPos(band.x[i] as number, 'x', true), at(band.lower, i, top + height));
			}
			ctx.closePath();
			ctx.globalAlpha = alpha;
			ctx.fillStyle = BAND_COLORS[band.kind];
			ctx.fill();
		}
	}

	/**
	 * A decimated series' smallest values (`y_min`). In envelope mode, the band from them to the
	 * largest, under the lines. Otherwise a second line along them, in the series' color: the line
	 * along the largest alone lifted zero-mean noise off zero (shock bench, 2026-12-13: 0.13 g
	 * high). Two lines cost what two lines cost; a band, or a line through both values of every
	 * interval, covered so much of the canvas that a Recorder screen of four noisy rows fell behind
	 * the station (bench, 2026-12-13).
	 */
	function drawEnvelopes(u: uPlot) {
		if (!envelope && !lowLine) return;
		const ctx = u.ctx;
		const { left, top, width, height } = u.bbox;
		ctx.save();
		ctx.beginPath();
		ctx.rect(left, top, width, height);
		ctx.clip();
		const at = { x: (v: number) => u.valToPos(v, 'x', true), y: (v: number) => u.valToPos(v, 'y', true) };
		drawLows(ctx, styled, at, { band: envelope, logX, logY, width: (s) => s.style.width * (devicePixelRatio || 1), color: (s) => s.color ?? cssVar(s.colorVar) });
		ctx.restore();
	}

	/** Each series' marker, every few dozen pixels along it, staggered between series. */
	function drawSeriesMarkers(u: uPlot) {
		const r = devicePixelRatio || 1;
		const withMarkers = drawOrder.map((o, k) => ({ o, k })).filter(({ o }) => o.markerShape && o.shown);
		if (!withMarkers.length) return;
		const ctx = u.ctx;
		const { left, top, width, height } = u.bbox;
		const xs = u.data[0];
		ctx.save();
		ctx.beginPath();
		ctx.rect(left, top, width, height);
		ctx.clip();
		ctx.setLineDash([]);
		ctx.lineWidth = 1.5 * r;
		// filled with the plot's ground, so a mark stands off the noise of its own line
		ctx.fillStyle = plotBackground(u.root);
		withMarkers.forEach(({ o, k }, n) => {
			const col = u.data[k + 1] as (number | null)[];
			// the marks of a line that is dimmed are dimmed with it
			ctx.globalAlpha = forward === null || forward === o.index ? 1 : 0.2;
			ctx.strokeStyle = o.color ?? cssVar(o.colorVar);
			const at = markerIndices(col, (i) => u.valToPos(xs[i], 'x', true), o.markEvery ? 0 : 54 * r, o.markEvery ? 0 : (12 + ((n * 14) % 54)) * r);
			for (const i of at) {
				const y = col[i];
				if (y === null || y === undefined) continue;
				drawMarker(ctx, o.markerShape as MarkerShape, u.valToPos(xs[i], 'x', true), u.valToPos(y, 'y', true), 4.2 * r, true);
			}
		});
		ctx.restore();
	}

	/**
	 * The gap around a line drawn with a halo: its own path, wider, in the plot's background,
	 * stroked once the series before it is drawn (uPlot builds every path before it draws any),
	 * so the line stands apart from the ones under it. A line drawn first has nothing under it.
	 */
	function drawHalo(u: uPlot, si: number, ordered: typeof drawOrder) {
		const next = ordered[si];
		if (!next?.halo || !next.shown) return;
		const path = (u.series[si + 1] as { _paths?: { stroke?: unknown } | null })._paths?.stroke;
		if (!(path instanceof Path2D)) return;
		const r = devicePixelRatio || 1;
		const { left, top, width, height } = u.bbox;
		const ctx = u.ctx;
		ctx.save();
		ctx.beginPath();
		ctx.rect(left, top, width, height);
		ctx.clip();
		ctx.setLineDash([]);
		ctx.lineJoin = 'round';
		ctx.lineCap = 'round';
		ctx.lineWidth = (next.style.width + 2.5) * r;
		ctx.strokeStyle = cssVar('--bg-plot');
		ctx.stroke(path);
		ctx.restore();
	}

	/** Cursor lines and marked points, on the canvas so an image of the plot carries them. */
	function drawMarks(u: uPlot) {
		if (!marks || (!marks.lines.length && !marks.points.length)) return;
		const ctx = u.ctx;
		const r = devicePixelRatio || 1;
		const { left, top, width, height } = u.bbox;
		const ink = cssVar('--text-1');
		const halo = cssVar('--bg-plot');
		ctx.save();
		ctx.beginPath();
		ctx.rect(left, top, width, height);
		ctx.clip();
		ctx.font = `${Math.round(11 * r)}px ${cssVar('--font-mono')}`;
		// the axes leave the context aligned right: a label starts just right of its line
		ctx.textAlign = 'left';
		ctx.textBaseline = 'top';
		ctx.strokeStyle = ink;
		const shown = marks.lines
			.map((line) => ({ line, x: u.valToPos(line.x, 'x', true) }))
			.filter(({ x }) => x >= left && x <= left + width);
		const rows = labelRows(shown.map(({ x }) => x + 4 * r), shown.map(({ line }) => ctx.measureText(line.label).width), 6 * r);
		shown.forEach(({ line, x }, i) => {
			ctx.save();
			ctx.strokeStyle = ink;
			ctx.globalAlpha = 0.85;
			ctx.lineWidth = 1.2 * r;
			ctx.setLineDash(line.dash.map((d) => d * r));
			ctx.beginPath();
			ctx.moveTo(x, top);
			ctx.lineTo(x, top + height);
			ctx.stroke();
			ctx.restore();
			haloText(ctx, line.label, x + 4 * r, top + (4 + 14 * rows[i]) * r, ink, halo, r);
		});
		ctx.textBaseline = 'bottom';
		for (const p of marks.points) {
			if (logY && !(p.y > 0)) continue;
			const x = u.valToPos(p.x, 'x', true);
			const y = u.valToPos(p.y, 'y', true);
			// a triangle pointing down at the point, its label above
			ctx.beginPath();
			ctx.moveTo(x, y - 2 * r);
			ctx.lineTo(x - 4.5 * r, y - 10 * r);
			ctx.lineTo(x + 4.5 * r, y - 10 * r);
			ctx.closePath();
			ctx.fillStyle = ink;
			ctx.fill();
			haloText(ctx, p.label, x + 6 * r, y - 8 * r, ink, halo, r);
		}
		ctx.restore();
	}

	function startMarkerDrag(e: PointerEvent) {
		e.preventDefault();
		e.stopPropagation();
		const fromX = e.clientX;
		const fromY = e.clientY;
		// followed on the window: a rebuild under the drag does not end it
		const grip = window;
		markerHeld = true;
		const report = (ev: PointerEvent, done: boolean) => {
			if (!plot || !markerLine) return;
			const box = (markerLine.parentElement ?? plot.over).getBoundingClientRect();
			const x = withinData(plot.posToVal(Math.min(box.width, Math.max(0, ev.clientX - box.left)), 'x'), view.series);
			// no dead band: any movement up or down is the damping (Brandon, 2026-11-14, to try)
			const moved = { x: ev.clientX !== fromX, y: ev.clientY !== fromY };
			if (moved.x) markerLine.style.left = `${plot.valToPos(x, 'x')}px`;
			const fraction = Math.min(1, Math.max(0, (ev.clientY - box.top) / box.height));
			onMarkerDrag?.(x, fraction, moved, done);
		};
		const move = (ev: PointerEvent) => report(ev, false);
		const stop = () => {
			grip.removeEventListener('pointermove', move);
			grip.removeEventListener('pointerup', up);
			grip.removeEventListener('pointercancel', cancel);
		};
		const up = (ev: PointerEvent) => {
			stop();
			markerHeld = false;
			report(ev, true);
		};
		const cancel = () => {
			stop();
			markerHeld = false;
			placeMarker();
			onMarkerDrag?.(marker ?? 0, 0, { x: false, y: false }, true);
		};
		grip.addEventListener('pointermove', move);
		grip.addEventListener('pointerup', up);
		grip.addEventListener('pointercancel', cancel);
	}

	let guideEls: HTMLDivElement[] = [];
	/** The thin lines at `guides`, in the plot's top layer. */
	function placeGuides() {
		if (!plot) return;
		while (guideEls.length > guides.length) guideEls.pop()!.remove();
		while (guideEls.length < guides.length) {
			const el = document.createElement('div');
			el.className = 'guide';
			plot.over.appendChild(el);
			guideEls.push(el);
		}
		guides.forEach((x, i) => {
			const left = plot!.valToPos(x, 'x');
			const inside = left >= 0 && left <= plot!.over.clientWidth;
			guideEls[i].style.display = inside ? '' : 'none';
			if (inside) guideEls[i].style.left = `${left}px`;
		});
	}

	$effect(() => {
		void guides;
		placeGuides();
	});

	let handleEls: HTMLDivElement[] = [];
	/** The series' value nearest `x`, where a handle sits. */
	function handleValue(h: SpectrumHandle): number | null {
		const series = view.series[h.series];
		if (!series?.x.length) return null;
		let at = 0;
		for (let k = 1; k < series.x.length; k++) {
			if (Math.abs(series.x[k] - h.x) < Math.abs(series.x[at] - h.x)) at = k;
		}
		return series.y[at];
	}
	/** Each band's handle on its edge, in the plot's top layer. */
	function placeHandles() {
		const handles = onhandle ? (view.handles ?? []) : [];
		if (!plot) return;
		while (handleEls.length > handles.length) handleEls.pop()!.remove();
		while (handleEls.length < handles.length) {
			const el = document.createElement('div');
			el.className = 'band-handle';
			const k = handleEls.length;
			// its own drag, not the plot's zoom
			el.addEventListener('mousedown', (e) => e.stopPropagation());
			el.addEventListener('click', (e) => e.stopPropagation());
			el.addEventListener('pointerdown', (e) => startHandle(e, k));
			plot.over.appendChild(el);
			handleEls.push(el);
		}
		handles.forEach((h, k) => {
			const value = handleValue(h);
			const left = plot!.valToPos(h.x, 'x');
			const top = value === null ? -1 : plot!.valToPos(value, 'y');
			const el = handleEls[k];
			const inside = left >= 0 && left <= plot!.over.clientWidth && top >= 0 && top <= plot!.over.clientHeight;
			el.style.display = inside ? '' : 'none';
			if (!inside) return;
			el.style.left = `${left}px`;
			el.style.top = `${top}px`;
			el.title = `${h.label}: ${h.decibels >= 0 ? '+' : ''}${h.decibels.toFixed(2)} dB. Drag up or down`;
		});
	}
	function startHandle(e: PointerEvent, k: number) {
		const h = view.handles?.[k];
		const start = h && handleValue(h);
		if (!h || !start || !plot) return;
		e.preventDefault();
		e.stopPropagation();
		const el = e.currentTarget as HTMLDivElement;
		el.setPointerCapture?.(e.pointerId);
		const decibels = (ev: PointerEvent) => {
			const box = plot!.over.getBoundingClientRect();
			const y = Math.min(box.height, Math.max(0, ev.clientY - box.top));
			el.style.top = `${y}px`;
			return h.decibels + 10 * Math.log10(plot!.posToVal(y, 'y') / start);
		};
		const move = (ev: PointerEvent) => {
			el.title = `${h.label}: ${decibels(ev).toFixed(2)} dB`;
		};
		const stop = () => {
			el.removeEventListener('pointermove', move);
			el.removeEventListener('pointerup', up);
			el.removeEventListener('pointercancel', cancel);
		};
		const up = (ev: PointerEvent) => {
			stop();
			if (Math.abs(ev.clientY - e.clientY) > 3) onhandle?.(h, decibels(ev));
			else placeHandles();
		};
		const cancel = () => {
			stop();
			placeHandles();
		};
		el.addEventListener('pointermove', move);
		el.addEventListener('pointerup', up);
		el.addEventListener('pointercancel', cancel);
	}

	/** Put the marker line at `marker`, or hide it when there is none or it is off the plot. */
	/** The marker held by a drag, which a reply arriving mid-drag must not pull back. */
	let markerHeld = false;

	function placeMarker() {
		if (!plot || !markerLine || markerHeld) return;
		const left = marker === null ? -1 : plot.valToPos(marker, 'x');
		const inside = left >= 0 && left <= plot.over.clientWidth;
		markerLine.style.display = inside ? '' : 'none';
		if (inside) markerLine.style.left = `${left}px`;
	}

	$effect(() => {
		void marker;
		placeMarker();
	});

	/** How near an edge, in pixels, a press takes that edge rather than the whole span. */
	const EDGE_PX = 6;
	/** A segment's caption: its first row's distance below the plot's top, and the step to the next row, in pixels. */
	const CAPTION_TOP = 4;
	const CAPTION_ROW = 14;

	/**
	 * A draggable region pressed: the middle slides it, an edge (when the span has two) moves that
	 * edge. It follows the pointer and, on release, its new edges in x go to `onspan`.
	 */
	function startSpan(e: PointerEvent, k: number, el: HTMLDivElement, edge?: 'low' | 'high') {
		// as it is drawn: let go a moment ago, it stands at its new edges until the answer comes back
		const region = pressed(drawnRegions, regionEls.indexOf(el), shownRegions, k);
		if (!plot || !region?.drag || e.button !== 0) return;
		e.preventDefault();
		e.stopPropagation();
		const a = plot.valToPos(region.x0, 'x');
		const b = plot.valToPos(region.x1, 'x');
		// where each edge is drawn: one beyond the plot is drawn at its side, as `placeRegions` puts
		// it, and is pressed and dragged from there
		const [drawnA, drawnB] = drawnEdges(a, b, plot.under.clientWidth);
		const at = e.clientX - plot.over.getBoundingClientRect().left;
		const two = !!region.drag.high;
		// an edge is pressed on its grip; a press elsewhere on the span takes an edge it is near
		const part: DragPart = edge ?? pressedPart(at, drawnA, drawnB, two, EDGE_PX);
		const x = e.clientX;
		spanInHand = el;
		/** The span as it would be sent, let go where it stands. */
		const now = () => settled(region, part, plot!.posToVal(left, 'x'), plot!.posToVal(right, 'x'));
		let left = a;
		let right = b;
		const move = (m: PointerEvent) => {
			if (!plot) return;
			const d = m.clientX - x;
			if (part === 'move') [left, right] = [a + d, b + d];
			else if (part === 'low') left = Math.min(drawnA + d, right - 2);
			else right = Math.max(drawnB + d, left + 2);
			const ends = heldIn(region);
			if (ends) {
				// held between its ends, and saying where it stands; a span that is what is kept of a
				// record has the ends it would cut drawn as it is dragged
				const kept = heldWithin(ends, part, region, plot.posToVal(left, 'x'), plot.posToVal(right, 'x'), logX);
				[left, right] = [plot.valToPos(kept.x0, 'x'), plot.valToPos(kept.x1, 'x')];
				el.dataset.count = spanText(now(), view.x.unit, region.drag?.only);
				if (region.within) drawRegions(previewCuts(shownRegions, region.within, kept), el);
			}
			if (region.grid) {
				// the edges stop midway between lines, where the band will be read
				const on = settled(region, part, plot.posToVal(left, 'x'), plot.posToVal(right, 'x'));
				[left, right] = [plot.valToPos(on.x0, 'x'), plot.valToPos(on.x1, 'x')];
			}
			el.style.left = `${left}px`;
			el.style.width = `${right - left}px`;
			if (onspanmove) {
				const at = now();
				onspanmove(k, at.x0, at.x1);
			}
			if (region.snap) {
				// the whole frames this would leave, drawn as it is dragged, and how many
				const kept = draggedSpan(region.snap, part, region, plot.posToVal(left, 'x'), plot.posToVal(right, 'x'));
				el.dataset.count = framesText(kept.count);
				drawRegions(previewFrames(shownRegions, region.snap, kept), el);
			}
		};
		const up = () => {
			window.removeEventListener('pointermove', move);
			window.removeEventListener('pointerup', up);
			spanInHand = null;
			delete el.dataset.count;
			if (!plot || (left === a && right === b)) return drawRegions(shownRegions);
			// what was dragged to stays drawn until the answer's regions take its place, and a zoom
			// meanwhile places it at the edges it was let go at
			const at = now();
			const kept = letGo(drawnRegions, regionEls.indexOf(el), region, at);
			drawnRegions = kept.regions;
			regionEls[kept.at] = el;
			if (heldRegion === el) heldRegion = null;
			placeRegions();
			onspan?.(k, at.x0, at.x1);
		};
		window.addEventListener('pointermove', move);
		window.addEventListener('pointerup', up);
	}

	/** Whether the pointer is over one of a span's edges, where a press moves that edge alone. */
	function nearEdge(e: PointerEvent, el: HTMLDivElement): boolean {
		const box = el.getBoundingClientRect();
		return Math.min(Math.abs(e.clientX - box.left), Math.abs(e.clientX - box.right)) <= EDGE_PX;
	}

	/** The span a pointer holds, from its press to its release: a plot built again meanwhile takes it along. */
	let spanInHand: HTMLDivElement | null = null;

	/** The span being dragged, kept on the plot apart from the regions drawn under it. */
	let heldRegion: HTMLDivElement | null = null;

	/**
	 * Draw `list` as the plot's regions, in place of the ones drawn. `held` is a span being dragged:
	 * it stays as it is, and the draggable regions of `list` are left out.
	 */
	function drawRegions(list: Region[], held: HTMLDivElement | null = null) {
		if (!plot) return;
		for (const el of regionEls) if (el !== held) el.remove();
		// a span that was held through a drag is no longer among the regions drawn: it goes too
		if (heldRegion !== held) heldRegion?.remove();
		heldRegion = held;
		regionEls = [];
		drawnRegions = [];
		// beside a kept span, what is cut is dimmed over the curves, so the plot shows what is kept
		const veiled = list.some((r) => r.within);
		list.forEach((r, k) => {
			if (held && r.drag) return;
			// a line past abort with its side's zone drawn is marked on the canvas, from the abort line out
			if ((r.kind === 'over' || r.kind === 'under') && view.bands?.some((b) => b.kind === r.kind)) return;
			const el = document.createElement('div');
			el.className = `region ${r.kind}`;
			if (r.label) el.title = r.label;
			if (r.kind === 'segment') {
				// a segment is named where it is, on its caption row, so the plot reads without a key
				if (r.status) el.dataset.status = r.status;
				if (r.label) {
					const caption = document.createElement('span');
					caption.className = 'caption';
					caption.textContent = r.status === 'warn' ? `${r.label} (waits)` : r.label;
					caption.style.top = `${CAPTION_TOP + (r.level ?? 0) * CAPTION_ROW}px`;
					el.appendChild(caption);
				}
			}
			if (r.window?.length) {
				// the shading follows the window, so it shows the weight each part of the record carries;
				// where two frames overlap their shadings add
				el.classList.add('windowed');
				el.style.background = windowGradient(r.window);
				el.insertAdjacentHTML('beforeend', windowGlyph(r.window, r.level ?? 0, r.rows ?? 1));
			}
			if (r.drag?.only && onspan) {
				// one edge is dragged: it has a grip to press, and the rest of the span stays the plot's
				const side = r.drag.only;
				const grip = document.createElement('div');
				grip.className = `grip ${side}`;
				grip.title = r.label ?? '';
				grip.addEventListener('mousedown', (e) => e.stopPropagation());
				grip.addEventListener('pointerdown', (e) => startSpan(e, k, el, side));
				el.classList.add('edged');
				el.appendChild(grip);
				plot!.over.appendChild(el);
			} else if (r.drag && onspan) {
				// dragged in the top layer, so the press is the span's and not a zoom
				el.classList.add('drag');
				el.addEventListener('mousedown', (e) => e.stopPropagation());
				el.addEventListener('pointerdown', (e) => startSpan(e, k, el));
				if (r.drag.high) {
					// each edge has a grip over it, reaching past the edge as well, so a press just
					// outside an edge takes it instead of starting a zoom
					for (const side of ['low', 'high'] as const) {
						const grip = document.createElement('div');
						grip.className = `grip ${side}`;
						grip.addEventListener('mousedown', (e) => e.stopPropagation());
						grip.addEventListener('pointerdown', (e) => startSpan(e, k, el, side));
						el.appendChild(grip);
					}
					// an edge that moves alone says so under the pointer
					el.addEventListener('pointermove', (e) => el.classList.toggle('edge', e.buttons === 0 && nearEdge(e, el)));
				}
				plot!.over.appendChild(el);
			} else if (veiled && r.kind === 'cut') {
				el.classList.add('veil');
				plot!.over.appendChild(el);
			} else plot!.under.appendChild(el);
			regionEls.push(el);
			drawnRegions.push(r);
		});
		placeRegions();
	}

	/** Shade each region over the part of it on the plot. */
	function placeRegions() {
		if (!plot) return;
		const width = plot.under.clientWidth;
		drawnRegions.forEach((r, i) => {
			const el = regionEls[i];
			if (!el) return;
			const [a, b] = drawnEdges(plot!.valToPos(r.x0, 'x'), plot!.valToPos(r.x1, 'x'), width);
			el.style.display = b > a ? '' : 'none';
			el.style.left = `${a}px`;
			el.style.width = `${b - a}px`;
		});
		// names of close marks would be written over one another: a zoom brings back those left out
		const written = drawnRegions.flatMap((r, i) => {
			const el = regionEls[i]?.querySelector<HTMLElement>('.caption');
			return el && regionEls[i].style.display !== 'none' ? [{ el, row: r.level ?? 0, left: parseFloat(regionEls[i].style.left), text: el.textContent ?? '' }] : [];
		});
		namesApart(written).forEach((shown, k) => (written[k].el.style.visibility = shown ? '' : 'hidden'));
	}

	/** Put the playback line at its time, or hide it when there is none or it is off the plot. */
	function placePlayLine() {
		if (!plot || !playLine) return;
		const left = playX === null ? -1 : plot.valToPos(playX, 'x');
		const inside = left >= 0 && left <= plot.over.clientWidth;
		playLine.style.display = inside ? '' : 'none';
		if (inside) playLine.style.left = `${left}px`;
	}

	function startDrag(e: PointerEvent) {
		if (!plot || !playGroup) return;
		const line = e.currentTarget as HTMLDivElement;
		line.setPointerCapture(e.pointerId);
		dragging = true;
		const move = (ev: PointerEvent) => {
			if (!plot || !playGroup) return;
			const { min, max } = plot.scales.x;
			const x = plot.posToVal(ev.clientX - plot.over.getBoundingClientRect().left, 'x');
			playX = Math.min(Math.max(x, min ?? x), max ?? x);
			placePlayLine();
			playheads.set(playGroup, playX, paneId);
		};
		const end = () => {
			dragging = false;
			line.removeEventListener('pointermove', move);
			line.removeEventListener('pointerup', end);
			line.removeEventListener('pointercancel', end);
		};
		line.addEventListener('pointermove', move);
		line.addEventListener('pointerup', end);
		line.addEventListener('pointercancel', end);
	}

	function bindPlayhead(group: string | undefined) {
		if (group === playGroup) return;
		unsubscribePlayhead?.();
		unsubscribePlayhead = null;
		playGroup = group;
		if (!group) return;
		unsubscribePlayhead = playheads.subscribe(group, (state) => {
			// while dragging the line stays under the pointer, not on the sample playback snapped to
			if (dragging) return;
			playX = state.x;
			placePlayLine();
		});
	}

	function destroyPlot() {
		resizeObs?.disconnect();
		resizeObs = null;
		plot?.destroy();
		plot = null;
	}

	function bindCursor(link: string | undefined) {
		if (link === subscribedLink) return;
		unsubscribeCursor?.();
		unsubscribeCursor = null;
		subscribedLink = link;
		if (!link) return;
		unsubscribeCursor = cursors.subscribe(link, (state) => {
			// a pane on other lines than the one moving the cursor rests on its own nearest line
			cursorX = state.x === null || state.source === paneId ? state.x : (snapX(state.x) ?? state.x);
			if (!plot || state.source === paneId) return;
			cursorIsLocal = false;
			if (state.x === null) {
				plot.setCursor({ left: -10, top: -10 }, false);
				return;
			}
			const left = plot.valToPos(state.x, 'x');
			const inside = left >= 0 && left <= plot.bbox.width / devicePixelRatio;
			plot.setCursor({ left: inside ? left : -10, top: inside ? 10 : -10 }, false);
		});
	}

	onMount(() => {
		build();
		document.fonts?.ready.then(() => plot?.redraw(false, true));
		// the mouse model listens on the pane, axes and all, across rebuilds of the plot
		plotEl.addEventListener('keydown', onKey);
		plotEl.addEventListener('pointerdown', onPress);
		plotEl.addEventListener('wheel', onWheel, { passive: false });
		plotEl.addEventListener('contextmenu', (e) => e.preventDefault());
		const closeMenu = (e: PointerEvent | KeyboardEvent) => {
			if (!menuAt) return;
			if (e instanceof KeyboardEvent ? e.key === 'Escape' : !(e.target as HTMLElement | null)?.closest?.('.menu')) menuAt = null;
		};
		window.addEventListener('pointerdown', closeMenu, true);
		window.addEventListener('keydown', closeMenu);
		return () => {
			window.removeEventListener('pointerdown', closeMenu, true);
			window.removeEventListener('keydown', closeMenu);
		};
	});

	/**
	 * Live data is drawn at most once a frame, the newest only: a frame that arrives while the last
	 * is still being drawn replaces it. Drawn on every arrival, a screen whose plots take longer to
	 * draw than the frames take to come falls further behind the station with every frame, and its
	 * readings and buttons act on what it showed seconds ago (Recorder bench, 2026-12-13: a
	 * four-row time history on a large window ran at 75 to 95 % of the station's speed).
	 */
	let drawFrame: number | null = null;
	function updateSoon() {
		if (typeof requestAnimationFrame !== 'function') return update();
		if (drawFrame !== null) return;
		drawFrame = requestAnimationFrame(() => {
			drawFrame = null;
			update();
		});
	}

	/** The y range last held by the caller, so its release ranges y on the data again. */
	let heldY: [number, number] | null = null;

	$effect(() => {
		// Track the view, the theme and the look; rebuild or update in place.
		void view;
		void theme.version;
		void logX;
		void yFixed;
		void optionsKey;
		// a caller that holds the zoom lets go of y: range on the data, not on the range let go of
		if (onZoom && heldY && !yFixed) yRange = null;
		heldY = yFixed;
		if (plot) (live ? updateSoon() : update());
		bindCursor(view.link);
		bindPlayhead(view.link ? playheadGroup(view.link, scope) : undefined);
	});

	$effect(() => {
		void xFixed;
		untrack(applyXFixed);
	});

	// the regions change without the plot being built again, unless the window rail needs other room
	$effect(() => {
		const list = shownRegions;
		untrack(() => {
			if (!plot) return;
			if ((logY ? 0 : railShare(list)) !== builtRail) {
				yRange = null;
				build();
			} else drawRegions(list, spanInHand);
		});
	});

	const marksKey = $derived(marks ? JSON.stringify(marks) : '');
	$effect(() => {
		void marksKey;
		untrack(() => plot?.redraw(false, false));
	});

	/** The x and y ranges on screen, or null before the plot is drawn. */
	export function ranges(): { x: [number, number] | null; y: [number, number] | null } {
		const get = (key: 'x' | 'y'): [number, number] | null => {
			const sc = plot?.scales[key];
			return sc && sc.min != null && sc.max != null ? [sc.min, sc.max] : null;
		};
		return { x: get('x'), y: get('y') };
	}

	/**
	 * The regions painted on an image of the plot as they are drawn on screen, where they are
	 * elements over the canvas: a frame shaded by its window with the window on the rail, a cut
	 * shaded, a span's two edges.
	 */
	function paintRegions(ctx: CanvasRenderingContext2D, box: Area, r: number) {
		if (!plot || !drawnRegions.length) return;
		const edge = cssVar('--region-frame-edge');
		ctx.save();
		ctx.beginPath();
		ctx.rect(box.left, box.top, box.width, box.height);
		ctx.clip();
		const line = (x: number, width: number, alpha: number) => {
			ctx.globalAlpha = alpha;
			ctx.fillStyle = edge;
			ctx.fillRect(x - (width * r) / 2, box.top, width * r, box.height);
		};
		for (const region of drawnRegions) {
			const a = plot.valToPos(region.x0, 'x', true);
			const b = plot.valToPos(region.x1, 'x', true);
			if (!(b > a) || b < box.left || a > box.left + box.width) continue;
			if (region.window?.length) {
				for (const band of windowStrips(region.window)) {
					ctx.globalAlpha = band.alpha;
					ctx.fillStyle = edge;
					// whole pixels, so neighboring strips neither overlap nor leave a seam
					const from = Math.round(a + (b - a) * band.from);
					ctx.fillRect(from, box.top, Math.round(a + (b - a) * band.to) - from, box.height);
				}
				line(a, 1, 0.45);
				// its window in its slot on the rail
				const slot = glyphBox(region.level ?? 0, region.rows ?? 1);
				const top = box.top + slot.top * box.height;
				const tall = slot.height * box.height;
				const last = region.window.length - 1;
				ctx.beginPath();
				ctx.moveTo(a, top + tall);
				region.window.forEach((w, k) => ctx.lineTo(a + ((b - a) * k) / Math.max(1, last), top + tall * (1 - Math.min(1, Math.max(0, w)))));
				ctx.lineTo(b, top + tall);
				ctx.closePath();
				ctx.globalAlpha = 0.43;
				ctx.fillStyle = edge;
				ctx.fill();
				ctx.globalAlpha = 1;
				ctx.strokeStyle = edge;
				ctx.lineWidth = 1.25 * r;
				ctx.stroke();
			} else if (region.kind === 'span') {
				line(a, 1.5, 1);
				line(b, 1.5, 1);
			} else if (region.kind === 'segment') {
				ctx.globalAlpha = 1;
				ctx.fillStyle = cssVar('--region-frame');
				ctx.fillRect(a, box.top, b - a, box.height);
				if (region.status === 'fail') {
					// the hatch, as on screen: a failed segment shows without its color
					ctx.save();
					ctx.beginPath();
					ctx.rect(a, box.top, b - a, box.height);
					ctx.clip();
					ctx.globalAlpha = 0.35;
					ctx.strokeStyle = edge;
					ctx.lineWidth = r;
					for (let x = a - box.height; x < b; x += 6 * r) {
						ctx.beginPath();
						ctx.moveTo(x, box.top + box.height);
						ctx.lineTo(x + box.height, box.top);
						ctx.stroke();
					}
					ctx.restore();
				}
				line(a, 1, 1);
				line(b, 1, 1);
				if (region.label) {
					ctx.globalAlpha = 1;
					ctx.fillStyle = cssVar('--text-2');
					ctx.font = `${Math.round(11 * r)}px ${cssVar('--font-mono')}`;
					ctx.textAlign = 'left';
					ctx.textBaseline = 'top';
					ctx.fillText(region.label, a + 4 * r, box.top + (CAPTION_TOP + (region.level ?? 0) * CAPTION_ROW) * r);
				}
			} else {
				ctx.globalAlpha = 1;
				if (region.kind === 'over' || region.kind === 'under') ctx.globalAlpha = MARK_ALPHA;
				ctx.fillStyle = region.kind === 'over' || region.kind === 'under' ? BAND_COLORS[region.kind] : cssVar(region.kind === 'cut' ? '--region-cut' : '--region-frame');
				ctx.fillRect(a, box.top, b - a, box.height);
				ctx.globalAlpha = 1;
				if (region.kind === 'frame') line(a, 1, 1);
			}
		}
		ctx.restore();
	}

	/**
	 * The plot as an image: the axes and curves with the marks drawn on them, and the legend, the
	 * marks' readout and the notes drawn over it as they sit on screen (an outside legend is
	 * drawn inside, in its corner). Null before the plot is drawn.
	 */
	export function imageCanvas(): HTMLCanvasElement | null {
		if (!plot) return null;
		const src = plot.ctx.canvas;
		const out = document.createElement('canvas');
		out.width = src.width;
		out.height = src.height;
		const ctx = out.getContext('2d');
		if (!ctx) return null;
		ctx.fillStyle = plotBackground(plotEl);
		ctx.fillRect(0, 0, out.width, out.height);
		ctx.drawImage(src, 0, 0);
		const r = devicePixelRatio || 1;
		const box: Area = { left: plot.bbox.left, top: plot.bbox.top, width: plot.bbox.width, height: plot.bbox.height };
		paintRegions(ctx, box, r);
		const colors = { ink: cssVar('--text-1'), muted: cssVar('--text-2'), fill: plotBackground(plotEl), edge: cssVar('--line-2') };
		const font = `${Math.round(11 * r)}px ${cssVar('--font-ui')}`;
		if (legend !== 'off') {
			const rows: BoxRow[] = legendEntries
				.filter((e) => e.shown)
				.map((e) => ({ text: e.series.name, swatch: { color: e.color ?? cssVar(e.colorVar), dash: e.style.dash, width: e.style.width, marker: e.markerShape } }));
			drawBox(ctx, rows, legendCorner, box, colors, font, r);
		}
		if (marks?.box.length) drawBox(ctx, marks.box.map((text) => ({ text })), marksCorner, box, colors, `${Math.round(11 * r)}px ${cssVar('--font-mono')}`, r);
		for (const n of notes) drawBox(ctx, [{ text: n.text }], { x: box.left + n.fx * box.width, y: box.top + n.fy * box.height }, box, colors, font, r);
		return out;
	}

	/** How long the x range is still before the samples of the span it shows are asked for. */
	const SPAN_WAIT_MS = 150;
	/** The most points a span is asked for (the schema's ceiling). */
	const SPAN_MOST_POINTS = 65536;
	let spanTimer: ReturnType<typeof setTimeout> | null = null;
	/** The latest span asked for; an answer to an earlier one is dropped. */
	let spanAsked = 0;

	/** The x range moved: once it is still, ask for its samples (`SpectrumView.span`). */
	function askSpan() {
		if (spanTimer) clearTimeout(spanTimer);
		spanTimer = null;
		if (!baseView.span || frozen || !spanAsker()) return;
		spanTimer = setTimeout(() => void fetchSpan(), SPAN_WAIT_MS);
	}

	/**
	 * The request that drew the view, sent again with the x range shown and two points a pixel of
	 * the plot's width; its curves take the place of the view's. Shown whole, the view's own are drawn.
	 */
	async function fetchSpan() {
		spanTimer = null;
		const of = baseView;
		const source = of.span;
		const ask = spanAsker();
		if (!plot || !source || !ask) return;
		const low = plot.scales.x.min;
		const high = plot.scales.x.max;
		if (low == null || high == null || !(low < high)) return;
		const asked = ++spanAsked;
		if (showsWhole(of, low, high)) {
			spanned = null;
			return;
		}
		const points = Math.min(SPAN_MOST_POINTS, Math.max(2, Math.round(2 * (area?.width ?? plot.width))));
		try {
			const answer = await ask(source, { low, high, points });
			if (asked !== spanAsked || of !== baseView) return;
			const series = spanSeries(of, answer);
			if (series) spanned = { of, series };
		} catch {
			// the plot keeps the curves it has: the outline of the record, every extreme in it
		}
	}

	// a new view is the service's whole answer again: ask for the span a kept zoom shows
	$effect(() => {
		void baseView;
		untrack(askSpan);
	});

	onDestroy(() => {
		if (spanTimer) clearTimeout(spanTimer);
		if (drawFrame !== null) cancelAnimationFrame(drawFrame);
		// not `view`: see `cleanups.test.ts`
		if (subscribedLink) cursors.clear(subscribedLink, paneId);
		unsubscribeCursor?.();
		unsubscribePlayhead?.();
		destroyPlot();
	});

	// a cursor standing when the frames come to be dragged is taken away
	$effect(() => {
		if (!quiet) return;
		untrack(() => {
			cursorIsLocal = false;
			if (view.link) cursors.clear(view.link, paneId);
			else cursorX = null;
		});
	});

	/** Nothing while no cursor is on the plot; a dash says a line has no value where the cursor is. */
	function readoutText(v: number | null): string {
		return cursorX === null ? '' : v === null ? '-' : formatFixed(v, 4);
	}

	const xReadout = $derived(cursorX === null ? null : formatFixed(cursorX, 4));

	/** The curve chosen by name, or by a click on the plot, and the one the pointer is near. */
	let heldCurve = $state<number | null>(null);
	let pointed = $state<number | null>(null);
	/** The curve drawn forward of the others, for the marks drawn with it. */
	let forward: number | null = null;
	const NEAR_PX = 24;
	/** The curve shown that passes nearest the pointer, if one is near it. */
	function curveAt(u: uPlot, left: number, top: number): number | null {
		const x = u.posToVal(left, 'x');
		let best: number | null = null;
		let least = NEAR_PX;
		for (const e of styled) {
			const y = e.shown && !e.follows ? valueAt(e.series, x, logX, logY) : null;
			const off = y === null ? Infinity : Math.abs(u.valToPos(y, 'y') - top);
			if (off < least) [best, least] = [e.index, off];
		}
		return best;
	}
	const namedEntry = $derived(styled[heldCurve ?? pointed ?? -1] ?? null);
	$effect(() => {
		if (named) focusSeries(heldCurve ?? pointed);
	});

	/** Pointing at a legend entry brings its line forward and dims the others: a cue besides color. */
	function focusSeries(over: number | null) {
		if (!plot) return;
		const index = over ?? heldCurve;
		forward = index;
		const at = index === null ? null : drawOrder.findIndex((o) => o.index === index) + 1;
		plot.setSeries(at && at > 0 ? at : null, { focus: true });
	}

	function legendLabel(s: Series, styleName: string, shown = true) {
		return `${s.name}, ${roleWords(s.role)}, ${styleName}${shown ? '' : ', hidden'}`;
	}

	/** The series the legend lists: every one but a follower, which reads with its measurement. */
	const legendEntries = $derived(styled.filter((e) => !e.follows && e.grouped));
	/** A named legend under the plot lists this many whole; a longer one its first few, and says so. */
	const LISTED = 12;
	const FEW = 8;
	let listAll = $state(false);
	const crowded = $derived(legendEntries.filter((e) => e.crowd));
	/** One line for each look several share. */
	const crowds = $derived([...new Set(crowded.map((e) => e.crowd))].map((what) => ({ what, all: crowded.filter((e) => e.crowd === what) })));
	const apartEntries = $derived(named ? legendEntries.filter((e) => !e.crowd) : legendEntries);
	/** What the plot is of comes first and is always listed: the specification and its limits, not the many curves behind them. */
	const isSource = (e: (typeof styled)[number]) => e.series.role === 'measured' || e.series.role === 'other' || e.series.role === 'drive';
	const ownFirst = $derived(named ? [...apartEntries.filter((e) => !isSource(e)), ...apartEntries.filter(isSource)] : apartEntries);
	const listed = $derived(named && !listAll && ownFirst.length > LISTED ? ownFirst.slice(0, Math.max(FEW, ownFirst.filter((e) => !isSource(e)).length)) : ownFirst);
	/**
	 * A legend of a run's plot, or one inside a plot, with more entries than this folds to one line until opened: MIMO
	 * Mixed's 24 entries covered the plot (HMI pass, 2026-12-14). Opened, it scrolls within the plot.
	 */
	const LEGEND_FOLD = 8;
	let legendOpen = $state(false);
	const legendFolds = $derived(legendEntries.length > LEGEND_FOLD);
	/** A legend under a plot at rest that may have more rows than its box shows: it says how many it holds, and lists them all when asked. */
	const capped = $derived(!live && !named && legendFolds);
	const limitKeys = $derived(limitKey(styled));

	/** The marks' readout sits in a top corner the legend does not take. */
	const marksCorner = $derived<Corner>(legend === 'inside' && legendCorner === 'top-left' ? 'top-right' : 'top-left');

	const showHead = $derived(showTitle || copyButton || choosesX || choosesY || !!onspacing || (legend === 'outside' && readout && !live) || !!view.groups?.length);

	/** A note being dragged: where it is, as fractions of the plot area. */
	let dragNote = $state<{ id: string; fx: number; fy: number } | null>(null);
	function startNote(e: PointerEvent, n: PaneNote) {
		if (!onnote || !area || e.button !== 0) return;
		e.preventDefault();
		e.stopPropagation();
		const el = e.currentTarget as HTMLElement;
		el.setPointerCapture?.(e.pointerId);
		const box = area;
		const x0 = e.clientX;
		const y0 = e.clientY;
		const at = (ev: PointerEvent) => ({
			id: n.id,
			fx: Math.min(1, Math.max(0, n.fx + (ev.clientX - x0) / Math.max(1, box.width))),
			fy: Math.min(1, Math.max(0, n.fy + (ev.clientY - y0) / Math.max(1, box.height)))
		});
		const move = (ev: PointerEvent) => (dragNote = at(ev));
		const up = (ev: PointerEvent) => {
			el.removeEventListener('pointermove', move);
			el.removeEventListener('pointerup', up);
			el.removeEventListener('pointercancel', cancel);
			const end = at(ev);
			dragNote = null;
			if (Math.abs(ev.clientX - x0) > 2 || Math.abs(ev.clientY - y0) > 2) onnote?.(n.id, end.fx, end.fy);
		};
		const cancel = () => {
			el.removeEventListener('pointermove', move);
			el.removeEventListener('pointerup', up);
			el.removeEventListener('pointercancel', cancel);
			dragNote = null;
		};
		el.addEventListener('pointermove', move);
		el.addEventListener('pointerup', up);
		el.addEventListener('pointercancel', cancel);
	}
</script>

{#snippet swatch(e: (typeof styled)[number])}
	<svg class="swatch" viewBox="0 0 26 8" width="26" height="8" aria-hidden="true">
		<line x1="1" y1="4" x2="25" y2="4" stroke={e.color ?? `var(${e.colorVar})`} stroke-width={e.style.width + 0.4} stroke-dasharray={e.style.dash.length ? e.style.dash.join(' ') : 'none'} stroke-linecap="butt" />
		{#if e.markerShape}
			<path d={markerSvgPath(e.markerShape, 13, 4, 3)} fill="none" stroke={e.color ?? `var(${e.colorVar})`} stroke-width="1.2" />
		{/if}
	</svg>
{/snippet}

{#snippet limitsNamed(listed = false)}
	<!-- `listed`: limits that share a look have a line of their own beside this -->
	{#each listed ? limitKeys.filter((k) => !k.entry.crowd) : limitKeys as k, i (i)}
		<li>{@render swatch(k.entry)}<span class="name">{k.words}</span> <span class="style">{k.entry.styleWords}</span></li>
	{/each}
{/snippet}

{#snippet entry(e: (typeof styled)[number])}
	{@render swatch(e)}
	<span class="name">{e.series.name}</span>
	<span class="style">{e.styleWords}</span>
	{#if readout}<span class="val num">{readoutText(readouts[e.index])}</span>{/if}
{/snippet}

<div class="spectrum" class:named class:live class:quiet data-testid="view-spectrum">
	{#if showHead}
	<div class="head">
		{#if showTitle}
			<h3 class="title">{view.title}</h3>
		{/if}
		{#if legend === 'outside' && readout && !live}
		<div class="xread num" aria-live="off" class:active={xReadout !== null} class:linked={xReadout !== null && !cursorIsLocal}>
			{#if view.link}
				<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true">
					<path d="M5 7l2-2M4.2 8.8a1.8 1.8 0 01-2.5-2.5l1.4-1.4M7.8 3.2a1.8 1.8 0 012.5 2.5L8.9 7.1" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
				</svg>
			{/if}
			<span class="xlabel">{view.x.label}</span>
			<span class="xval">{xReadout ?? '-'}</span>
			<span class="xunit">{view.x.unit ?? ''}</span>
		</div>
		{/if}
		{#if view.groups?.length}
		<select class="group" data-testid="spectrum-group" aria-label="Shown" bind:value={group}>
			{#each view.groups as g, k (k)}
				<option value={k}>{g.label}</option>
			{/each}
		</select>
		{/if}
		{#if (shownGroup?.readouts ?? view.readouts)?.length}
		<span class="group-readouts">
			{#each shownGroup?.readouts ?? view.readouts ?? [] as r, k (k)}
				<span class="group-readout" data-status={r.status}>{r.label}: <b>{r.text}</b> <span class="word">{r.status}</span></span>
			{/each}
		</span>
		{/if}
		{#if onspacing}
		<div class="aq-seg sm" role="radiogroup" aria-label="Spectrum drawn on">
			<button role="radio" aria-checked={spacing === 'lines'} data-testid="spectrum-lines" title="Each spectral line" onclick={() => onspacing('lines')}>Lines</button>
			<button role="radio" aria-checked={spacing === 'bands'} data-testid="spectrum-bands" title="{bandWidth ? widthName(bandWidth) : 'Octave'} bands, the lines translucent behind" onclick={() => onspacing('bands')}>Bands</button>
		</div>
		{#if spacing === 'bands' && onbandwidth && bandWidths.length > 1}
		<select class="group" data-testid="spectrum-band-width" aria-label="Band width" title="The width of the bands drawn; the run is judged on its lines" value={bandWidth} onchange={(e) => onbandwidth(Number(e.currentTarget.value))}>
			{#each bandWidths as n (n)}
				<option value={n}>{widthName(n)}</option>
			{/each}
		</select>
		{/if}
		{/if}
		{#if choosesX || choosesY || copyButton}
		<span class="plot-tools">
		{#if choosesX}
		<LinLog label={view.x.label} log={logX} testid="spectrum-x" onpick={(log) => chooseScale(scalesAt, 'x', log)} />
		{/if}
		{#if choosesY}
		<LinLog label={view.y.label} log={logY} testid="spectrum-y" onpick={(log) => chooseScale(scalesAt, 'y', log)} />
		{/if}
		{#if copyButton}
		<CopyImage copy={copyImage} testid="spectrum-copy-image" />
		{/if}
		</span>
		{/if}
	</div>
	{/if}
	<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
	<div class="plot" bind:this={plotEl} style:min-height="{minHeight}px" tabindex="0" role="group" aria-roledescription="plot" aria-label="{view.title || view.y.label}. {PLOT_KEYS_SAID}." data-testid="spectrum-plot">
		<span class="visually-hidden" aria-live="polite">{keySaid}</span>
		{#if area}
			<div class="area" style:left="{area.left}px" style:top="{area.top}px" style:width="{area.width}px" style:height="{area.height}px">
				{#if legend === 'inside' && legendEntries.length}
					<ul class="inbox {legendCorner}" class:scrolls={legendFolds && legendOpen} aria-label="Legend" data-testid="spectrum-legend-inside">
						{#if readout}
							<li class="xline num" class:linked={xReadout !== null && !cursorIsLocal}>{view.x.label} {xReadout ?? '-'} {view.x.unit ?? ''}</li>
						{/if}
						{#if legendFolds}
							<li><button class="entry fold" aria-expanded={legendOpen} data-testid="spectrum-legend-fold" onclick={() => (legendOpen = !legendOpen)}>{legendOpen ? 'Hide legend' : `Legend, ${legendEntries.length} lines`}</button></li>
						{/if}
						{#if legendFolds && !legendOpen}{@render limitsNamed()}{/if}
						{#each legendFolds && !legendOpen ? [] : legendEntries as e (e.index)}
							<li class:off={!e.shown} title={legendLabel(e.series, e.styleWords, e.shown)} onmouseenter={() => focusSeries(e.index)} onmouseleave={() => focusSeries(null)}>
								{#if onlegend}
									<button class="entry" aria-pressed={e.shown} onclick={() => onlegend?.(e.index)}>{@render entry(e)}</button>
								{:else}
									{@render entry(e)}
								{/if}
							</li>
						{/each}
					</ul>
				{:else if legend === 'off' && keyLimits && limitKeys.length}
					<ul class="inbox {legendCorner}" aria-label="Limits" data-testid="spectrum-limit-key">
						{#if readout && xReadout !== null}<li class="xline num">{view.x.label} {xReadout} {view.x.unit ?? ''}</li>{/if}
						{@render limitsNamed()}
					</ul>
				{:else if legend === 'off' && readout && xReadout !== null}
					<div class="inbox {legendCorner} num" aria-live="off">{view.x.label} {xReadout} {view.x.unit ?? ''}</div>
				{/if}
				{#if marks?.box.length}
					<pre class="inbox marks {marksCorner} num" data-testid="spectrum-marks">{marks.box.join('\n')}</pre>
				{/if}
				{#each notes as n (n.id)}
					{@const at = dragNote?.id === n.id ? dragNote : n}
					<div class="note" class:movable={!!onnote} style:left="{at.fx * 100}%" style:top="{at.fy * 100}%" onpointerdown={(e) => startNote(e, n)} role="note" title={onnote ? 'Drag to move the note' : undefined}>{n.text}</div>
				{/each}
				{#if foot !== null && !zoomed}
					<button class="lowfoot" data-testid="spectrum-show-low" title="Some values lie far below this axis. Press to draw it down to the lowest." onclick={showAllLow}>Lower values not shown</button>
				{/if}
				{#if zoomed || held}
					<!-- pyqtgraph's A: the ranges were moved by hand, and this views all again -->
					<button class="autorange" data-testid="spectrum-view-all" title="View all (or double-click the plot)" onclick={viewAll}>View All</button>
				{/if}
			</div>
		{/if}
		{#if menuAt}
			<div class="menu" role="menu" data-testid="spectrum-menu" style:left="{menuAt.left}px" style:top="{menuAt.top}px">
				<button role="menuitem" data-testid="spectrum-menu-view-all" onclick={viewAll}>View All</button>
			</div>
		{/if}
	</div>
	<!-- under the plot, in a box of its own that scrolls: many records never push the plot away -->
	{#if legend === 'outside'}
	{#if named && (crowded.length || legendEntries.length > FEW)}
		<div class="naming" data-testid="spectrum-naming">
			{#if crowded.length}<span>{crowded.length} curves share a look.</span>{/if}
			<label>Name a curve
				<select class="field sm" bind:value={heldCurve}>
					<option value={null}>All curves</option>
					{#each legendEntries as e (e.index)}<option value={e.index}>{e.series.name}</option>{/each}
				</select>
			</label>
			<span class="which" aria-live="off">{#if namedEntry}<b>{namedEntry.series.name}</b>{heldCurve !== null ? ', held' : ''}{:else}Or point at one; a click holds it.{/if}</span>
		</div>
	{/if}
	{@const folds = live && legendFolds}
	<ul class="legend" class:open={folds && legendOpen} class:whole={capped && listAll} aria-label="Legend" data-testid="spectrum-legend">
		{#if live && readout}<li class="xline num" class:linked={xReadout !== null && !cursorIsLocal}>{view.x.label} <span class="xval">{xReadout ?? '-'}</span> {view.x.unit ?? ''}</li>{/if}
		{#if folds}
			<li><button class="entry fold" aria-expanded={legendOpen} data-testid="spectrum-legend-fold" onclick={() => (legendOpen = !legendOpen)}>{legendOpen ? 'Hide legend' : `Legend, ${legendEntries.length} lines`}</button></li>
			{#if !legendOpen}{@render limitsNamed(true)}{/if}
		{/if}
		{#if capped}
			<li class="count">{legendEntries.length} curves <button class="btn ghost sm" aria-expanded={listAll} data-testid="spectrum-legend-all" onclick={() => (listAll = !listAll)}>{listAll ? 'List Fewer' : 'List All'}</button></li>
		{/if}
		{#each crowds as { what, all }, i (i)}
			<li>{@render swatch(all[0])}<span class="name">{all.length} curves: {what}</span> <span class="style">{all[0].styleWords}</span></li>
		{/each}
		{#each folds && !legendOpen ? [] : listed as e (e.index)}
			<li class:off={!e.shown} title={legendLabel(e.series, e.styleWords, e.shown)} onmouseenter={() => focusSeries(e.index)} onmouseleave={() => focusSeries(null)}>
				{#if onlegend}
					<button class="entry" aria-pressed={e.shown} onclick={() => onlegend?.(e.index)}>{@render entry(e)}</button>
				{:else}
					{@render entry(e)}
				{/if}
			</li>
		{/each}
		{#if named && (listAll || listed.length < apartEntries.length)}
			<li>{listAll ? '' : `${listed.length} of ${apartEntries.length} curves listed.`} <button class="btn ghost sm" data-testid="spectrum-legend-all" onclick={() => (listAll = !listAll)}>{listAll ? 'List fewer' : 'List all'}</button></li>
		{/if}
	</ul>
	{/if}
</div>

<style>
	.group {
		flex: none;
		max-width: 18em;
		font-size: var(--text-2xs, 11px);
	}

	.group-readouts {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 10px;
		font-size: var(--text-2xs, 11px);
		color: var(--text-2);
	}

	.group-readout[data-status='fail'] b,
	.group-readout[data-status='fail'] .word {
		color: var(--status-fail);
	}

	.group-readout[data-status='warn'] .word {
		color: var(--status-warn);
	}

	.group-readout .word {
		color: var(--status-info);
	}

	.spectrum {
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 0;
		min-width: 0;
	}

	.head {
		display: flex;
		flex: none;
		flex-wrap: wrap;
		align-items: baseline;
		gap: var(--sp-3);
		padding: 0 var(--sp-1) var(--sp-1);
		min-height: 22px;
	}

	/* its own width first, so the toolbar goes to a line below before the title is cut */
	.title {
		flex: 1 1 auto;
		min-width: 0;
		max-width: 100%;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
		color: var(--text-1);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	/* the reading is what goes to the right, its tools beside it */
	.xread ~ .plot-tools {
		margin-left: 0;
	}

	.xread {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		margin-left: auto;
		font-size: var(--text-xs);
		color: var(--text-4);
		white-space: nowrap;
	}

	.xread.active {
		color: var(--text-2);
	}

	.xread.linked .xval {
		color: var(--blue-1);
	}

	.xread svg {
		color: var(--text-3);
		align-self: center;
	}

	.xlabel {
		font-family: var(--font-ui);
	}

	.xval {
		min-width: 6ch;
		text-align: right;
		color: var(--text-1);
	}

	.xread:not(.active) .xval {
		color: var(--text-4);
	}

	.legend {
		display: flex;
		flex-wrap: wrap;
		gap: 2px var(--sp-4);
		/* never squeezed under its cap by the plot's least height, or a second row went with no sign of it */
		flex: none;
		/* about six rows, a level with its four limits in one column, and never more than a third of
		   the pane, though four rows always show: the rest scrolls, so a plot of many records keeps
		   its room */
		max-height: max(min(33%, 7.5rem), 5.75rem);
		overflow-y: auto;
		/* the bar base.css draws, which stays in sight: a thin one hides on a Mac until it is moved */
		scrollbar-width: auto;
		scrollbar-color: auto;
		margin: 0;
		padding: var(--sp-2) var(--sp-1) 0;
		list-style: none;
		font-size: var(--text-xs);
	}

	/* a run's plots are small and many: two rows, and the rest scrolls */
	.live .legend {
		gap: 0 var(--sp-3);
		max-height: 42px;
		/* a row of it where several plots share a pane: the plot under the pointer keeps its height */
		flex: 0 1 auto;
		min-height: 18px;
		padding: 2px var(--sp-2) 3px;
		font-size: var(--text-2xs);
	}

	.live .legend.open {
		max-height: 50%;
	}

	.live .legend .xline {
		color: var(--text-2);
	}

	.legend .fold {
		font-weight: var(--weight-strong);
	}

	.legend.whole {
		max-height: none;
	}

	.legend .count {
		flex: 0 0 100%;
	}

	/* named: nothing is cut or scrolled out of sight, and the plot keeps its height */
	.named .legend {
		/* columns, each filled from the top before the next, so that the curves are read down in
		   their order; each has room for a name, a style with its mark, and the reading */
		display: block;
		columns: 270px;
		column-gap: var(--sp-4);
		flex: none;
		max-height: none;
		overflow: visible;
	}

	/* one curve has the width of the plot for its name */
	.named .legend:has(li:only-child) {
		columns: auto;
	}

	.named .legend li {
		display: flex;
		padding-bottom: 2px;
		break-inside: avoid;
	}

	.named .legend .name {
		white-space: normal;
		overflow-wrap: anywhere;
	}

	.named .title {
		flex: 1 1 320px;
		overflow: visible;
		white-space: normal;
	}

	.named .plot {
		flex: 1 0 auto;
	}

	.naming {
		display: flex;
		flex: none;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px var(--sp-3);
		padding: var(--sp-2) var(--sp-1) 0;
		color: var(--text-2);
		font-size: var(--text-xs);
	}

	.naming select {
		width: auto;
		max-width: 100%;
	}

	.which {
		min-width: 20ch;
	}

	.which b {
		color: var(--text-1);
	}

	.legend li {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		min-width: 0;
	}

	.swatch {
		flex: none;
	}

	.name {
		color: var(--text-1);
		white-space: nowrap;
	}

	.style {
		color: var(--text-3);
		font-size: var(--text-2xs);
		white-space: nowrap;
	}

	.val {
		flex: none;
		min-width: 7.5ch;
		white-space: nowrap;
		color: var(--text-2);
		text-align: right;
	}

	.plot {
		position: relative;
		flex: 1;
		min-height: 0;
		background: var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
		overflow: hidden;
	}

	.plot:focus-visible {
		outline-offset: -2px;
	}

	.plot :global(.uplot) {
		font-family: var(--font-mono);
		position: absolute;
		inset: 0;
	}

	.plot :global(.playline) {
		--handle: var(--series-picked);
		position: absolute;
		top: 0;
		bottom: 0;
		width: 14px;
		transform: translateX(-50%);
		cursor: ew-resize;
		z-index: 1;
	}

	/* the overlay's orange: the time the shape view beside it shows */
	.plot :global(.playline)::before {
		content: '';
		position: absolute;
		top: 0;
		bottom: 0;
		left: 6px;
		width: 2px;
		background: var(--handle);
	}

	.plot :global(.band-handle) {
		position: absolute;
		width: 12px;
		height: 12px;
		margin: -6px 0 0 -6px;
		border-radius: 50%;
		border: 2px solid var(--accent);
		background: var(--bg-1);
		cursor: ns-resize;
		pointer-events: auto;
		touch-action: none;
		z-index: 2;
	}

	.plot :global(.region) {
		position: absolute;
		top: 0;
		bottom: 0;
		pointer-events: none;
	}

	.plot :global(.region.frame) {
		background: var(--region-frame);
		border-left: 1px solid var(--region-frame-edge);
	}

	/* a windowed frame's shading is its window's gradient, set on the element */
	.plot :global(.region.frame.windowed) {
		border-left-color: color-mix(in srgb, var(--region-frame-edge) 45%, transparent);
	}

	/* a frame's window in its slot on the rail along the top */
	.plot :global(.region .glyph) {
		position: absolute;
		left: 0;
		width: 100%;
		overflow: visible;
	}

	.plot :global(.region .glyph path) {
		fill: color-mix(in srgb, var(--region-frame-edge) 43%, transparent);
		stroke: var(--region-frame-edge);
		stroke-width: 1.25;
		vector-effect: non-scaling-stroke;
	}

	.plot :global(.region.cut) {
		background: var(--region-cut);
	}

	/* the ends a kept span cuts, over the curves: they fade toward the plot's background */
	.plot :global(.region.cut.veil) {
		background: color-mix(in srgb, var(--bg-plot) 62%, transparent);
	}

	/* a line outside an abort limit, across its bin: red over, blue under */
	.plot :global(.region.over) {
		background: color-mix(in srgb, var(--series-abort) 45%, transparent);
	}

	.plot :global(.region.under) {
		background: color-mix(in srgb, var(--series-abort-low) 45%, transparent);
	}

	/* a segment judged on its own: shaded, both edges drawn, its name and verdict written in it */
	.plot :global(.region.segment) {
		background: var(--region-frame);
		border-left: 1px solid var(--region-frame-edge);
		border-right: 1px solid var(--region-frame-edge);
	}

	.plot :global(.region.segment[data-status='fail']) {
		background:
			repeating-linear-gradient(-45deg, color-mix(in srgb, var(--region-frame-edge) 35%, transparent) 0 1px, transparent 1px 6px),
			var(--region-frame);
	}

	/* one that waits for an answer: its edges broken, so it shows without its color */
	.plot :global(.region.segment[data-status='warn']) {
		border-left-style: dashed;
		border-right-style: dashed;
	}

	/* the name runs past a short segment's right edge, over the plot, and is never cut */
	.plot :global(.region.segment .caption) {
		position: absolute;
		left: 4px;
		font-size: 11px;
		line-height: 1;
		white-space: nowrap;
		font-family: var(--font-mono);
		color: var(--text-2);
	}

	.plot :global(.region.span) {
		border-left: 1.5px solid var(--region-frame-edge);
		border-right: 1.5px solid var(--region-frame-edge);
	}

	.plot :global(.region.drag) {
		pointer-events: auto;
		cursor: grab;
	}

	/* how many frames a drag would leave, or where a kept span stands, said on the span while it is dragged */
	.plot :global(.region.drag[data-count]::after),
	.plot :global(.region.edged[data-count]::after) {
		content: attr(data-count);
		position: absolute;
		left: 50%;
		bottom: 10px;
		translate: -50% 0;
		padding: 2px 8px;
		font-family: var(--font-mono);
		font-size: var(--text-xs);
		white-space: nowrap;
		color: var(--text-1);
		background: color-mix(in srgb, var(--bg-1) 90%, transparent);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm, 4px);
	}

	.plot :global(.region.drag.edge) {
		cursor: ew-resize;
	}

	/* the one edge of a span that is dragged: a strip to press over the edge, with a tab on it to see */
	.plot :global(.region .grip) {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 14px;
		pointer-events: auto;
		cursor: ew-resize;
	}

	.plot :global(.region .grip.low) {
		left: -7px;
	}

	.plot :global(.region .grip.high) {
		right: -7px;
	}

	/* every line dragged across the plot (a span's edge, the cursor, the playback line) has the
	   same tab at its middle, so each reads as a thing to take hold of, in the line's own color */
	.plot :global(.region .grip::after),
	.plot :global(.marker-grip::after),
	.plot :global(.playline::after) {
		content: '';
		position: absolute;
		left: 3px;
		top: calc(50% - 16px);
		width: 6px;
		height: 32px;
		border-radius: 3px;
		background: var(--handle, var(--region-frame-edge));
		border: 1px solid var(--line-2);
	}

	.plot :global(.region .grip:hover::after),
	.plot :global(.marker-grip:hover::after),
	.plot :global(.playline:hover::after) {
		background: color-mix(in srgb, var(--handle, var(--region-frame-edge)) 65%, white);
	}

	.plot :global(.region.drag:hover) {
		background: var(--region-frame);
	}

	/* a 14px strip centered on the 2px line, as a span's grip is */
	.plot :global(.marker-grip) {
		position: absolute;
		top: 0;
		bottom: 0;
		left: -8px;
		width: 14px;
		cursor: ew-resize;
		pointer-events: auto;
		touch-action: none;
	}

	.plot :global(.marker-grip.damping) {
		cursor: move;
	}

	.plot :global(.guide) {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 0;
		border-left: 1px dotted var(--text-3);
		pointer-events: none;
	}

	.plot :global(.marker) {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 0;
		border-left: 1px dashed var(--text-2);
		pointer-events: none;
	}

	.plot :global(.marker.draggable) {
		--handle: #e5534b;
		margin-left: -1px;
		border-left: 2px solid var(--handle);
	}

	.spectrum.quiet .plot :global(.u-cursor-x),
	.spectrum.quiet .plot :global(.u-cursor-y),
	.spectrum.quiet .plot :global(.u-cursor-pt) {
		display: none;
	}

	.plot :global(.u-cursor-x) {
		border-right: 1px solid var(--plot-cursor);
	}

	.plot :global(.u-select) {
		background: var(--blue-weak);
		border-left: 1px solid var(--blue-line);
		border-right: 1px solid var(--blue-line);
	}

	.plot :global(.u-over) {
		cursor: crosshair;
	}

	.legend li.off,
	.inbox li.off {
		opacity: 0.45;
	}

	.legend li.off .name,
	.inbox li.off .name {
		text-decoration: line-through;
	}

	.entry {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		min-width: 0;
		padding: 0 2px;
		font: inherit;
		color: inherit;
		background: none;
		border: 0;
		border-radius: var(--radius-sm);
		cursor: pointer;
	}

	.entry:hover {
		background: var(--bg-3);
	}

	.entry:focus-visible {
		outline: 1px solid var(--focus);
	}

	/* The plot's drawing area: the legend, readouts and notes sit over it */
	.area {
		position: absolute;
		z-index: 2;
		pointer-events: none;
		container-type: size;
	}

	.autorange {
		position: absolute;
		left: 2px;
		bottom: 2px;
		width: 18px;
		height: 18px;
		padding: 0;
		font-size: var(--text-2xs, 11px);
		font-weight: 600;
		color: var(--text-2);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: 4px;
		pointer-events: auto;
		cursor: pointer;
	}

	.lowfoot {
		position: absolute;
		right: 4px;
		bottom: 4px;
		padding: 1px 6px;
		font-size: var(--text-xs);
		color: var(--text-2);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: 4px;
		pointer-events: auto;
		cursor: pointer;
	}

	.lowfoot:hover {
		color: var(--text-1);
		background: var(--bg-3);
	}

	.autorange:hover {
		color: var(--text-1);
		background: var(--bg-3);
	}

	.menu {
		position: absolute;
		z-index: 5;
		display: flex;
		flex-direction: column;
		min-width: 110px;
		padding: 3px;
		background: var(--bg-1);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-md);
		box-shadow: 0 6px 18px rgb(0 0 0 / 0.35);
	}

	.menu button {
		padding: 4px var(--sp-2);
		font-size: var(--text-xs);
		text-align: left;
		color: var(--text-1);
		background: transparent;
		border: 0;
		border-radius: 4px;
		cursor: pointer;
	}

	.menu button:hover {
		background: var(--bg-3);
	}

	.inbox {
		position: absolute;
		max-width: calc(100% - 12px);
		max-height: calc(100% - 12px);
		overflow: hidden;
		margin: 0;
		padding: 4px 6px;
		list-style: none;
		font-size: var(--text-2xs);
		color: var(--text-2);
		background: color-mix(in srgb, var(--bg-plot) 88%, transparent);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm);
		pointer-events: auto;
	}

	.inbox.scrolls {
		overflow-y: auto;
	}

	.inbox .fold {
		font-weight: 600;
	}

	.inbox li {
		display: flex;
		align-items: center;
		gap: 6px;
		min-width: 0;
		min-height: 16px;
		white-space: nowrap;
	}

	.inbox .name {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.inbox .entry {
		min-width: 0;
		max-width: 100%;
	}

	/* a narrow plot keeps the swatch, which draws the dash and the marker, and drops their words */
	@container (max-width: 300px) {
		.inbox .style {
			display: none;
		}
	}

	@container (max-width: 180px) {
		.inbox .val {
			display: none;
		}
	}

	/* a plot too short to hold a box over its lines (a lane) keeps its lines clear */
	@container (max-height: 90px) {
		.inbox {
			display: none;
		}
	}

	.inbox .val {
		margin-left: auto;
		min-width: 7ch;
	}

	.inbox .xline {
		color: var(--text-1);
	}

	.inbox .xline.linked {
		color: var(--blue-1);
	}

	.inbox.top-left {
		top: 6px;
		left: 6px;
	}

	.inbox.top-right {
		top: 6px;
		right: 6px;
	}

	.inbox.bottom-left {
		bottom: 6px;
		left: 6px;
	}

	.inbox.bottom-right {
		bottom: 6px;
		right: 6px;
	}

	.inbox.marks {
		overflow: auto;
		white-space: pre;
		line-height: 16px;
		color: var(--text-1);
		font-family: var(--font-mono);
	}

	.note {
		position: absolute;
		max-width: 40%;
		/* a word wider than that keeps its box around it */
		min-width: min-content;
		padding: 2px 6px;
		font-size: var(--text-xs);
		color: var(--text-1);
		background: color-mix(in srgb, var(--bg-plot) 88%, transparent);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm);
		white-space: pre-wrap;
		pointer-events: auto;
		touch-action: none;
	}

	.note.movable {
		cursor: move;
	}
</style>
