<script lang="ts">
	/**
	 * The error spread page: how close every control is to its reference, on one pair of axes.
	 * Above, at each line (or each band, when the envelope abort judges bands) the lowest, median
	 * and highest control error, dB, against the tightest control's alarm and abort lines: where
	 * the band between lowest and highest leaves the lines, some control is out there. Below, over
	 * the run, the share of every control's judged lines outside the alarm and abort lines, and the
	 * control nearest its abort against the share at which its abort trips. Both come from the
	 * service as the envelope abort judges them; the page only draws them. The spread is in the
	 * run look the matrix grid draws a control in (`runLook`): the alarm and abort lines as the
	 * zones they bound, and the bins where any control is past abort marked.
	 */
	import type { MimoPageSpec } from '$lib/acquire/display/mimoLayout';
	import type { SpectrumView, View } from '$lib/protocol/types';
	import type { SeriesOverride } from '$lib/viz/paneOptions';
	import { growsWithRun, runLook, SHARE_LOOKS, shareRange } from '$lib/viz/runLook';
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import type { MimoViewsState } from './mimoViews.svelte';
	import { plotId } from './pages';

	interface Props {
		views: MimoViewsState;
		page: MimoPageSpec;
	}
	let { views, page }: Props = $props();

	const v = (part: string): View[] => views.plotData(plotId(page, part))?.views ?? [];

	const looked = (part: string): { view: SpectrumView; styles: (SeriesOverride | undefined)[] } | null => {
		const view = v(part)[0];
		if (!view || view.view !== 'spectrum') return null;
		if (part === 'spread') return runLook(view);
		// The level the abort trips at becomes a zone; each share is drawn in the color of the limit
		// it is outside of, not in the run look's reference and measurement.
		const shares = runLook(view).view;
		return { view: shares, styles: shares.series.map((s) => SHARE_LOOKS[s.role as keyof typeof SHARE_LOOKS]) };
	};

	const outsideRange = $derived.by(() => {
		const view = v('outside')[0];
		return view?.view === 'spectrum' ? shareRange(view) : null;
	});

	let box = $state<HTMLDivElement | null>(null);
	$effect(() => {
		if (!box) return;
		const el = box;
		const measure = () => views.setWidth(page.id, 'main', Math.max(64, el.clientWidth - 90));
		const obs = new ResizeObserver(measure);
		obs.observe(el);
		measure();
		return () => obs.disconnect();
	});
</script>

{#snippet plot(part: string, empty: string, minHeight: number, yFixed: [number, number] | null = null)}
	{@const shown = looked(part)}
	{#if shown}
		<div class="pane"><SpectrumPane view={shown.view} styles={shown.styles} live followX={growsWithRun(shown.view)} showTitle={false} {minHeight} {yFixed} /></div>
	{:else}
		<div class="waiting" style:min-height="{minHeight}px">{empty}</div>
	{/if}
{/snippet}

<div class="spread" bind:this={box} data-testid="mimo-spread-page">
	<section class="card" data-testid="spread-error">
		<header>
			<h3>{v('spread')[0]?.title ?? 'Error Spread'}</h3>
			<p class="help">Lowest, median and highest control error at each frequency, against the alarm and abort lines.</p>
		</header>
		{@render plot('spread', 'Waiting for the first judged loop.', 260)}
	</section>
	<section class="card" data-testid="spread-outside">
		<header>
			<h3>Outside Tolerance</h3>
			<p class="help">Share of the judged lines outside the alarm and abort limits, loop by loop. The run aborts when the worst control's share outside abort reaches the shaded zone; lines outside alarm do not stop it.</p>
		</header>
		{@render plot('outside', 'Waiting for the first judged loop.', 200, outsideRange)}
	</section>
</div>

<style>
	.spread {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		height: 100%;
		min-height: 0;
		overflow-y: auto;
	}

	.card {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		min-width: 0;
		padding: var(--sp-3);
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
	}

	.card:first-child {
		flex: 3 1 0;
	}

	.card:last-child {
		flex: 2 1 0;
	}

	header {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 4px var(--sp-3);
	}

	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.help {
		color: var(--text-2);
		font-size: var(--text-xs);
	}

	.pane {
		flex: 1;
		min-height: 0;
	}

	.waiting {
		display: grid;
		place-items: center;
		color: var(--text-2);
		font-size: var(--text-sm);
	}
</style>
