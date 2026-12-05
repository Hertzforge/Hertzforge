<script lang="ts">
	/**
	 * What the run predicts after identification, before the first play: for each control the part
	 * of its reference no drive can reach, as a share of its rms; for each drive the predicted peak
	 * and rms against its ceiling; the velocity and displacement the reference asks for against the
	 * limits entered here; and the conditioning by frequency (on the Identification page). When a
	 * control's unreachable part is over its gate the run holds, and the operator chooses for that
	 * control: judge it against the reachable reference (said on the record), or widen its gate. This
	 * setup can make the first choice for every control beforehand.
	 */
	import { formatNumber } from '$lib/viz/format';
	import NumberField from '../NumberField.svelte';
	import MtwrPredictionTable from './MtwrPredictionTable.svelte';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
	}
	let { mt }: Props = $props();

	const d = $derived(mt.setup);
	const p = $derived(d.prediction);
	const locked = $derived(mt.locked);
	const E = $derived(mt.fieldErrors);
	const errs = (k: string) => E[k] ?? [];
	const tall = $derived(d.controls.length > d.drives.length && d.drives.length > 0);
	const prediction = $derived(mt.status?.prediction ?? null);
</script>

<div class="stack">
	<section class="aq-panel" aria-labelledby="mtwr-pred-title" data-testid="mtwr-prediction">
		<div class="aq-head"><h2 id="mtwr-pred-title">Prediction</h2><span class="aq-sub">Computed from the identification, before anything plays.</span></div>
		<div class="aq-group">
			<h3>When a Control Cannot Be Reached</h3>
			<p class="aq-lead aq-small">
				{tall ? `This setup has more controls (${d.controls.length}) than drives (${d.drives.length}), so part of a reference may be out of reach of every drive.` : 'With as many drives as controls or more, every reference is usually within reach; the check is still made.'}
				If what is out of reach for a control (the part the drives cannot reach on its trusted lines and the part the identification cannot see, together) is over its gate, the run holds and asks for each such control: judge it against the reference the drives can reach, or widen its gate over that part.
			</p>
			<label class="aq-switch">
				<input type="checkbox" role="switch" aria-checked={p.judge_reachable} bind:checked={p.judge_reachable} disabled={locked} data-testid="mtwr-judge-reachable" />
				<span class="track" aria-hidden="true"><span class="thumb"></span></span>
				<span class="word">{p.judge_reachable ? 'Judge every control against the reachable reference; do not hold' : 'Hold and ask for each control'}</span>
			</label>
			{#if p.judge_reachable}<p class="aq-small aq-muted note">The record says which controls were judged so, and by how much their reference was out of reach.</p>{/if}
		</div>
		<div class="aq-group">
			<h3>Limits on the Reference</h3>
			<p class="aq-lead aq-small">The most the reference may ask of the structure at full level. Over either, arming is refused.</p>
			<div class="aq-fields">
				<NumberField id="mtwr-pred-vel" label="Peak velocity" unit="in/s" nullable="No check" fallback={10} step={0.5} min={0} bind:value={p.peak_velocity} errors={errs('prediction.peak_velocity')} disabled={locked} testid="mtwr-pred-velocity" />
				<NumberField id="mtwr-pred-disp" label="Displacement" unit="in pk-pk" nullable="No check" fallback={1} step={0.1} min={0} bind:value={p.displacement_pkpk} errors={errs('prediction.displacement_pkpk')} disabled={locked} testid="mtwr-pred-displacement" />
			</div>
		</div>
	</section>

	<section class="aq-panel" aria-labelledby="mtwr-pred-now-title" data-testid="mtwr-prediction-now">
		<div class="aq-head"><h2 id="mtwr-pred-now-title">This Run's Prediction</h2>{#if prediction}<span class="aq-sub">{prediction.held ? 'Holding for a choice.' : 'Every control within its gate, or answered.'}</span>{/if}</div>
		{#if prediction}
			<MtwrPredictionTable {prediction} velocity={p.peak_velocity} displacement={p.displacement_pkpk} condition={mt.status?.identification?.condition_max ?? null} />
		{:else}
			<p class="aq-small aq-muted">Shown once identification is done. The conditioning by frequency is on the run's Identification page{mt.status?.identification ? `; the worst line is ${formatNumber(mt.status.identification.condition_max, 3)}` : ''}.</p>
		{/if}
	</section>
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.note {
		margin: var(--sp-1) 0 0;
	}
</style>
