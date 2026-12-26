<script lang="ts">
	/**
	 * A coherence as a map: frequency across, a row per channel, the coherence as color from 0 to 1,
	 * as the report's coherence figure reads. The service sends every line and its bin's edges; each
	 * is drawn across its own bin, on a frequency axis made linear or log here and kept for coherences
	 * (`plotScales`). Where one pixel holds several lines it shows the lowest of them, so a dip in
	 * coherence is never hidden by its neighbors. Pointing at a cell reads its channel, line and
	 * value. A phase is drawn too, from -180 to 180 degrees: its size as the color and its sign as a
	 * hatch, so that the two ends, which are one phase, meet; a pixel of several lines shows the one
	 * at its middle.
	 */
	import type { HeatmapView } from '$lib/protocol/types';
	import { cssVar, theme } from '$lib/theme/theme.svelte';
	import { niceTicks } from './axes';
	import { binEdges, drawnLines, frequencyAt, lineAt, place } from './coherenceMap';
	import { formatFixed, formatTick } from './format';
	import { labelStride } from './heatmap';
	import { logTicks } from './logTicks';
	import { chooseScale, scaleChoice, scaleKey } from './plotScales.svelte';
	import { sequentialCss, sequentialGradient, sequentialRgb } from './scales';

	interface Props {
		view: HeatmapView;
		showTitle?: boolean;
		minHeight?: number;
		/** What is plotted, as its choice of scales is kept: the kinds of the objects selected. */
		scaleOf?: string;
		/** A row pressed. */
		onrow?: (row: number) => void;
	}
	let { view, showTitle = true, minHeight = 240, scaleOf, onrow }: Props = $props();

	/** The negative half of a phase's scale, hatched as its cells are. */
	const HATCH = 'repeating-linear-gradient(135deg, var(--text-2) 0 1px, transparent 1px 5px) left / 50% 100% no-repeat';
	const RIGHT = 12;
	const AXIS = 34;

	let canvas = $state<HTMLCanvasElement | null>(null);
	let width = $state(0);
	let height = $state(0);
	/** The rows' names whole, up to a third of the pane. */
	const LEFT = $derived(Math.min(Math.max(112, 18 + 7 * Math.max(0, ...view.rows.ticks.map((name) => name.length))), Math.max(112, width / 3)));
	let cursor = $state<{ row: number; line: number } | null>(null);

	const phase = $derived(view.value.unit === '°');
	const rows = $derived(view.rows.ticks.length);
	const lines = $derived(view.x_values.length);
	const edges = $derived(binEdges(view));
	const scalesAt = $derived(scaleKey(scaleOf ?? 'coherence', view.x.unit ?? ''));
	const logX = $derived(scaleChoice(scalesAt).x ?? view.x.scale === 'log');
	const drawn = $derived(drawnLines(edges, logX));
	const lo = $derived(drawn ? edges[drawn.first] : 1);
	const hi = $derived(drawn ? edges[drawn.last + 1] : 10);
	const plotW = $derived(Math.max(1, width - LEFT - RIGHT));
	const plotH = $derived(Math.max(1, height - AXIS));
	const rowPx = $derived(rows ? plotH / rows : plotH);
	const tk = $derived<'light' | 'dark'>(theme.resolved);
	const unit = $derived(view.x.unit ? ` ${view.x.unit}` : '');

	const reading = $derived.by(() => {
		if (!cursor) return null;
		const v = view.values[cursor.row * lines + cursor.line];
		return {
			label: view.rows.ticks[cursor.row],
			f: view.x_values[cursor.line],
			value: Number.isFinite(v) ? `${formatFixed(v, 3)}${phase ? '°' : ''}` : 'none'
		};
	});

	$effect(() => {
		// redrawn when the data, the size, the scale or the theme changes
		void [view, width, height, logX, tk, cursor];
		draw();
	});

	function draw() {
		if (!canvas || !width || !height) return;
		const dpr = Math.min(2, devicePixelRatio || 1);
		canvas.width = Math.round(width * dpr);
		canvas.height = Math.round(height * dpr);
		canvas.style.width = `${width}px`;
		canvas.style.height = `${height}px`;
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		ctx.setTransform(1, 0, 0, 1, 0, 0);
		ctx.clearRect(0, 0, canvas.width, canvas.height);
		if (drawn && rows) {
			// one column of device pixels at a time: the lowest coherence of the lines it holds
			const cols = Math.max(1, Math.round(plotW * dpr));
			const tall = Math.max(1, Math.round(plotH * dpr));
			const image = ctx.createImageData(cols, tall);
			const out = image.data;
			const rowOf = new Int32Array(tall);
			for (let y = 0; y < tall; y++) rowOf[y] = Math.min(rows - 1, Math.floor((y / tall) * rows));
			const rgb = [0, 0, 0];
			const column = new Float64Array(rows);
			for (let c = 0; c < cols; c++) {
				const a = lineAt(frequencyAt(c, lo, hi, logX, cols), edges);
				const b = lineAt(frequencyAt(c + 1, lo, hi, logX, cols), edges);
				const first = Math.max(drawn.first, a ?? drawn.first);
				const last = Math.min(drawn.last, b ?? drawn.last);
				for (let r = 0; r < rows; r++) {
					if (phase) {
						const mid = lineAt(frequencyAt(c + 0.5, lo, hi, logX, cols), edges);
						column[r] = mid === null || mid < drawn.first ? Number.NaN : view.values[r * lines + mid];
						continue;
					}
					let low = Number.NaN;
					for (let i = first; i <= last; i++) {
						const v = view.values[r * lines + i];
						if (Number.isFinite(v) && !(v >= low)) low = v;
					}
					column[r] = low;
				}
				for (let y = 0; y < tall; y++) {
					const v = column[rowOf[y]];
					const p = (y * cols + c) * 4;
					const ok = sequentialRgb(phase ? Math.abs(v) / 180 : v, tk, rgb);
					if (phase && v < 0 && hatched(c, y, dpr)) sequentialRgb(v > -90 ? 1 : 0, tk, rgb);
					out[p] = rgb[0];
					out[p + 1] = rgb[1];
					out[p + 2] = rgb[2];
					out[p + 3] = ok ? 255 : 0;
				}
			}
			ctx.putImageData(image, Math.round(LEFT * dpr), 0);
		}
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		const text1 = cssVar('--text-1');
		const text2 = cssVar('--text-2');
		const text3 = cssVar('--text-3');
		const line = cssVar('--line-2');
		const fontUi = cssVar('--font-ui');
		const fontMono = cssVar('--font-mono');
		// the channels down the left, as many as fit without overlapping, and the one pointed at
		const stride = labelStride(rowPx, 12);
		// where rows are thinner than a name, the first named is one the top does not cut
		const from = stride >> 1;
		ctx.textBaseline = 'middle';
		ctx.textAlign = 'right';
		for (let r = 0; r < rows; r++) {
			const pointed = cursor?.row === r;
			if (r % stride !== from && !pointed) continue;
			ctx.font = `${pointed ? 640 : 400} 11.5px ${fontUi}`;
			ctx.fillStyle = pointed ? text1 : text2;
			ctx.fillText(fit(ctx, view.rows.ticks[r], LEFT - 12), LEFT - 6, (r + 0.5) * rowPx);
		}
		// the frequency axis
		ctx.strokeStyle = line;
		ctx.beginPath();
		ctx.moveTo(LEFT, plotH + 0.5);
		ctx.lineTo(LEFT + plotW, plotH + 0.5);
		ctx.stroke();
		const ticks = logX ? logTicks(lo, hi, plotW / Math.log10(hi / lo) > 160 ? [1, 2, 5] : undefined) : niceTicks(lo, hi, Math.max(2, Math.floor(plotW / 90))).values;
		ctx.font = `10.5px ${fontMono}`;
		ctx.fillStyle = text3;
		ctx.textAlign = 'center';
		ctx.textBaseline = 'top';
		// a label that would run into the one before it is left off; its tick stays
		let clear = -Infinity;
		for (const t of ticks) {
			if (!(t >= lo && t <= hi)) continue;
			const x = LEFT + place(t, lo, hi, logX, plotW);
			ctx.beginPath();
			ctx.moveTo(x + 0.5, plotH);
			ctx.lineTo(x + 0.5, plotH + 4);
			ctx.stroke();
			const text = formatTick(t);
			const half = ctx.measureText(text).width / 2;
			if (x - half < clear + 6) continue;
			ctx.fillText(text, x, plotH + 6);
			clear = x + half;
		}
		ctx.font = `11px ${fontUi}`;
		ctx.fillStyle = text2;
		ctx.fillText(`${view.x.label}${view.x.unit ? ` (${view.x.unit})` : ''}`, LEFT + plotW / 2, plotH + 19);
		// the cell pointed at, outlined
		if (cursor && drawn && cursor.line >= drawn.first) {
			const x0 = LEFT + place(Math.max(lo, edges[cursor.line]), lo, hi, logX, plotW);
			const x1 = LEFT + place(Math.min(hi, edges[cursor.line + 1]), lo, hi, logX, plotW);
			ctx.strokeStyle = text1;
			ctx.strokeRect(x0 - 0.5, cursor.row * rowPx + 0.5, Math.max(2, x1 - x0) + 1, Math.max(2, rowPx - 1));
		}
	}

	/** Whether a device pixel is on a line of the hatch that marks a negative phase. */
	const hatched = (x: number, y: number, dpr: number) => (x + y) % Math.round(5 * dpr) < dpr;

	function fit(ctx: CanvasRenderingContext2D, s: string, w: number): string {
		if (ctx.measureText(s).width <= w) return s;
		let t = s;
		while (t.length > 1 && ctx.measureText(`${t}...`).width > w) t = t.slice(0, -1);
		return `${t}...`;
	}

	function onPress(e: MouseEvent) {
		onMove(e);
		if (cursor) onrow?.(cursor.row);
	}

	function onMove(e: MouseEvent) {
		if (!canvas || !drawn) return;
		const box = canvas.getBoundingClientRect();
		const x = e.clientX - box.left - LEFT;
		const y = e.clientY - box.top;
		if (x < 0 || x >= plotW || y < 0 || y >= plotH) {
			cursor = null;
			return;
		}
		const at = lineAt(frequencyAt(x, lo, hi, logX, plotW), edges);
		cursor = at === null ? null : { row: Math.min(rows - 1, Math.floor(y / rowPx)), line: Math.max(drawn.first, at) };
	}
