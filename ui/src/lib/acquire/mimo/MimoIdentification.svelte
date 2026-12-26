<script lang="ts">
	/**
	 * How the run learns the FRF before it controls: from a stored model or by its own
	 * identification, how that is driven and averaged, the gates it must pass, and whether the run
	 * holds for the prediction after it.
	 */
	import ModelSource from '../model/ModelSource.svelte';
	import MimoFields, { type FieldSpec } from './MimoFields.svelte';
	import { defaultMimoSetup } from './mimoSetup';
	import type { MimoState } from './mimoStore.svelte';

	interface Props {
		mimo: MimoState;
	}
	let { mimo }: Props = $props();

	const d = $derived(mimo.setup);
	const locked = $derived(mimo.locked);

	const IDENT: FieldSpec[] = [
		{ section: 'identification', key: 'level_db', label: 'Identification level', unit: 'dB', step: 1, min: -60, max: 0, help: 'Of the control response, relative to the reference. Uncorrelated random on every drive steps up until the response is there.' },
		{ section: 'identification', key: 'frames', label: 'Identification frames', integer: true, step: 8, min: 1, max: 4096, help: 'At least twice the number of drives; ten times is better.' },
		{ section: 'identification', key: 'noise_frames', label: 'Noise-floor frames', integer: true, step: 8, min: 0, max: 4096, help: 'Measured with the drives off, before identification.' }
	];
	const GATES: FieldSpec[] = [
		{ section: 'identification', key: 'coherence_floor', label: 'Coherence floor', step: 0.05, min: 0, max: 1, help: "Each control's multiple coherence over the band must reach this, or the run holds at the gate." },
		{ section: 'identification', key: 'condition_limit', label: 'Condition limit', step: 100, min: 1, help: "The FRF's condition number on any line must stay under this, or the run holds at the gate." }
	];
</script>

<section class="aq-panel" aria-labelledby="mi-title" data-testid="mimo-identification">
	<div class="aq-head">
		<h2 id="mi-title">Identification</h2>
		<span class="aq-spacer"></span>
		<button class="btn ghost sm" onclick={() => (d.identification = defaultMimoSetup().identification)} disabled={locked} title="Put every setting here back to its usual value" data-testid="identification-defaults">Defaults</button>
	</div>
	<div class="aq-group">
		<div data-testid="model-card"><ModelSource model={mimo.model} /></div>
		<MimoFields {mimo} specs={IDENT} />
		<div class="tog">
			<label class="aq-switch" for="mc-review">
				<input id="mc-review" type="checkbox" role="switch" checked={d.identification.review} disabled={locked} onchange={(e) => (d.identification.review = e.currentTarget.checked)} data-testid="mimo-review" />
				<span class="track" aria-hidden="true"><span class="thumb"></span></span>
				<span>Hold for the prediction after identification</span>
				<span class="word">{d.identification.review ? 'On' : 'Off'}</span>
			</label>
			<p class="help">Nothing drives at test level until you have read the prediction and engaged. Off: the run engages by itself when the gates pass.</p>
		</div>
	</div>

	<div class="aq-group">
		<h3>Gates</h3>
		<p class="aq-lead">Checked once identification is done. A failed gate holds the run until you override it in your own words, or change the setup.</p>
		<MimoFields {mimo} specs={GATES} />
	</div>
</section>

<style>
	/* The switch's hidden input is placed against this, so it stays in the page's own scroll. */
	section {
		position: relative;
	}

	.tog {
		margin-top: var(--sp-3);
	}

	.help {
		margin: 2px 0 0;
		font-size: var(--text-xs);
		color: var(--text-3);
	}
</style>
