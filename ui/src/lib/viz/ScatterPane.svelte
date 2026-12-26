<script lang="ts">
	/**
	 * A point a thing, one quantity read two ways and set against itself (each element's stress in
	 * a test against its stress in the field). The plot is a square with one range on both axes, so
	 * the line of equal values is its diagonal, and one Lin/Log choice is made for the two: on
	 * mixed scales that line would bend. The points are translucent, so where thousands lie over
	 * each other reads darker. Pointing at one says which it is and its values.
	 */
	import type { ScatterView } from '$lib/protocol/types';
	import { cssVar, theme } from '$lib/theme/theme.svelte';
	import { niceTicks } from './axes';
	import { place } from './coherenceMap';
	import { copyCanvas, plotBackground } from './copyImage';
	import { formatFixed, formatTick } from './format';
	import { decadeStride, logTicks, mantissasFor } from './logTicks';
	import { haloText } from './paneDraw';
	import { chooseScale, scaleChoice, scaleKey } from './plotScales.svelte';
	import { laidOut, leftOut, lineWithin, nearest } from './scatter';

	interface Props {
		view: ScatterView;
		showTitle?: boolean;
		minHeight?: number;
		/** The Lin/Log choice, the Copy Image button and the pointer's reading; a picture has none, and takes the view's own scale. */
		controls?: boolean;
	}

	let { view, showTitle = true, minHeight = 240, controls = true }: Props = $props();

	const LEFT = 62;
	const BOTTOM = 40;
	const TOP = 8;
	const RIGHT = 14;
	const RADIUS = 2.6;
	const REACH = 12;

	let width = $state(0);
	let height = $state(0);
	let canvas = $state<HTMLCanvasElement | null>(null);
	let pointed = $state<number | null>(null);
	let copied = $state<'copied' | 'saved' | null>(null);

	const scalesAt = $derived(scaleKey('scatter', view.x.label));
	const log = $derived((controls ? scaleChoice(scalesAt).x : undefined) ?? view.x.scale === 'log');
	const laid = $derived(laidOut(view, log));
	const side = $derived(Math.max(40, Math.min(width - LEFT - RIGHT, height - TOP - BOTTOM)));
	const left = $derived(LEFT + Math.max(0, (width - LEFT - RIGHT - side) / 2));
	const missing = $derived(leftOut(view, laid?.points.length ?? 0));
	const unit = $derived(view.x.unit ? ` ${view.x.unit}` : '');

	/** Each drawn point's place in the plot, CSS pixels from the canvas's top left. */
	const at = $derived.by(() => {
		if (!laid) return { x: new Float32Array(0), y: new Float32Array(0) };
		const { points, lo, hi } = laid;
		return {
			x: Float32Array.from(points, (i) => left + place(view.x_values[i], lo, hi, log, side)),
			y: Float32Array.from(points, (i) => TOP + side - place(view.y_values[i], lo, hi, log, side))
		};
	});

	const said = $derived.by(() => {
		if (pointed === null || !laid || pointed >= laid.points.length) return null;
		const i = laid.points[pointed];
		const read = view.reads.values[i];
		return {
			who: `${view.point} ${view.ids[i]}`,
			x: `${view.x.label} ${formatFixed(view.x_values[i])}${unit}`,
			y: `${view.y.label} ${formatFixed(view.y_values[i])}${unit}`,
			read: Number.isFinite(read) ? `${read > 0 ? '+' : ''}${read.toFixed(1)} ${view.reads.unit}` : null
		};
	});

	$effect(() => {
		// redrawn when the data, the size, the scale or the theme changes, and not as the pointer moves
		void [view, width, height, log, theme.version];
		draw();
	});

	$effect(() => {
		// a point pointed at belongs to the points it was read from
		void [view, log];
		pointed = null;
	});

	function draw() {
		if (!canvas || !width || !height || !laid) return;
		const dpr = devicePixelRatio || 1;
		canvas.width = Math.round(width * dpr);
		canvas.height = Math.round(height * dpr);
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		ctx.clearRect(0, 0, width, height);
		const { lo, hi } = laid;
		const ink = cssVar('--text-1');
		const axis = cssVar('--plot-axis');
		const px = (v: number) => left + place(v, lo, hi, log, side);
		const py = (v: number) => TOP + side - place(v, lo, hi, log, side);

		// the grid and the numbers along both axes, which share their ticks
		const perDecade = log ? side / Math.log10(hi / lo) : 0;
		const ticks = (log ? logTicks(lo, hi, mantissasFor(perDecade), decadeStride(perDecade)) : niceTicks(lo, hi, Math.max(2, Math.floor(side / 80))).values).filter((t) => t >= lo && t <= hi);
		ctx.font = `11px ${cssVar('--font-mono')}`;
		ctx.lineWidth = 1;
		let clear = -Infinity;
		for (const t of ticks) {
			const x = Math.round(px(t)) + 0.5;
			const y = Math.round(py(t)) + 0.5;
			ctx.strokeStyle = cssVar('--plot-grid');
			ctx.beginPath();
			ctx.moveTo(x, TOP);
			ctx.lineTo(x, TOP + side);
			ctx.moveTo(left, y);
			ctx.lineTo(left + side, y);
			ctx.stroke();
			const text = formatTick(t);
			ctx.fillStyle = axis;
			ctx.textAlign = 'right';
			ctx.textBaseline = 'middle';
			ctx.fillText(text, left - 6, y);
			// a number that would run into the one before it is left off; its grid line stays
			const half = ctx.measureText(text).width / 2;
			// the last number stays inside the canvas, a little left of its line when it must
			const middle = Math.min(x, width - half - 1);
			if (middle - half < clear + 6) continue;
			ctx.textAlign = 'center';
			ctx.textBaseline = 'top';
			ctx.fillText(text, middle, TOP + side + 6);
			clear = middle + half;
		}
		ctx.strokeStyle = axis;
		ctx.strokeRect(Math.round(left) + 0.5, TOP + 0.5, Math.round(side), Math.round(side));
		ctx.font = `12px ${cssVar('--font-ui')}`;
		ctx.fillStyle = cssVar('--text-2');
		const named = (label: string, u: string | null) => (u ? `${label} (${u})` : label);
		ctx.textAlign = 'center';
		ctx.textBaseline = 'bottom';
		ctx.fillText(named(view.x.label, view.x.unit), left + side / 2, TOP + side + BOTTOM - 2);
		ctx.save();
		ctx.translate(left - LEFT + 2, TOP + side / 2);
		ctx.rotate(-Math.PI / 2);
		ctx.textBaseline = 'top';
		ctx.fillText(named(view.y.label, view.y.unit), 0, 0);
		ctx.restore();

		ctx.save();
		ctx.beginPath();
		ctx.rect(left, TOP, side, side);
		ctx.clip();
		// one dot stamped at each point: a path a point is slow at a hundred thousand elements
		const dot = document.createElement('canvas');
		const r = RADIUS * dpr;
		dot.width = dot.height = Math.ceil(2 * r) + 2;
		const pen = dot.getContext('2d');
		if (pen) {
			pen.fillStyle = cssVar('--series-measured');
			pen.arc(dot.width / 2, dot.width / 2, r, 0, 2 * Math.PI);
			pen.fill();
			const box = dot.width / dpr;
			ctx.globalAlpha = 0.45;
			for (let k = 0; k < at.x.length; k++) ctx.drawImage(dot, at.x[k] - box / 2, at.y[k] - box / 2, box, box);
			ctx.globalAlpha = 1;
		}
		// the lines over the points, so a dense cloud does not hide where equal is
		for (const line of view.lines) {
			style(ctx, line.dashed, ink);
			for (const factor of line.factors) {
				const ends = lineWithin(factor, lo, hi);
				if (!ends) continue;
				ctx.beginPath();
				ctx.moveTo(px(ends.x0), py(ends.y0));
				ctx.lineTo(px(ends.x1), py(ends.y1));
				ctx.stroke();
			}
		}
		ctx.restore();
		// what the lines are, in the corner the diagonal is furthest from
		ctx.font = `11.5px ${cssVar('--font-ui')}`;
		ctx.textAlign = 'left';
		ctx.textBaseline = 'middle';
		view.lines.forEach((line, k) => {
			const y = TOP + 14 + 17 * k;
			style(ctx, line.dashed, ink);
			ctx.beginPath();
			ctx.moveTo(left + 9, y);
			ctx.lineTo(left + 33, y);
			ctx.stroke();
			ctx.setLineDash([]);
			ctx.globalAlpha = 1;
			haloText(ctx, line.label, left + 39, y, ink, cssVar('--bg-plot'), 1);
		});
	}

	function style(ctx: CanvasRenderingContext2D, dashed: boolean, ink: string) {
		ctx.strokeStyle = ink;
		ctx.globalAlpha = dashed ? 0.7 : 1;
		ctx.lineWidth = dashed ? 1.1 : 1.3;
		ctx.setLineDash(dashed ? [6, 4] : []);
	}

	function onMove(e: MouseEvent) {
		if (!canvas || !controls) return;
		const box = canvas.getBoundingClientRect();
		pointed = nearest(at.x, at.y, e.clientX - box.left, e.clientY - box.top, REACH);
	}

	async function copyImage() {
		if (!canvas) return;
		copied = await copyCanvas(canvas, plotBackground(canvas), undefined, view.title);
		if (copied) setTimeout(() => (copied = null), 1500);
	}