</script>

<div class="map" data-testid="coherence-map" data-rows={rows} data-lines={lines} style:min-height="{minHeight}px">
	<div class="head">
		{#if showTitle}<span class="title">{view.title}</span>{/if}
		<div class="readout num" aria-live="polite" data-testid="coherence-map-readout">
			{#if reading}
				<span class="who">{reading.label}</span>
				<span>{formatFixed(reading.f, 5)}{unit}</span>
				<span>{view.value.label} {reading.value}</span>
			{:else}
				<span class="dim">Point at a cell to read it.</span>
			{/if}
		</div>
		<div class="legend" aria-label="{view.value.label} scale" data-testid="coherence-map-legend">
			{#if phase}
				<div class="scale">
					<span class="bar" style:background="{HATCH}, linear-gradient(to right, {sequentialCss(1, tk)}, {sequentialCss(0, tk)} 50%, {sequentialCss(1, tk)})"></span>
					<span class="marks">{#each [-180, -90, 0, 90, 180] as v (v)}<span class="lab">{v}°</span>{/each}</span>
				</div>
				<span>hatched: negative</span>
			{:else}
				<div class="scale">
					<span class="bar" style:background={sequentialGradient(tk)}></span>
					<span class="marks">{#each [0, 0.25, 0.5, 0.75, 1] as v (v)}<span class="lab">{v}</span>{/each}</span>
				</div>
			{/if}
		</div>
		<div class="seg" role="radiogroup" aria-label="{view.x.label} scale">
			<span class="lbl">{view.x.label}</span>
			<button role="radio" aria-checked={!logX} class:on={!logX} data-testid="coherence-map-x-linear" title="Linear {view.x.label.toLowerCase()} axis" onclick={() => chooseScale(scalesAt, 'x', false)}>Lin</button>
			<button role="radio" aria-checked={logX} class:on={logX} data-testid="coherence-map-x-log" title="Log {view.x.label.toLowerCase()} axis" onclick={() => chooseScale(scalesAt, 'x', true)}>Log</button>
		</div>
	</div>
	<div class="body" bind:clientWidth={width} bind:clientHeight={height}>
		{#if drawn}
			<canvas bind:this={canvas} aria-label="{view.title}: {rows} {phase || onrow ? 'pairs' : 'channels'} against {view.x.label.toLowerCase()}, {view.value.label.toLowerCase()} as {phase ? 'shade, hatched where negative' : 'color from 0 to 1'}" data-testid="coherence-map-canvas" class:pick={!!onrow} onclick={onPress} onmousemove={onMove} onmouseleave={() => (cursor = null)}></canvas>
		{:else}
			<p class="empty">{#if edges.length}No line of this {view.value.label.toLowerCase()} lies above zero frequency, so a log axis has nothing to draw. Choose Lin.{:else}This {view.value.label.toLowerCase()} is of one line alone, which has no width to draw across.{/if}</p>
		{/if}
	</div>
</div>

<style>
	.map {
		display: flex;
		flex: 1;
		flex-direction: column;
		height: 100%;
		padding: var(--sp-2);
		background: var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px var(--sp-4);
		min-height: 26px;
		padding: 0 4px 6px;
	}

	.title {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.readout {
		display: flex;
		/* a line of its own where the legend leaves no room beside it */
		flex: 1 1 200px;
		flex-wrap: wrap;
		gap: 4px 14px;
		min-width: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.readout .who {
		font-family: var(--font-ui);
		font-weight: var(--weight-strong);
	}

	.readout .dim {
		font-family: var(--font-ui);
		color: var(--text-3);
	}

	.legend {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.scale {
		display: grid;
		gap: 1px;
	}

	.marks {
		display: flex;
		justify-content: space-between;
	}

	.legend .bar {
		width: 170px;
		height: 10px;
		border: 1px solid var(--line-2);
		border-radius: 2px;
	}

	.legend .lab {
		font-family: var(--font-mono);
	}

	.seg {
		display: inline-flex;
		flex: none;
		align-items: center;
		padding: 2px;
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.seg .lbl {
		padding: 0 var(--sp-2) 0 var(--sp-1);
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.seg button {
		height: 20px;
		padding: 0 var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
		background: transparent;
		border: 0;
		border-radius: 4px;
	}

	.seg button.on {
		color: var(--text-1);
		background: var(--bg-4);
		box-shadow: inset 0 0 0 1px var(--line-3);
	}

	.body {
		position: relative;
		flex: 1;
		min-height: 0;
	}

	.body canvas {
		position: absolute;
		inset: 0;
		display: block;
	}

	.body canvas.pick {
		cursor: pointer;
	}

	.empty {
		padding: var(--sp-4);
		font-size: var(--text-sm);
		color: var(--text-3);
	}
</style>
