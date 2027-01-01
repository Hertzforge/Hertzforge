<script lang="ts">
	/**
	 * The MIMO Random run as it happens, on the test screen's frame. Its pages are whole views (the
	 * matrix grid, the control error, the error heatmap, the error spread, the drives and FRF, the geometry) in place of
	 * a grid of plots; the dock holds the Run card, the level against the bands, the drives against
	 * their ceilings and the limits in force. A run that waits for a person is answered on the
	 * Predict step, which the Run card opens. The window on another monitor shows the same, compact.
	 */
	import type { MimoGeometry } from '$lib/viz/geometry';
	import type { RowBand } from '$lib/viz/scales';
	import StatusMark from '$lib/viz/StatusMark.svelte';
	import ModelBanner from '../../model/ModelBanner.svelte';
	import ModelRun from '../../model/ModelRun.svelte';
	import PulseRunView from '../../pulse/PulseRunView.svelte';
	import type { RunOpen } from '../../runOpen.svelte';
	import type { CardKind } from '../../screen/types';
	import MimoLimitsInForce from '../MimoLimitsInForce.svelte';
	import type { MimoState } from '../mimoStore.svelte';
	import { runBandsOf, runGeometryOf } from '../runFrame';
	import MimoDrivesCard from './MimoDrivesCard.svelte';
	import MimoLevelCard from './MimoLevelCard.svelte';
	import MimoPageView from './MimoPageView.svelte';
	import type { MimoViewsState } from './mimoViews.svelte';

	interface Props {
		mimo: MimoState;
		views: MimoViewsState;
		onpopout?: (pageId: string) => boolean;
		abortKeys: string;
		compact?: boolean;
		opener?: RunOpen | null;
		/** Where the sensors are, and each control's bands: the run's own unless given. */
		geometry?: MimoGeometry | null;
		bands?: (RowBand | undefined)[];
	}
	let { mimo, views, onpopout, abortKeys, compact = false, opener = null, geometry, bands }: Props = $props();

	const status = $derived(views.status);
	const sensors = $derived(geometry === undefined ? runGeometryOf(mimo.setup, status) : geometry);
	const limitsOf = $derived(bands ?? runBandsOf(status));
	const held = $derived(status && status.state !== 'unconfigured' ? mimo.heldCheck : null);
</script>

{#snippet view()}
	<MimoPageView {views} geometry={sensors} bands={limitsOf} ceilings={status?.prediction?.ceiling_vrms ?? []} diagnostics={mimo.law?.diagnostics ?? []} />
{/snippet}

{#snippet banner()}<ModelBanner model={mimo.model} {compact} />{/snippet}

{#snippet notes()}
	{#if status?.state === 'review' && !compact}
		<div><button class="btn sm" data-testid="show-predict" onclick={() => (mimo.step = 'predict')}>Show the Prediction</button></div>
	{/if}
	{#if status?.faults.length}
		<div class="faults" role="alert" data-testid="mimo-faults">
			<h3>Faults</h3>
			<ul>
				{#each status.faults as f, i (i)}<li><StatusMark status="fail" word={false} />{f.message}</li>{/each}
			</ul>
		</div>
	{/if}
	<ModelRun model={mimo.model} {compact} />
{/snippet}

{#snippet cards(kind: CardKind)}
	{#if kind === 'level'}
		<MimoLevelCard {status} bands={limitsOf} {compact} />
		{#if status?.law}<p class="law aq-small" data-testid="mimo-run-law">Law: {status.law.name} <span class="v">{status.law.version}</span></p>{/if}
	{:else if kind === 'drives'}
		<MimoDrivesCard {status} />
	{:else if kind === 'limits'}
		{#if held}<MimoLimitsInForce validation={held} sub="Held by the controller in this run." compact testid="mimo-limits-run" />{:else}<p class="aq-muted aq-small">Shown once a setup is applied.</p>{/if}
	{/if}
{/snippet}

<PulseRunView
	host={mimo}
	screen={views}
	{view}
	prefix="mimo"
	attrs={{ 'data-state': status?.state ?? '', 'data-phase': status?.phase ?? '', 'data-loop': status?.loop ?? 0 }}
	review={mimo.reviewWords}
	{notes}
	{banner}
	{cards}
	{onpopout}
	{abortKeys}
	{compact}
	record={status?.record ?? null}
	{opener}
/>

<style>
	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.faults ul {
		margin: 4px 0 0;
		padding: 0;
		list-style: none;
		font-size: var(--text-sm);
	}

	.faults li {
		display: flex;
		align-items: center;
		gap: 6px;
	}

	.law {
		margin: var(--sp-2) 0 0;
		color: var(--text-2);
	}

	.v {
		color: var(--text-3);
	}
</style>
