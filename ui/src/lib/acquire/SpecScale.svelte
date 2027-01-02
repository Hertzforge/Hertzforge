<script lang="ts">
	/**
	 * The test spec run at more or less than it says: a multiplier, on the g RMS or on the PSD, or
	 * dB. The breakpoints stay as they were entered; the scaled spec is the service's, and what it
	 * comes to is shown beside what it was. Over the original it carries the mark and the warning a
	 * level above the spec has. A test whose spec is a pulse or a shock spectrum gives its own `on`:
	 * the multiplier is then on its peak g.
	 */
	import { formatFixed, formatNumber } from '$lib/viz/format';
	import AboveSpecTag from './AboveSpecTag.svelte';
	import Findings from './Findings.svelte';
	import NumberField from './NumberField.svelte';
	import { aboveSpec } from './aboveSpec';
	import type { FieldErrors } from './setup';

	/** The scale as the service applied it: with a profile's g RMS and rows, where the spec is one. */
	interface Applied {
		db: number;
		message: string;
		spec_grms_g?: number;
		grms_g?: number;
		rows?: { freq_hz: number; spec_g2_hz: number; g2_hz: number }[];
	}

	/** The spec before and after the scale, where the test states it in its own units. */
	interface Scaled {
		db: number;
		message: string;
		whole: { at: string; before: string; after: string };
		rows: { at: string; before: string; after: string }[];
	}

	interface Props {
		acq: {
			setup: { scale: { how: 'none' | 'multiplier' | 'db'; on?: string; multiplier: number; db: number } };
			locked: boolean;
			fieldErrors: FieldErrors;
			fieldWarnings: FieldErrors;
			readonly derived?: { scale?: Applied } | null;
		};
		/** The scale's value in the configuration, where its findings are. */
		at?: string;
		/** What a multiplier can be on: its name on the wire, its name in words, and 2x of it in dB. */
		on?: readonly (readonly [string, string, string])[];
		sub?: string;
		/** The scaled spec, where it is not a random profile's `derived.scale`. */
		shown?: Scaled | null;
	}
	let {
		acq,
		at = 'profile.scale.value',
		on = [
			['g_rms', 'g RMS', '+6 dB'],
			['psd', 'PSD', '+3 dB']
		],
		sub = 'Runs the whole profile higher or lower. Its shape and the rows above stay as entered.',
		shown
	}: Props = $props();

	const s = $derived(acq.setup.scale);
	const locked = $derived(acq.locked);
	const errors = $derived(acq.fieldErrors[at] ?? []);
	const warnings = $derived((acq.fieldWarnings[at] ?? []).map((message) => ({ level: 'warning' as const, message })));
	function table(x: Applied): Scaled['rows'] {
		const whole = { at: 'Whole band', before: `${formatFixed(x.spec_grms_g ?? NaN)} g RMS`, after: `${formatFixed(x.grms_g ?? NaN)} g RMS` };
		return [whole, ...(x.rows ?? []).map((r) => ({ at: `${formatNumber(r.freq_hz)} Hz`, before: `${formatNumber(r.spec_g2_hz, 4)} g²/Hz`, after: `${formatNumber(r.g2_hz, 4)} g²/Hz` }))];
	}
	const applied = $derived(shown === undefined ? (acq.derived?.scale ?? null) : shown);
	const done = $derived(s.how === 'none' ? null : applied);
	/** What it was and what it comes to: the whole first, then row by row; null where the test says it in words alone. */
	const rows = $derived(!done ? null : 'whole' in done ? [done.whole, ...done.rows] : done.rows ? table(done) : null);
	const HOW = [
		['none', 'As Entered'],
		['multiplier', 'Multiplier'],
		['db', 'dB']
	] as const;
	const basis = $derived(on.find(([id]) => id === s.on) ?? on[0]);
</script>

<section class="aq-panel" class:above={done !== null && aboveSpec(done.db)} aria-labelledby="scale-title" data-testid="scale-panel">
	<div class="aq-head">
		<h2 id="scale-title">Scale the Test Spec</h2>
		<span class="aq-sub">{sub}</span>
		{#if done && aboveSpec(done.db)}<AboveSpecTag testid="scale-above" />{/if}
	</div>

	<div class="line">
		<div class="aq-seg" role="radiogroup" aria-label="Scale the test spec by">
			{#each HOW as [how, label] (how)}
				<button type="button" role="radio" aria-checked={s.how === how} disabled={locked} onclick={() => (s.how = how)} data-testid="scale-{how}">{label}</button>
			{/each}
		</div>
		{#if s.how === 'multiplier'}
			<NumberField id="scale-x" label="Multiply by" compact unit="x" bind:value={s.multiplier} {errors} disabled={locked} testid="scale-multiplier-value" />
			{#if on.length > 1}
				<span class="aq-small">on</span>
				<div class="aq-seg" role="radiogroup" aria-label="The multiplier is on">
					{#each on as [id, label] (id)}
						<button type="button" role="radio" aria-checked={s.on === id} disabled={locked} onclick={() => (s.on = id)} data-testid="scale-on-{id}">{label}</button>
					{/each}
				</div>
			{/if}
			<span class="aq-muted aq-small">2x on {basis[1]} is {basis[2]}</span>
		{:else if s.how === 'db'}
			<NumberField id="scale-db" label="Scale by" compact unit="dB" bind:value={s.db} {errors} disabled={locked} testid="scale-db-value" />
		{/if}
	</div>

	<Findings items={warnings} />

	{#if done}
		<p class="said" data-testid="scale-said">{done.message}</p>
		{#if rows}
			<div class="aq-scroll">
				<table class="aq-table ba" data-testid="scale-table">
					<thead>
						<tr><th>Frequency</th><th class="num">Before</th><th class="num">After</th></tr>
					</thead>
					<tbody>
						{#each rows as r, i (i)}
							<tr class:whole={i === 0}><td class:num={i > 0} class:left={i > 0}>{r.at}</td><td class="num">{r.before}</td><td class="num">{r.after}</td></tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	{:else if s.how !== 'none'}
		<p class="aq-muted aq-small">Before and after come back once the setup and the channel table have no errors.</p>
	{/if}
</section>

<style>
	.above {
		border-color: var(--above-1);
	}

	.line {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-3);
		align-items: center;
	}

	.line :global(.nf) {
		width: 130px;
	}

	.said {
		margin: var(--sp-3) 0 var(--sp-2);
	}

	.ba {
		max-width: 480px;
	}

	.whole td {
		font-weight: var(--weight-strong);
	}

	.left {
		text-align: left;
	}
</style>
