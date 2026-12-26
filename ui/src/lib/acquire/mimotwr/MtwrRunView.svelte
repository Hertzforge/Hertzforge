<script lang="ts">
	/**
	 * The MIMO TWR run as it happens, on the test screen's frame: the pages of plots (each control's
	 * measured record over its reference with the envelope, the drives, the limit channels, the
	 * identification and the law), and the dock with the Run card (the shared verbs; Iterate, Play
	 * Again and the level moves in the manual mode; the prediction hold and the unseen drive's hold, each with its choices), the level card
	 * with the ladder and what stopped the run, the error grid, the drives against their ceilings,
	 * the limit channels against their bounds, and the sortable readings. The window on another
	 * monitor shows the same, compact.
	 */
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';
	import type { BodyPanel, PlotBodies } from '../screen/bodies';
	import LawLine from '../pulse/LawLine.svelte';
	import PulseRunView from '../pulse/PulseRunView.svelte';
	import type { RunOpen } from '../runOpen.svelte';
	import type { PlotPanel } from '../screen/screen.svelte';
	import type { CardKind } from '../screen/types';
	import LevelMoves from '../verbs/LevelMoves.svelte';
	import VerbButton from '../verbs/VerbButton.svelte';
	import VerbRow from '../verbs/VerbRow.svelte';
	import MtwrBars from './MtwrBars.svelte';
	import MtwrErrorGrid from './MtwrErrorGrid.svelte';
	import MtwrHold from './MtwrHold.svelte';
	import MtwrLevelCard from './MtwrLevelCard.svelte';
	import MtwrPredictionTable from './MtwrPredictionTable.svelte';
	import MtwrReadings from './MtwrReadings.svelte';
	import MtwrStartWaits from './MtwrStartWaits.svelte';
	import MtwrUnseenHold from './MtwrUnseenHold.svelte';
	import { driveBars, limitBars } from './mtwrGrid';
	import type { MimoTwrStore } from './mtwrStore.svelte';
	import type { MtwrViewsState } from './mtwrViews.svelte';
	import { isPredictionHold, isUnseenDriveHold } from './mtwrWords';

	interface Props {
		mt: MimoTwrStore;
		views: MtwrViewsState;
		onpopout?: (pageId: string) => boolean;
		abortKeys: string;
		compact?: boolean;
		opener?: RunOpen | null;
	}
	let { mt, views, onpopout, abortKeys, compact = false, opener = null }: Props = $props();

	const status = $derived(mt.now);
	const state = $derived(mt.now?.state ?? null);
	const streaming = $derived(state === 'running' || state === 'review' || state === 'held' || state === 'stopping' || state === 'finished');
	const channels = $derived(mt.runControls.map((c) => ({ index: Number(c), name: `Control ${c}` })));
	const last = $derived(mt.plays.length ? mt.plays[mt.plays.length - 1] : (status?.last_play ?? null));
	const unitOf = (ch: string) => mt.rows.find((r) => String(r.index) === ch)?.units ?? '';
	const own = $derived(mt.own);
	const fsHz = $derived(mt.runConfig?.fs_hz ?? mt.setup.fs_hz);
	const maxPlays = $derived(mt.runConfig?.ladder.max_plays_per_rung ?? mt.setup.ladder.max_plays_per_rung);

	const bodies: PlotBodies = { prediction: predictionBody, law: tableBody, readings: tableBody, plays: tableBody };

	function empty(p: PlotPanel): string {
		if (!streaming) return 'Appears when a run starts.';
		switch (p.plot.quantity) {
			case 'frf':
			case 'coherence':
			case 'condition':
				return 'Drawn once identification is done.';
			case 'prediction':
				return 'Drawn once the prediction is made.';
			case 'law':
				return "The law's values are shown after its first call.";
			case 'scope':
				return 'Drawn while a play is in flight.';
			default:
				return 'Drawn once a play has been judged.';
		}
	}
</script>

