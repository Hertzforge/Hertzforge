<script lang="ts">
	/**
	 * How the run first learns the structure: a random noise from every drive at a low level, on a
	 * grid of lines. The grid's spacing, and how long identification takes, are the control
	 * service's numbers, stated here before anything starts. A line whose coherence is under the
	 * floor is not trusted; too few trusted lines hold the run.
	 */
	import { formatNumber } from '$lib/viz/format';
	import NumberField from '../NumberField.svelte';
	import { clock } from '../words';
	import { GRID_POINTS } from './mtwrSetup';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
	}
	let { mt }: Props = $props();

	const d = $derived(mt.setup);
	const id = $derived(d.identification);
	const locked = $derived(mt.locked);
	const E = $derived(mt.fieldErrors);
	const errs = (k: string) => E[k] ?? [];
	const dry = $derived(mt.check && mt.checkedKey === mt.key ? mt.check.derived : null);
	const spacing = $derived(dry ? dry.grid_df_hz : id.grid_points && Number.isFinite(d.fs_hz) ? d.fs_hz / id.grid_points : null);
</script>

<section class="aq-panel" aria-labelledby="mtwr-id-title" data-testid="mtwr-identification">
	<div class="aq-head"><h2 id="mtwr-id-title">Identification</h2><span class="aq-sub">Noise from every drive at a low level, before the first play.</span></div>
	<div class="aq-fields">
		<div class="tf">
			<label class="lbl" for="mtwr-grid">Grid</label>
			<select id="mtwr-grid" class="field" value={id.grid_points === null ? '' : String(id.grid_points)} disabled={locked} onchange={(e) => (id.grid_points = e.currentTarget.value === '' ? null : Number(e.currentTarget.value))} data-testid="mtwr-grid">
				<option value="">The smallest at 1 Hz or finer</option>
				{#each GRID_POINTS as n (n)}<option value={String(n)}>{n} points{Number.isFinite(d.fs_hz) ? `, ${formatNumber(d.fs_hz / n, 3)} Hz` : ''}</option>{/each}
			</select>
		</div>
		<NumberField id="mtwr-id-level" label="Level" unit="dB" step={1} max={0} bind:value={id.level_db} errors={errs('identification.level_db')} help="Against the reference's own level, at every control." disabled={locked} testid="mtwr-id-level" />
		<NumberField id="mtwr-id-vrms" label="Drive at most" unit="V rms" step={0.1} min={0} bind:value={id.max_drive_vrms} errors={errs('identification.max_drive_vrms')} help="The noise on any drive stays under this." disabled={locked} testid="mtwr-id-vrms" />
		<NumberField id="mtwr-id-coh" label="Coherence floor" step={0.05} min={0} max={1} bind:value={id.coherence_floor} errors={errs('identification.coherence_floor')} help="A line under it is not trusted." disabled={locked} testid="mtwr-id-coherence" />
	</div>
	<dl class="facts" data-testid="mtwr-id-facts">
		<div><dt>Grid spacing</dt><dd class="num" data-testid="mtwr-id-spacing">{spacing === null ? '-' : `${formatNumber(spacing, 4)} Hz${dry ? `, ${dry.grid_points} points` : ''}`}</dd></div>
		<div><dt>Identification takes</dt><dd class="num" data-testid="mtwr-id-time">{dry ? `at most ${clock(dry.identification_s)}` : mt.checking ? 'Checking' : 'Stated once the setup checks'}</dd></div>
		<div><dt>Record</dt><dd class="num">{dry ? `${dry.grid.record_len} frames, ${formatNumber(dry.grid.record_s, 4)} s` : '-'}</dd></div>
	</dl>
</section>

<style>
	.tf {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.lbl {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.facts {
		display: grid;
		grid-template-columns: repeat(3, minmax(0, 1fr));
		gap: var(--sp-2) var(--sp-3);
		margin: var(--sp-3) 0 0;
	}

	.facts div {
		display: flex;
		flex-direction: column;
	}

	.facts dt {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.facts dd {
		margin: 0;
		font-size: var(--text-sm);
	}
</style>
