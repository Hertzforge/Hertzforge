<script lang="ts">
	/**
	 * How the test is controlled once the FRF is known: the control law and its parameters (drawn
	 * from the law's own manifest, so nothing here is specific to a law), the FRF during the run, how
	 * each loop estimates the spectra, and the caps and budgets the core holds the law to. The law is
	 * fixed once the run starts.
	 */
	import Findings from '../Findings.svelte';
	import { frfUpdateParams } from '../law/lawForm';
	import LawPanel from '../law/LawPanel.svelte';
	import NumberField from '../NumberField.svelte';
	import SampleRateField from '$lib/acquire/SampleRateField.svelte';
	import { N_PTS_OPTIONS } from '../setup';
	import MimoFields, { type FieldSpec } from './MimoFields.svelte';
	import { ABORT_KEYS, defaultMimoSetup } from './mimoSetup';
	import type { MimoState } from './mimoStore.svelte';

	interface Props {
		mimo: MimoState;
	}
	let { mimo }: Props = $props();

	const d = $derived(mimo.setup);
	const locked = $derived(mimo.locked);
	const E = $derived(mimo.fieldErrors);
	const law = $derived(mimo.law);
	const laws = $derived(mimo.mimoLaws);
	const admitted = $derived(mimo.check && mimo.checkedKey === mimo.key ? mimo.check.law : null);
	const shape = $derived(mimo.check && mimo.checkedKey === mimo.key ? mimo.check.shape.shape : null);

	/** The law's settings of the FRF's update: shown with the choice to update it. */
	const updateParams = $derived(frfUpdateParams(law));

	const errs = (k: string) => E[k] ?? [];
	const warns = (k: string) => mimo.fieldWarnings[k] ?? [];

	const SHAPE_WORDS: Record<string, string> = {
		square: 'as many controls as drives',
		more_controls_than_drives: 'more controls than drives',
		fewer_controls_than_drives: 'fewer controls than drives'
	};

	const ESTIMATION: FieldSpec[] = [
		{ section: 'estimation', key: 'frames_per_loop', label: 'Frames per loop', integer: true, step: 1, min: 1, max: 1024, help: 'Welch frames averaged in one control loop. More is steadier and makes each loop longer.' },
		{ section: 'estimation', key: 'overlap', label: 'Overlap', unit: 'of a frame', step: 0.25, min: 0, max: 0.75, help: 'From 0 to 0.75. Half a frame is usual with the Hann window.' },
		{ section: 'estimation', key: 'memory_loops', label: 'Averaging memory', unit: 'loops', integer: true, step: 1, min: 1, max: 64, help: 'How many loops the estimate remembers. 1 uses only the latest loop.' }
	];
	const CAPS: FieldSpec[] = [
		{ section: 'control', key: 'cap_up_db', label: 'Rise cap', unit: 'dB per loop', step: 0.5, min: 0, max: 6, help: "The most each drive's PSD may rise in one loop, whatever the law asks." },
		{ section: 'control', key: 'cap_down_db', label: 'Fall cap', unit: 'dB per loop', step: 0.5, min: 0, help: "The most each drive's PSD may fall in one loop." },
		{ section: 'control', key: 'law_budget', label: 'Law time budget', unit: 'of a loop', step: 0.05, min: 0, max: 1, help: 'A law call that takes longer is a miss; the previous drive is kept.' },
		{ section: 'control', key: 'law_misses', label: 'Misses before a stop', integer: true, step: 1, min: 1, max: 100, help: 'Unusable law calls in a row (late, failed or refused by the output check) that stop the run with its ramp.' },
		{ section: 'control', key: 'level_ramp_s', label: 'Level ramp', unit: 's', step: 0.5, min: 0, max: 60, help: 'Ramp time of every level change.' },
		{ section: 'control', key: 'shutdown_ramp_s', label: 'Shutdown ramp', unit: 's', step: 0.5, min: 0, max: 60, help: 'Ramp time of a controlled stop. An abort does not ramp.' }
	];

	function usual() {
		if (locked) return;
		const base = defaultMimoSetup();
		d.estimation = { ...base.estimation, fs_hz: d.estimation.fs_hz, n_pts: d.estimation.n_pts };
		// What ends a run is set, and put back, under Limits.
		d.control = { ...base.control, ...Object.fromEntries(ABORT_KEYS.map((k) => [k, d.control[k]])) };
		d.frf = base.frf;
		for (const p of updateParams) d.law.params[p.key] = p.default;
	}
</script>

