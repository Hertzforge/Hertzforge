<script lang="ts">
	/**
	 * A bar a row (a channel's RMS error, its kurtosis, its signal to noise), the rows named down
	 * the side so a long column of channels stays legible, and the chart as tall as its rows.
	 * The service has judged every bar: one over its limit is red, one under it blue, one within
	 * gray, and each out says which side in words, so nothing rests on color alone. The ground
	 * past each limit is shaded the same way, red above and blue below, as the specification
	 * plots shade their abort zones. A row with no number draws no bar and keeps its name and its note.
	 */
	import type { BarsView } from '$lib/protocol/types';
	import CopyImage from './CopyImage.svelte';
	import { copySvg, plotBackground } from './copyImage';
	import { titled } from './format';
	import { barSpan, barsAxis, barsSummary, barText, place } from './bars';

	interface Props {
		view: BarsView;
		showTitle?: boolean;
	}

	let { view, showTitle = true }: Props = $props();

	const ROW = 18;
	const TOP = 6;
	const BOTTOM = 34;
	const RIGHT = 52;

	let width = $state(0);
	const axis = $derived(barsAxis(view));
	const base = $derived(view.baseline ?? 0);
	/** Room for the longest name, within reason. */
	const left = $derived(Math.min(170, Math.max(56, 12 + 6.6 * Math.max(0, ...view.labels.map((l) => l.length)))));
	const plotW = $derived(Math.max(40, width - left - RIGHT));
	const height = $derived(TOP + BOTTOM + view.labels.length * ROW);
	const x = (v: number) => place(axis, left, plotW, v);
	const valueTitle = $derived(titled(view.value.label, view.value.unit));

	let svg = $state<SVGSVGElement | null>(null);
	const copyImage = async () => (svg ? copySvg(svg, plotBackground(svg), view.title) : null);
</script>

<div class="bars" data-testid="view-bars">
	<div class="head">
		{#if showTitle}<h3 class="title">{view.title}</h3>{/if}
		<span class="plot-tools"><CopyImage copy={copyImage} testid="bars-copy-image" what="bars" /></span>
	</div>
	<p class="summary" aria-live="polite">
		{barsSummary(view)}
	</p>
	<div class="plot" bind:clientWidth={width}>
		{#if width > 0}
			<svg bind:this={svg} {width} {height} role="img" aria-label={`${view.title}: ${valueTitle}, one bar a row`}>
				{#if view.over !== null && view.over !== undefined && view.over < axis.hi}
					<rect class="beyond over" x={x(view.over)} y={TOP} width={left + plotW - x(view.over)} height={view.labels.length * ROW} />
				{/if}
				{#if view.under !== null && view.under !== undefined && view.under > axis.lo}
					<rect class="beyond under" x={left} y={TOP} width={x(view.under) - left} height={view.labels.length * ROW} />
				{/if}
				{#each axis.ticks as t (t)}
					<line class="grid" x1={x(t)} x2={x(t)} y1={TOP} y2={TOP + view.labels.length * ROW} />
					<text class="tick" x={x(t)} y={TOP + view.labels.length * ROW + 14} text-anchor="middle">{t.toFixed(axis.decimals)}</text>
				{/each}
				<line class="base" x1={x(base)} x2={x(base)} y1={TOP} y2={TOP + view.labels.length * ROW} />
				{#each view.labels as label, k (k)}
					{@const y = TOP + k * ROW}
					{@const span = barSpan(axis, left, plotW, base, view.values[k])}
					{@const state = view.states[k]}
					<g class="row" class:over={state === 'over'} class:under={state === 'under'}>
						<title>{barText(view, k)}</title>
						<text class="label" x={left - 6} y={y + ROW * 0.68} text-anchor="end">{label}</text>
						{#if span}
							<rect class="bar" x={span[0]} y={y + ROW * 0.16} width={Math.max(1, span[1] - span[0])} height={ROW * 0.68} />
						{/if}
						{#if view.notes?.[k]}
							<text class="note" x={x(base) + 4} y={y + ROW * 0.68}>{view.notes[k]}</text>
						{/if}
						{#if state}
							<text class="state" x={left + plotW + 6} y={y + ROW * 0.68}>{state}</text>
						{/if}
					</g>
				{/each}
				<text class="axis-label" x={left + plotW / 2} y={height - 4} text-anchor="middle">{valueTitle}</text>
			</svg>
		{/if}
	</div>
</div>

<style>
	.bars {
		display: flex;
		flex-direction: column;
		min-width: 0;
		gap: 2px;
	}

	.head {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
	}

	.title {
		margin: 0;
		font-size: var(--text-sm);
		font-weight: 600;
	}

	.summary {
		margin: 0;
		font-size: var(--text-2xs, 11px);
		color: var(--text-2);
	}

	.plot {
		width: 100%;
		min-width: 0;
	}

	svg {
		display: block;
		font-family: var(--font-ui);
		font-size: 10px;
	}

	.beyond.over {
		fill: rgba(229, 83, 75, 0.16);
	}

	.beyond.under {
		fill: rgba(76, 146, 217, 0.16);
	}

	.grid {
		stroke: var(--line-1);
		stroke-width: 1;
	}

	.base {
		stroke: var(--text-3);
		stroke-width: 1;
	}

	.tick,
	.axis-label {
		fill: var(--text-2);
	}

	.label {
		fill: var(--text-1);
		font-family: var(--font-mono);
	}

	.bar {
		fill: rgba(140, 140, 148, 0.75);
	}

	.over .bar {
		fill: rgba(229, 83, 75, 0.85);
	}

	.under .bar {
		fill: rgba(76, 146, 217, 0.85);
	}

	.note {
		fill: var(--text-2);
		font-style: italic;
	}

	.state {
		font-weight: 600;
	}

	.over .state {
		fill: var(--series-abort);
	}

	.under .state {
		fill: var(--series-abort-low);
	}
</style>
