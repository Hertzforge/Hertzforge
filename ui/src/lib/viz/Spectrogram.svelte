<script lang="ts">
	/**
	 * A live spectrogram: one channel's spectra over the last seconds, frequency across, the newest
	 * at the bottom and older ones moving up as time comes in. Drawn as a map, its color the level,
	 * as a waterfall, one trace a spectrum with the newest in front, or as a surface that turns in
	 * three dimensions (`Spectrogram3d`, loaded when first drawn). The color scale is ordered
	 * by lightness, and the cursor reads the level's number, so nothing rests on hue. The arrow
	 * keys move the cursor.
	 */
	import type { SpectrogramView } from '$lib/protocol/types';
	import { cssVar, theme } from '$lib/theme/theme.svelte';
	import { onDestroy } from 'svelte';
	import { colormap, colormapGradient } from './colormap';
	import { plotBackground } from './copyImage';
	import { formatNumber, formatTick } from './format';
	import type Spectrogram3d from './Spectrogram3d.svelte';
	import { axisTicks } from './waterfall';
	import { acrossOf, columnAt, fractionOf, hzAt, levelFraction, levelScale, mapPixels, pixelColumns, pixelLevel, rowAt, waterfallRows } from './spectrogram';

	interface Props {
		view: SpectrogramView;
		as?: 'map' | 'waterfall' | 'surface';
		showTitle?: boolean;
		/** Null for the scale the service gives. */
		logX?: boolean | null;
		logLevel?: boolean;
		xFixed?: [number, number] | null;
		levelFixed?: [number, number] | null;
		grid?: boolean;
	}
	let { view, as = 'map', showTitle = false, logX = null, logLevel = true, xFixed = null, levelFixed = null, grid = true }: Props = $props();

	const LEFT = 52;
	const RIGHT = 10;
	const TOP = 8;
	const BOTTOM = 34;
	/** Traces in a waterfall, at most. */
	const TRACES = 24;

	let canvas = $state<HTMLCanvasElement | null>(null);
	let width = $state(0);
	let height = $state(0);
	let solid = $state<Spectrogram3d | null>(null);
	let solidReading = $state<string | null>(null);
	let cursor = $state<{ fx: number; fy: number } | null>(null);

	const across = $derived(acrossOf(view, logX ?? view.x.scale === 'log', xFixed));
	const scale = $derived(levelScale(view, logLevel, levelFixed, across));
	const box = $derived({ w: Math.max(1, Math.floor(width - LEFT - RIGHT)), h: Math.max(1, Math.floor(height - TOP - BOTTOM)) });
	/** A waterfall's traces stand over the lower part, and the oldest one needs its height above. */
	const rise = $derived(as === 'waterfall' ? box.h * 0.28 : 0);

	const reading = $derived.by(() => {
		if (as === 'surface') return solidReading;
		if (!cursor) return null;
		const hz = hzAt(cursor.fx, across);
		const down = (cursor.fy * box.h - rise) / (box.h - rise);
		const age = view.span_s * (1 - Math.min(1, Math.max(0, down)));
		const c = columnAt(view.edges, hz);
		const r = rowAt(view, age);
		const v = c < 0 || r < 0 ? NaN : view.values[r * (view.edges.length - 1) + c];
		const unit = view.value.unit ? ` ${view.value.unit}` : '';
		return `${formatNumber(hz, 4)} Hz, ${formatNumber(age, 3)} s ago: ${Number.isFinite(v) ? `${formatNumber(v, 3)}${unit}` : 'nothing measured'}`;
	});

	let raster: HTMLCanvasElement | null = null;
	let pixels: ImageData | null = null;
	let frame = 0;
	$effect(() => {
		void [view, as, across, scale, box, grid, cursor, theme.version, canvas];
		if (!frame)
			frame = requestAnimationFrame(() => {
				frame = 0;
				draw();
			});
	});
	onDestroy(() => cancelAnimationFrame(frame));

	function draw() {
		const ctx = canvas?.getContext('2d');
		if (!canvas || !ctx || width < 1 || height < 1) return;
		const dpr = Math.min(2, devicePixelRatio || 1);
		const [W, H] = [Math.round(width * dpr), Math.round(height * dpr)];
		if (canvas.width !== W || canvas.height !== H) {
			canvas.width = W;
			canvas.height = H;
		}
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		ctx.clearRect(0, 0, width, height);
		const { w, h } = box;
		const ground = plotBackground(canvas);
		ctx.fillStyle = ground;
		ctx.fillRect(LEFT, TOP, w, h);
		if (as === 'map') drawMap(ctx, w, h);
		else drawTraces(ctx, w, h, ground);
		drawAxes(ctx, w, h);
		if (cursor) {
			ctx.strokeStyle = cssVar('--text-1');
			ctx.lineWidth = 1;
			ctx.setLineDash([3, 3]);
			ctx.beginPath();
			const x = Math.round(LEFT + cursor.fx * w) + 0.5;
			const y = Math.round(TOP + cursor.fy * h) + 0.5;
			ctx.moveTo(x, TOP);
			ctx.lineTo(x, TOP + h);
			ctx.moveTo(LEFT, y);
			ctx.lineTo(LEFT + w, y);
			ctx.stroke();
			ctx.setLineDash([]);
		}
	}

	function drawMap(ctx: CanvasRenderingContext2D, w: number, h: number) {
		raster ??= document.createElement('canvas');
		if (raster.width !== w || raster.height !== h) {
			raster.width = w;
			raster.height = h;
			pixels = null;
		}
		const r = raster.getContext('2d');
		if (!r) return;
		pixels ??= r.createImageData(w, h);
		mapPixels(view, across, scale, w, h, pixels.data);
		r.putImageData(pixels, 0, 0);
		ctx.imageSmoothingEnabled = false;
		ctx.drawImage(raster, LEFT, TOP, w, h);
	}

	/** Back to front, each trace covering what stands behind it. */
	function drawTraces(ctx: CanvasRenderingContext2D, w: number, h: number, ground: string) {
		const cols = pixelColumns(view.edges, across, w);
		const ink: [number, number, number] = [0, 0, 0];
		// a stroke along the trace takes the color of the level it is at, fainter down in the noise
		const shade = ctx.createLinearGradient(0, 0, 0, -rise);
		for (let k = 0; k <= 8; k++) {
			colormap(k / 8, ink);
			shade.addColorStop(k / 8, `rgb(${ink.map((c) => Math.round(c * 255)).join(' ')} / ${0.4 + 0.6 * Math.min(1, k / 4)})`);
		}
		ctx.save();
		ctx.beginPath();
		ctx.rect(LEFT, 0, w, TOP + h + 1);
		ctx.clip();
		ctx.lineJoin = 'round';
		for (const r of waterfallRows(view, TRACES)) {
			const age = view.end_s - view.times[r];
			const y0 = TOP + rise + (h - rise) * (1 - age / view.span_s);
			if (y0 < TOP + rise - 1) continue;
			ctx.save();
			ctx.translate(LEFT, y0);
			const trace = new Path2D();
			for (let x = 0; x < w; x++) {
				const t = levelFraction(pixelLevel(view, r, cols, x), scale);
				trace.lineTo(x, Number.isNaN(t) ? 0 : -t * rise);
			}
			const under = new Path2D(trace);
			under.lineTo(w, 1);
			under.lineTo(0, 1);
			ctx.fillStyle = ground;
			ctx.fill(under);
			ctx.strokeStyle = shade;
			ctx.lineWidth = 1.25;
			ctx.stroke(trace);
			ctx.restore();
		}
		ctx.restore();
	}

	function drawAxes(ctx: CanvasRenderingContext2D, w: number, h: number) {
		const line = cssVar('--text-3');
		ctx.strokeStyle = line;
		ctx.lineWidth = 1;
		ctx.strokeRect(LEFT + 0.5, TOP + 0.5, w - 1, h - 1);
		ctx.fillStyle = cssVar('--text-2');
		ctx.font = `11px ${cssVar('--font-ui')}`;
		ctx.textAlign = 'center';
		ctx.textBaseline = 'top';
		let end = -Infinity;
		for (const hz of axisTicks([across.low, across.high], across.log)) {
			const f = fractionOf(hz, across);
			if (f < 0 || f > 1) continue;
			const x = LEFT + f * w;
			if (grid) {
				ctx.globalAlpha = 0.18;
				ctx.beginPath();
				ctx.moveTo(x, TOP);
				ctx.lineTo(x, TOP + h);
				ctx.stroke();
				ctx.globalAlpha = 1;
			}
			const text = formatTick(hz);
			const half = ctx.measureText(text).width / 2;
			if (x - half < end + 6 || x + half > width) continue;
			end = x + half;
			ctx.fillText(text, x, TOP + h + 4);
		}
		ctx.fillText(`${view.x.label} (${view.x.unit ?? ''})`, LEFT + w / 2, TOP + h + 18);
		ctx.textAlign = 'right';
		ctx.textBaseline = 'middle';
		const span = h - rise;
		for (const s of axisTicks([0, view.span_s], false)) {
			const y = TOP + h - (s / view.span_s) * span;
			if (y < TOP + rise - 0.5) continue;
			ctx.fillText(s === 0 ? 'Now' : `${formatTick(-s)} s`, LEFT - 6, Math.min(TOP + h - 5, Math.max(TOP + 5, y)));
		}
	}

	function point(e: PointerEvent) {
		const at = (e.currentTarget as HTMLElement).getBoundingClientRect();
		const fx = (e.clientX - at.left - LEFT) / box.w;
		const fy = (e.clientY - at.top - TOP) / box.h;
		cursor = fx >= 0 && fx <= 1 && fy >= 0 && fy <= 1 ? { fx, fy } : null;
	}

	function onkeydown(e: KeyboardEvent) {
		const step = e.shiftKey ? 0.1 : 0.01;
		const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
		if (e.key === 'Escape' && cursor) cursor = null;
		else if (move) {
			const c = cursor ?? { fx: 0.5, fy: 0.5 };
			cursor = { fx: Math.min(1, Math.max(0, c.fx + move[0])), fy: Math.min(1, Math.max(0, c.fy + move[1])) };
		} else return;
		e.preventDefault();
		e.stopPropagation();
	}

	/** The plot as drawn, for an image. */
	export function imageCanvas(): HTMLCanvasElement | null {
		if (as === 'surface') return solid?.imageCanvas() ?? null;
		draw();
		return canvas;
	}

	/** The ranges on screen: frequency across, and the level. */
	export function ranges(): { x: [number, number] | null; y: [number, number] | null } {
		return { x: [across.low, across.high], y: [scale.low, scale.high] };
	}