{#snippet tableBody(panel: BodyPanel)}
	{@const tables = views.views(panel.id).filter((v) => v.view === 'table' || v.view === 'reading')}
	<div class="tables" data-testid="mtwr-table-{panel.plot.quantity}">
		{#if tables.length}
			{#each tables as v, i (i)}<ViewRenderer view={v} showTitle={tables.length > 1} />{/each}
		{:else}
			<p class="aq-small aq-muted empty">{empty(panel as unknown as PlotPanel)}</p>
		{/if}
	</div>
{/snippet}

{#snippet predictionBody(panel: BodyPanel)}
	{#if status?.prediction}
		{@const p = mt.runConfig?.prediction ?? mt.setup.prediction}
		<div class="tables" data-testid="mtwr-table-prediction">
			<MtwrPredictionTable prediction={status.prediction} velocity={p.peak_velocity} displacement={p.displacement_pkpk} condition={status.identification?.condition_max ?? null} />
		</div>
	{:else}
		{@render tableBody(panel)}
	{/if}
{/snippet}

{#snippet verbs()}
	{#if own.iterate.visible || own.play.visible || own.rung_down.visible}
		<VerbRow label="Manual ladder" eyebrow="Manual" testid="mtwr-verbs">
			<VerbButton verb={own.iterate} label="Iterate" icon="play" primary testid="act-iterate" busy={mt.busy === 'Iterate'} does="Correct the drive and play it." run={() => mt.iterate()} />
			<VerbButton verb={own.play} label="Play Again" testid="act-play" busy={mt.busy === 'Play Again'} does="Play the passed drive again, uncorrected." run={() => mt.playAgain()} />
			<LevelMoves
				down={own.rung_down}
				up={own.rung_up}
				goto={own.rung_to}
				downLabel="Down to the level before"
				upLabel="Up to the next level"
				now={status?.levels_db?.[status.rung ?? 0] ?? null}
				levels={status?.levels_db ?? []}
				at={status?.rung ?? null}
				gotoHelp="Go to a level: any lower one, or the next after a pass."
				onstep={(by) => mt.stepRung(by)}
				ongoto={(i) => mt.toRung(i)}
			/>
		</VerbRow>
	{/if}
{/snippet}

{#snippet notes()}
	<!-- One thing is said by Start itself. -->
	{#if mt.startWaits.length > 1}<MtwrStartWaits waits={mt.startWaits} />{/if}
	{#if isPredictionHold(status)}<MtwrHold {mt} {compact} />{/if}
	{#if isUnseenDriveHold(status)}<MtwrUnseenHold {mt} {compact} />{/if}
{/snippet}

{#snippet cards(kind: CardKind)}
	{#if kind === 'level'}
		<LawLine law={status?.law?.name ? { name: status.law.name, version: status.law.version ?? '', misses: status.misses } : null} testid="mtwr-run-law" />
		<MtwrLevelCard {status} rows={mt.plays} {maxPlays} {fsHz} identificationS={mt.served?.derived.identification_s ?? null} />
	{:else if kind === 'errors'}
		<MtwrErrorGrid rows={mt.plays} controls={mt.runControls} />
	{:else if kind === 'drives'}
		<MtwrBars bars={driveBars(mt.runDrives, last)} boundWord="ceiling" empty="Each drive's peak against its ceiling appears once a play has been judged." testid="mtwr-drive-bars" />
	{:else if kind === 'limits'}
		<MtwrBars bars={limitBars(mt.runLimits, last, unitOf)} boundWord="bound" empty={mt.runLimits.length ? "Each limit channel's peak against its bound appears once a play has been judged." : 'This run has no limit channels.'} testid="mtwr-limit-bars" />
	{:else if kind === 'table'}
		<MtwrReadings rows={mt.plays} wide={mt.judgesInBand} />
	{/if}
{/snippet}

<div class="mtrun">
	<PulseRunView
		host={mt}
		screen={views}
		prefix="mtwr"
		attrs={{ 'data-state': status?.state ?? '', 'data-phase': status?.phase ?? '', 'data-plays': status?.plays.done ?? 0 }}
		{verbs}
		review="The prediction is on the Identification page, and each control's unreachable part on the Prediction plot; nothing plays until you proceed."
		{notes}
		{cards}
		{bodies}
		{channels}
		{empty}
		live={streaming}
		{onpopout}
		{abortKeys}
		{compact}
		{opener}
	/>
</div>

<style>
	.mtrun {
		height: 100%;
		min-height: 0;
	}

	.tables {
		height: 100%;
		overflow: auto;
		padding: 4px var(--sp-2);
	}

	.empty {
		display: grid;
		place-items: center;
		height: 100%;
		margin: 0;
	}
</style>
