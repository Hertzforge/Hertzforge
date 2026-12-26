<script lang="ts">
	/**
	 * The coherence or the phase of every pair of a matrix's channels. It opens as a map, a row to a
	 * pair; a pair picked in the list, or pressed on the map, shows its curve. Every curve at once is
	 * drawn only when asked for, and it says how many that is.
	 */
	import type { SpectrumView } from '$lib/protocol/types';
	import CoherenceMapPane from './CoherenceMapPane.svelte';
	import { ALL, chosenCurves, MAP, pairMap, pairsOf } from './pairs';
	import SpectrumPane from './SpectrumPane.svelte';
	import { ONE_CURVE } from './specMatrix';
	import type { SeriesOverride } from './paneOptions';

	interface Props {
		view: SpectrumView;
		styles?: (SeriesOverride | undefined)[];
		showTitle?: boolean;
		scope?: string;
		scaleOf?: string;
		/** What is shown as it opens. */
		choice?: string;
	}
	let { view, styles = [], showTitle = true, scope, scaleOf, choice = $bindable(MAP) }: Props = $props();

	const map = $derived(pairMap(view));
	const n = $derived(view.series.length);
	// a pair of a matrix that has since changed is no longer there to show
	const curves = $derived(chosenCurves(view, choice));
	const height = $derived(Math.min(1000, Math.max(300, 100 + 13 * n)));
	const phase = $derived(pairsOf(view) === 'phase');
</script>

<div class="pairs" data-testid="pair-pane">
	<div class="choice">
		<label>Show
			<select class="field" data-testid="pair-picker" value={curves ? choice : MAP} onchange={(e) => (choice = e.currentTarget.value)}>
				<option value={MAP}>Map of all {n} pairs</option>
				<optgroup label="One pair's curve">
					{#each view.series as s, i (i)}<option value={String(i)}>{s.name}</option>{/each}
				</optgroup>
				<optgroup label="Overlaid"><option value={ALL}>All {n} curves</option></optgroup>
			</select>
		</label>
		{#if curves}<button class="btn sm" data-testid="pair-map" onclick={() => (choice = MAP)}>Back to the map</button>{/if}
		<span class="said" role="status" data-testid="pair-said">{#if !curves}A row a pair. Press a row to see its curve.{:else if choice === ALL}{n} curves are drawn, one over another.{:else}1 of {n} pairs.{/if}</span>
	</div>
	{#if curves}
		<div class="curves"><SpectrumPane view={curves} styles={choice === ALL ? styles : curves.series.map(() => ONE_CURVE)} {showTitle} minHeight={300} {scope} {scaleOf} legend={choice === ALL ? 'outside' : 'off'} named yFixed={phase ? [-180, 180] : [0, 1]} /></div>
	{:else}
		<div class="mapbox" style:height="{height}px"><CoherenceMapPane view={map} {showTitle} minHeight={height} {scaleOf} onrow={(row) => (choice = String(row))} /></div>
	{/if}
	{#if phase}<p class="caption">Where the phase is positive, the second channel named leads the first.</p>{/if}
</div>

<style>
	.pairs {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		min-width: 0;
	}
	.choice {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px var(--sp-3);
		font-size: var(--text-xs);
	}
	.choice label {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		color: var(--text-2);
	}
	.choice .field {
		width: auto;
	}
	.said,
	.caption {
		margin: 0;
		color: var(--text-2);
		font-size: var(--text-xs);
	}
	.mapbox,
	.curves {
		display: flex;
		flex-direction: column;
	}
	.curves {
		min-height: 380px;
	}
	.curves > :global(*) {
		flex: 1;
		min-height: 0;
	}
</style>
