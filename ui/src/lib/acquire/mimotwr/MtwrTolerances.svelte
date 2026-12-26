<script lang="ts">
	/**
	 * How a play is judged, and what ends a run whatever the law answers. A control passes a play when
	 * its rms error is within its gate; the envelope around its reference alarms and then aborts when
	 * the measured record leaves it. The guards hold every law to the same bounds.
	 */
	import NumberField from '../NumberField.svelte';
	import { defaultMtwrSetup } from './mtwrSetup';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
	}
	let { mt }: Props = $props();

	const d = $derived(mt.setup);
	const t = $derived(d.tolerances);
	const l = $derived(d.limits);
	const locked = $derived(mt.locked);
	const E = $derived(mt.fieldErrors);
	const errs = (k: string) => E[k] ?? [];
	const DEF = defaultMtwrSetup();

	type Guard = 'max_peak_rise_db' | 'max_line_rise_db' | 'first_drive_ratio' | 'divergence_plays' | 'law_misses';
	const GUARDS: { key: Guard; label: string; unit?: string; integer?: boolean; step: number; min?: number; max?: number; help: string }[] = [
		{ key: 'max_peak_rise_db', label: "A drive's peak rise a play", unit: 'dB', step: 1, min: 0, max: 120, help: "The most a drive's peak may rise from one play to the next beyond the step in level. A correction over it is not played." },
		{ key: 'max_line_rise_db', label: "A line's rise a play", unit: 'dB', step: 1, min: 0, max: 120, help: 'The same for any line of a drive.' },
		{ key: 'first_drive_ratio', label: 'First drive bound, times the reference', step: 0.25, min: 1, max: 10, help: "The first play's predicted response at each control is at most this times its reference's peak; a first drive over it is not played." },
		{ key: 'divergence_plays', label: 'Plays with a growing error', integer: true, step: 1, min: 1, help: 'Plays in a row at one level with the error rising that stop the run.' },
		{ key: 'law_misses', label: 'Law misses before a stop', integer: true, step: 1, min: 1, help: 'Unusable answers in a row (late, failed, or refused by these guards) that stop the run.' }
	];

	type Unseen = 'unseen_share_alarm_pct' | 'unseen_share_stop_pct' | 'unseen_peak_alarm_pct' | 'unseen_peak_stop_pct';
	const wide = $derived(d.drives.length > d.controls.length);
	const UNSEEN: { key: Unseen; label: string; help: string }[] = $derived(
		wide
			? [
					{ key: 'unseen_share_alarm_pct', label: 'Unseen share, alarm', help: "The unseen drive's share of the drive's energy; all drive outside the band, DC included, counts as unseen. At or over it, the play is shown and recorded with an alarm." },
					{ key: 'unseen_share_stop_pct', label: 'Unseen share, stop', help: 'At or over it, the play is not sent. A hardware station needs a number under 100.' },
					{ key: 'unseen_peak_alarm_pct', label: 'Unseen peak, alarm', help: "The unseen drive's peak on any drive, as a share of that drive's ceiling. At or over it, an alarm." },
					{ key: 'unseen_peak_stop_pct', label: 'Unseen peak, stop', help: 'At or over it, the play is not sent. A hardware station needs a number under 100.' }
				]
			: [
					{ key: 'unseen_share_alarm_pct', label: 'Outside the band share, alarm', help: "The drive outside the band's share of the drive's energy, DC included. At or over it, the play is shown and recorded with an alarm." },
					{ key: 'unseen_share_stop_pct', label: 'Outside the band share, stop', help: 'At or over it, the play is not sent. A hardware station needs a number under 100.' },
					{ key: 'unseen_peak_alarm_pct', label: 'Outside the band peak, alarm', help: "The drive outside the band's peak on any drive, as a share of that drive's ceiling. At or over it, an alarm." },
					{ key: 'unseen_peak_stop_pct', label: 'Outside the band peak, stop', help: 'At or over it, the play is not sent. A hardware station needs a number under 100.' }
				]
	);

	function usual() {
		if (locked) return;
		d.tolerances = { ...DEF.tolerances };
		d.limits = { ...DEF.limits };
	}
</script>