</script>

<div class="gram" data-testid="spectrogram" data-as={as}>
	{#if showTitle}<div class="title">{view.title}</div>{/if}
	{#if as === 'surface'}
		{#await import('./Spectrogram3d.svelte') then { default: Solid }}
			<Solid bind:this={solid} bind:reading={solidReading} {view} {across} {scale} {grid} />
		{/await}
	{:else}
	<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
	<div
		class="stage"
		role="img"
		tabindex="0"
		aria-label="{view.title}, the last {formatNumber(view.span_s, 4)} seconds. {reading ?? 'The arrow keys read a level.'}"
		bind:clientWidth={width}
		bind:clientHeight={height}
		onpointermove={point}
		onpointerleave={() => (cursor = null)}
		{onkeydown}
	>
		<canvas bind:this={canvas}></canvas>
	</div>
	{/if}
	<div class="foot">
		{#if reading}
			<span class="num" data-testid="spectrogram-reading">{reading}</span>
		{:else}
			<span class="num">{formatNumber(scale.low, 2)}</span>
			<span class="bar" style:background={theme.version >= 0 ? colormapGradient() : ''}></span>
			<span class="num">{formatNumber(scale.high, 2)}{view.value.unit ? ` ${view.value.unit}` : ''}</span>
		{/if}
	</div>
</div>

<style>
	.gram {
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 0;
	}

	.title {
		font-size: 12px;
		font-weight: 600;
		padding: 2px 8px;
	}

	.stage {
		flex: 1 1 0;
		min-height: 60px;
		overflow: hidden;
		position: relative;
	}

	.stage:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}

	canvas {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
	}

	.foot {
		display: flex;
		align-items: center;
		justify-content: center;
		gap: 8px;
		height: 20px;
		flex: none;
		font-size: 11px;
		color: var(--text-2);
		white-space: nowrap;
		overflow: hidden;
	}

	.bar {
		width: min(180px, 40%);
		height: 8px;
		border-radius: 2px;
	}
</style>