</script>

<div class="scatter" data-testid="view-scatter" data-points={laid?.points.length ?? 0} style:min-height="{minHeight}px">
	{#if showTitle}<h3 class="title">{view.title}</h3>{/if}
	{#if controls}
		<div class="head">
			<div class="seg" role="radiogroup" aria-label="Scale of both axes">
				<span class="lbl">Both axes</span>
				<button role="radio" aria-checked={!log} class:on={!log} data-testid="scatter-linear" title="Linear axes" onclick={() => chooseScale(scalesAt, 'x', false)}>Lin</button>
				<button role="radio" aria-checked={log} class:on={log} data-testid="scatter-log" title="Log axes" onclick={() => chooseScale(scalesAt, 'x', true)}>Log</button>
			</div>
			{#if laid}
				<button class="btn ghost sm copyimg" data-testid="scatter-copy-image" onclick={copyImage} title="Copy the plot as an image">{copied === 'copied' ? 'Copied' : copied === 'saved' ? 'Saved as PNG' : 'Copy Image'}</button>
			{/if}
		</div>
	{/if}
	<div class="body" bind:clientWidth={width} bind:clientHeight={height}>
		{#if laid}
			<canvas bind:this={canvas} aria-label="{view.title}: {laid.points.length} points, {view.y.label.toLowerCase()} against {view.x.label.toLowerCase()}" data-testid="scatter-canvas" onmousemove={onMove} onmouseleave={() => (pointed = null)}></canvas>
			{#if pointed !== null && pointed < at.x.length}
				<span class="ring" style:left="{at.x[pointed]}px" style:top="{at.y[pointed]}px"></span>
			{/if}
		{/if}
	</div>
	{#if controls}
		<div class="readout num" aria-live="polite" data-testid="scatter-readout">
			{#if said}
				<span class="who">{said.who}</span>
				<span>{said.x}</span>
				<span>{said.y}</span>
				{#if said.read}<span>{said.read}</span>{/if}
			{:else if laid}
				<span class="dim">Point at a dot to read its {view.point.toLowerCase()}.</span>
			{/if}
		</div>
	{/if}
	{#if missing}<p class="missing" data-testid="scatter-missing">{missing}{controls ? ' Choose Lin to see every one.' : ''}</p>{/if}
</div>

<style>
	.scatter {
		display: flex;
		flex: 1;
		flex-direction: column;
		height: 100%;
		min-width: 0;
		padding: var(--sp-2);
		background: var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}

	.title {
		margin: 0 4px 4px;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px var(--sp-3);
		padding: 0 4px 6px;
	}

	/* two lines kept for the reading, so the plot does not jump as a point is found and lost */
	.readout {
		display: flex;
		flex: none;
		flex-wrap: wrap;
		align-content: flex-start;
		gap: 0 14px;
		min-width: 0;
		padding: 4px 4px 0;
		min-height: 3em;
		font-size: var(--text-xs);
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
		width: 100%;
		height: 100%;
	}

	.ring {
		position: absolute;
		width: 11px;
		height: 11px;
		border: 2px solid var(--text-1);
		border-radius: 50%;
		transform: translate(-50%, -50%);
		pointer-events: none;
	}

	.missing {
		margin: 4px 4px 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}
</style>
