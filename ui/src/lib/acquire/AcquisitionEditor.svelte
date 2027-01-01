<script lang="ts">
	/** How a Random run samples and averages: the rate, the FFT length and the averages of a control loop. */
	import NumberField from './NumberField.svelte';
	import SampleRateField from '$lib/acquire/SampleRateField.svelte';
	import { N_PTS_OPTIONS } from './setup';
	import type { AcquireState } from './store.svelte';

	interface Props {
		acq: AcquireState;
	}
	let { acq }: Props = $props();

	const a = $derived(acq.setup.acquisition);
	const E = $derived(acq.fieldErrors);
</script>

<section class="aq-panel" aria-labelledby="acquisition-title" data-testid="acquisition-panel">
	<div class="aq-head"><h2 id="acquisition-title">Acquisition</h2></div>
	<div class="aq-fields acq">
		<SampleRateField id="acq-fs" label="Sample rate" unit="Hz" bind:value={a.fs_hz} errors={E['acquisition.fs_hz'] ?? []} disabled={acq.locked} testid="acq-fs" />
		<div class="sel">
			<label for="acq-npts" class="lbl">FFT length</label>
			<select id="acq-npts" class="field num" bind:value={a.n_pts} disabled={acq.locked} aria-invalid={(E['acquisition.n_pts'] ?? []).length > 0}>
				{#each N_PTS_OPTIONS as n (n)}<option value={n}>{n} points</option>{/each}
			</select>
			{#each E['acquisition.n_pts'] ?? [] as m (m)}<p class="err">{m}</p>{/each}
		</div>
		<NumberField id="acq-navg" label="Averages per loop" integer min={1} step={1} bind:value={a.n_avg} errors={E['acquisition.n_avg'] ?? []} disabled={acq.locked} />
	</div>
</section>

<style>
	.sel {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.err {
		font-size: var(--text-xs);
		color: var(--amber-1);
	}
</style>