<div class="cols">
	<LawPanel
		{laws}
		{law}
		chosenId={d.law.id}
		values={d.law.params}
		subtitle="Fixed once the run starts; it can be changed at the prediction, before engaging."
		{locked}
		connected={mimo.connected}
		busy={mimo.busy}
		problems={mimo.lawProblems}
		errors={E}
		channelLabels={mimo.labels}
		onchoose={(id) => mimo.chooseLaw(id)}
		onimport={(path) => mimo.importLaw(path)}
	>
		{#snippet facts(l)}
			<div class="wide"><dt>Supports</dt><dd>{(l.shapes ?? []).map((s) => SHAPE_WORDS[s] ?? s).join('; ') || '-'}</dd></div>
		{/snippet}
		{#snippet notice()}
			{#if admitted && !admitted.admitted}
				<p class="aq-notice warn aq-small" role="alert">This law does not admit this test{shape ? ` (${SHAPE_WORDS[shape]})` : ''}; the check above says why.</p>
			{/if}
		{/snippet}
	</LawPanel>

	<section class="aq-panel" aria-labelledby="loop-title" data-testid="loop-panel">
		<div class="aq-head">
			<h2 id="loop-title">The Loop</h2>
			<span class="aq-sub">Every field starts at the service's usual value.</span>
			<span class="aq-spacer"></span>
			<button class="btn ghost sm" onclick={usual} disabled={locked} title="Put every setting here back to its usual value">Defaults</button>
		</div>

		<div class="aq-group">
			<h3>FRF During the Run</h3>
			<div class="frf">
				<div class="aq-seg" role="radiogroup" aria-label="FRF during the run">
					<button type="button" role="radio" aria-checked={d.frf === 'hold'} disabled={locked} onclick={() => (d.frf = 'hold')} data-testid="frf-hold">Hold</button>
					<button type="button" role="radio" aria-checked={d.frf === 'update'} disabled={locked} onclick={() => (d.frf = 'update')} data-testid="frf-update">Update</button>
				</div>
				<p class="aq-muted aq-small">
					{d.frf === 'hold' ? 'The law uses the FRF from identification for the whole run.' : "The law measures the FRF again from the drive and the response of each loop, averages it over the loops, and replaces identification's with it a little at a time. For an article whose response changes with level."}
				</p>
			</div>
			<Findings items={errs('control.frf').map((message) => ({ level: 'error' as const, message }))} testid="frf-findings" />
			{#if d.frf === 'update' && updateParams.length}
				<div class="aq-fields update" data-testid="frf-update-params">
					{#each updateParams as p (p.key)}
						<NumberField id="law-{p.key}" label={p.label} unit={p.unit} integer={p.kind === 'integer'} step={p.step} min={p.min} max={p.max} value={d.law.params[p.key] as number} onchange={(v) => (d.law.params[p.key] = v ?? NaN)} errors={errs(`law.params.${p.key}`)} warnings={warns(`law.params.${p.key}`)} help="{p.help} Usual: {p.default}{p.unit ? ` ${p.unit}` : ''}." disabled={locked} testid="law-param-{p.key}" />
					{/each}
				</div>
			{/if}
		</div>

		<div class="aq-group">
			<h3>Estimation</h3>
			<div class="aq-fields">
				<SampleRateField id="mc-fs" label="Sample rate" unit="Hz" step={1024} min={256} max={204800} bind:value={d.estimation.fs_hz} errors={errs('estimation.fs_hz')} help="The station may run at a nearby rate; the run reports the one it uses." disabled={locked} testid="mimo-fs" />
				<div class="sel">
					<label for="mc-npts" class="lbl">Frame length</label>
					<select id="mc-npts" class="field num" bind:value={d.estimation.n_pts} disabled={locked}>
						{#each N_PTS_OPTIONS as n (n)}<option value={n}>{n} points</option>{/each}
					</select>
					<p class="help">Sets the line spacing: the sample rate over the frame length.</p>
					{#each errs('estimation.n_pts') as m (m)}<p class="err">{m}</p>{/each}
				</div>
				<div class="sel">
					<label for="mc-win" class="lbl">Window</label>
					<select id="mc-win" class="field" bind:value={d.estimation.window} disabled={locked}>
						<option value="hann">Hann</option>
						<option value="rectangular">Rectangular</option>
					</select>
				</div>
			</div>
			<div class="spaced"><MimoFields {mimo} specs={ESTIMATION} /></div>
		</div>

		<div class="aq-group">
			<h3>Caps and Budgets</h3>
			<p class="aq-lead">The core holds every law to these, whichever law it is.</p>
			<MimoFields {mimo} specs={CAPS} />
		</div>
	</section>
</div>

<style>
	.cols {
		/* The switches' hidden inputs are placed against this, so they stay in the page's own scroll. */
		position: relative;
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: var(--sp-3);
		align-items: start;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.frf {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2) var(--sp-3);
	}

	.frf p {
		flex: 1;
		min-width: 240px;
		margin: 0;
	}

	.update {
		margin-top: var(--sp-3);
	}

	.sel {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.help {
		margin: 2px 0 0;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.err {
		font-size: var(--text-xs);
		color: var(--amber-1);
	}

	.spaced {
		margin-top: var(--sp-3);
	}

	@container workspace (max-width: 1156px) {
		.cols {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
