<script lang="ts">
	/**
	 * What ends a run or holds it down besides each control's own bands: how much of a control's
	 * response may be outside its abort lines, how long an error may grow, and the limits on
	 * combinations of controls. Limit channels have their ceilings on their rows, under Channels.
	 */
	import NumberField from '../NumberField.svelte';
	import MimoFields, { type FieldSpec } from './MimoFields.svelte';
	import { ABORT_KEYS, defaultMimoSetup } from './mimoSetup';
	import type { MimoState } from './mimoStore.svelte';
	import MimoVirtualLimits from './MimoVirtualLimits.svelte';

	interface Props {
		mimo: MimoState;
	}
	let { mimo }: Props = $props();

	const c = $derived(mimo.setup.control);
	const locked = $derived(mimo.locked);
	const E = $derived(mimo.fieldErrors);
	const W = $derived(mimo.fieldWarnings);
	const what = $derived(c.abort_on === 'bands' ? 'Bands' : 'Lines');

	const DIVERGE: FieldSpec[] = [{ section: 'control', key: 'max_loops_out', label: 'Diverging loops to abort', integer: true, step: 1, min: 1, help: 'Loops in a row with a growing error on one control that trip the divergence abort.' }];

	function usual() {
		const base = defaultMimoSetup().control;
		Object.assign(mimo.setup.control, Object.fromEntries(ABORT_KEYS.map((k) => [k, base[k]])));
	}
</script>

<div class="stack">
	<section class="aq-panel" aria-labelledby="ml-title" data-testid="envelope-abort">
		<div class="aq-head">
			<h2 id="ml-title">Envelope Abort</h2>
			<span class="aq-spacer"></span>
			<button class="btn ghost sm" onclick={usual} disabled={locked} title="Put every setting here back to its usual value" data-testid="limits-defaults">Defaults</button>
		</div>
		<div class="aq-group">
			<div class="judge">
				<div class="aq-seg" role="radiogroup" aria-label="The envelope abort judges">
					<button type="button" role="radio" aria-checked={c.abort_on === 'lines'} disabled={locked} onclick={() => (c.abort_on = 'lines')} data-testid="abort-on-lines">Lines</button>
					<button type="button" role="radio" aria-checked={c.abort_on === 'bands'} disabled={locked} onclick={() => (c.abort_on = 'bands')} data-testid="abort-on-bands">Bands</button>
				</div>
				<p class="aq-muted aq-small">
					{c.abort_on === 'lines'
						? "Each line of a control's response against its own alarm and abort lines."
						: "Each fractional-octave band's mean response against the mean of its lines' alarm and abort lines, on the bands the band average law controls. The alarm counts bands too."}
				</p>
			</div>
			<div class="aq-fields">
				<div class="as">
					<span class="lbl" id="ml-as">{what} out given as</span>
					<div class="aq-seg" role="radiogroup" aria-labelledby="ml-as">
						<button type="button" role="radio" aria-checked={c.lines_out_as === 'percent'} disabled={locked} onclick={() => (c.lines_out_as = 'percent')} data-testid="lines-out-percent">Percent</button>
						<button type="button" role="radio" aria-checked={c.lines_out_as === 'count'} disabled={locked} onclick={() => (c.lines_out_as = 'count')} data-testid="lines-out-count">Count</button>
					</div>
				</div>
				{#if c.lines_out_as === 'percent'}
					<NumberField id="mc-max-lines-out-pct" label="{what} out to abort" unit="%" step={1} min={0} max={100} bind:value={c.max_lines_out_percent} errors={E['control.max_lines_out_percent'] ?? []} warnings={W['control.max_lines_out_percent'] ?? []} help="Percent of the {what.toLowerCase()} with abort lines on one control that, outside them in one loop, abort the run; rounded up, at least 1. Fewer show in the alarm. Usual: 10." disabled={locked} testid="mimo-max_lines_out_percent" />
				{:else}
					<NumberField id="mc-max-lines-out" label="{what} out to abort" integer step={1} min={1} bind:value={c.max_lines_out} errors={E['control.max_lines_out'] ?? []} warnings={W['control.max_lines_out'] ?? []} help="{what} outside one control's abort lines in one loop that abort the run. Fewer show in the alarm." disabled={locked} testid="mimo-max_lines_out" />
				{/if}
				{#if c.abort_on === 'bands'}
					<NumberField id="mc-abort-bands" label="Bands per octave" integer step={1} min={1} max={48} nullable="Law's own" fallback={6} bind:value={c.abort_bands_per_octave} errors={E['control.abort_bands_per_octave'] ?? []} help="1 to 48. With Law's own ticked: the band average law's own bands, or a sixth of an octave for another law." disabled={locked} testid="mimo-abort_bands_per_octave" />
				{/if}
			</div>
		</div>

		<div class="aq-group">
			<h3>Divergence Abort</h3>
			<MimoFields {mimo} specs={DIVERGE} />
		</div>
	</section>

	<MimoVirtualLimits {mimo} />
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.judge {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2) var(--sp-3);
		margin-bottom: var(--sp-3);
	}

	.judge p {
		flex: 1;
		min-width: 240px;
		margin: 0;
	}

	.as {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}
</style>