<div class="stack">
	<section class="aq-panel" aria-labelledby="mtwr-tol-title" data-testid="mtwr-tolerances">
		<div class="aq-head">
			<h2 id="mtwr-tol-title">Tolerances</h2>
			<span class="aq-sub">A play passes when every control's rms error is within its gate.</span>
			<span class="aq-spacer"></span>
			<button class="btn sm ghost" disabled={locked} onclick={usual} data-testid="mtwr-usual" title="Put every setting back to its usual value">Defaults</button>
		</div>
		<div class="aq-fields">
			<NumberField id="mtwr-gate" label="Gate, every control" unit="% rms" step={1} min={0} max={100} bind:value={t.gate_pct} errors={errs('tolerances.gate_pct')} help="A control with its own gate in Channels uses that one. Usual: {DEF.tolerances.gate_pct}." disabled={locked} testid="mtwr-gate" />
			<NumberField id="mtwr-env-alarm" label="Envelope alarm band" step={0.05} min={0} max={1} bind:value={t.envelope_alarm_frac} errors={errs('tolerances.envelope_alarm_frac')} help="Around the reference, as a share of its peak. Outside it the run alarms and goes on. Usual: {DEF.tolerances.envelope_alarm_frac}." disabled={locked} testid="mtwr-env-alarm" />
			<NumberField id="mtwr-env-abort" label="Envelope abort band" step={0.05} min={0} max={1} bind:value={t.envelope_abort_frac} errors={errs('tolerances.envelope_abort_frac')} help="Outside it the run aborts. Usual: {DEF.tolerances.envelope_abort_frac}." disabled={locked} testid="mtwr-env-abort" />
			<NumberField id="mtwr-env-points" label="Points outside before an abort" integer step={1} min={1} max={64} bind:value={t.envelope_points_out} errors={errs('tolerances.envelope_points_out')} help="Usual: {DEF.tolerances.envelope_points_out}, the first sample over the band. A larger count lets through an error that crosses the band and comes back within the count: with 8 at 8192 Hz, a tone of 512 to 1,500 Hz at up to 4 times the abort band never aborted." disabled={locked} testid="mtwr-env-points" />
		</div>
	</section>
	<section class="aq-panel" aria-labelledby="mtwr-guard-title" data-testid="mtwr-guards">
		<div class="aq-head"><h2 id="mtwr-guard-title">Guards on Any Law</h2><span class="aq-sub">Held whatever the law answers: a correction over a guard is not played.</span></div>
		<div class="aq-fields">
			{#each GUARDS as g (g.key)}
				<NumberField id="mtwr-{g.key}" label={g.label} unit={g.unit} integer={g.integer} step={g.step} min={g.min} max={g.max} value={l[g.key]} onchange={(v) => (l[g.key] = v ?? NaN)} errors={errs(`limits.${g.key}`)} help="{g.help} Usual: {DEF.limits[g.key]}." disabled={locked} testid="mtwr-{g.key}" />
			{/each}
		</div>
	</section>
	<section class="aq-panel" aria-labelledby="mtwr-unseen-title" data-testid="mtwr-unseen">
		<div class="aq-head">
			<h2 id="mtwr-unseen-title">{wide ? 'Unseen Drive' : 'Drive Outside the Band'}</h2>
			<span class="aq-sub"
				>{wide
					? 'This setup has more drives than controls, so some drive combinations cancel at the controls. Before each play, the part the controls do not see, and all drive outside the band, DC included, is held to these limits.'
					: 'Before each play, the drive outside the band, DC included, is held to these limits. With as many controls as drives or more, nothing in the band is judged here.'}</span
			>
		</div>
		<div class="aq-fields">
			{#each UNSEEN as g (g.key)}
				<NumberField
					id="mtwr-{g.key}"
					label={g.label}
					unit="%"
					step={1}
					min={0}
					max={100}
					nullable="Off"
					fallback={DEF.limits[g.key] ?? undefined}
					value={l[g.key]}
					onchange={(v) => (l[g.key] = v)}
					errors={errs(`limits.${g.key}`)}
					help="{g.help} Usual: {DEF.limits[g.key]} %. A hardware station needs both stops on every setup."
					disabled={locked}
					testid="mtwr-{g.key}"
				/>
			{/each}
		</div>
	</section>
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}
</style>
