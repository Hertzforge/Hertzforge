<script lang="ts">
	/**
	 * The prediction hold: the run waits because part of some controls' references is out of reach.
	 * For each held control, what the engine holds on (the part unreachable on the trusted lines and
	 * the part the identification cannot see, together) with the two parts beside it, against its
	 * gate, and the two choices: judge it against the reference the drives can reach (said on the
	 * record), or widen its gate over that number. Resolve sends every answer at once; New Run, Stop
	 * and Abort stay on the card.
	 */
	import NumberField from '../NumberField.svelte';
	import { formatNumber } from '$lib/viz/format';
	import { outOfReachPct, widenedGateMin, type MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
		compact?: boolean;
	}
	let { mt, compact = false }: Props = $props();

	const held = $derived(mt.heldControls);
	const resolve = $derived(mt.own.resolve);
	const off = $derived(!mt.isController || !!mt.busy);
</script>

<div class="hold" role="alert" data-testid="mtwr-hold">
	<p class="head">
		<svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true"><rect x="3.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" /><rect x="8.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" /></svg>
		<strong>Holding: Part of a Reference Is Out of Reach</strong>
	</p>
	<p class="msg">Part of {held.length === 1 ? 'one control' : `${held.length} controls`}' references is out of reach: no drive can reach it, or the identification cannot see it. Choose for each; nothing plays until every one is answered.</p>
	{#if !compact}
		<ul>
			{#each held as c (c.channel)}
				{@const a = mt.holdChoices[c.channel]}
				<li data-testid="mtwr-hold-{c.channel}">
					<p class="who"><strong>Control {c.channel}</strong></p>
					<p class="aq-small" data-testid="mtwr-hold-{c.channel}-out">{formatNumber(outOfReachPct(c), 3)} % of its rms out of reach: {formatNumber(c.unreachable_pct, 3)} % unreachable on the trusted lines and {formatNumber(c.untrusted_pct, 3)} % the identification cannot see. Its gate is {formatNumber(c.gate_pct, 3)} %.</p>
					<fieldset>
						<legend class="sr">Control {c.channel}'s choice</legend>
						<label><input type="radio" name="mtwr-hold-{c.channel}" checked={a?.choice === 'judge_reachable'} disabled={off} onchange={() => mt.choose(c.channel, 'judge_reachable')} data-testid="mtwr-hold-{c.channel}-reachable" /> Judge it against the reachable reference</label>
						<label><input type="radio" name="mtwr-hold-{c.channel}" checked={a?.choice === 'widen_tolerance'} disabled={off} onchange={() => mt.choose(c.channel, 'widen_tolerance')} data-testid="mtwr-hold-{c.channel}-widen" /> Widen its gate</label>
						{#if a?.choice === 'widen_tolerance'}
							<NumberField compact id="mtwr-hold-gate-{c.channel}" label="Control {c.channel}'s widened gate" unit="%" step={1} min={widenedGateMin(c)} max={100} value={a.gate_pct} onchange={(v) => mt.choose(c.channel, 'widen_tolerance', v ?? NaN)} disabled={off} testid="mtwr-hold-{c.channel}-gate" />
						{/if}
					</fieldset>
				</li>
			{/each}
		</ul>
		{#if resolve.reason}<p class="aq-small why" data-testid="mtwr-hold-why">{resolve.reason}</p>{/if}
		<button class="btn primary" aria-disabled={!resolve.enabled} class:off={!resolve.enabled} title={resolve.reason ?? 'Send every answer; the run goes on to review.'} onclick={() => resolve.enabled && mt.resolveHold()} data-testid="mtwr-hold-resolve">Resolve the Hold</button>
	{/if}
</div>

<style>
	.hold {
		display: flex;
		flex-direction: column;
		gap: 6px;
		padding: var(--sp-2);
		border: 2px solid var(--amber-2);
		border-radius: var(--radius-md);
	}

	p {
		margin: 0;
	}

	.head {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: var(--text-sm);
	}

	.msg,
	.who {
		font-size: var(--text-sm);
	}

	ul {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	fieldset {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px var(--sp-3);
		margin: 2px 0 0;
		padding: 0;
		font-size: var(--text-xs);
		border: 0;
	}

	label {
		display: inline-flex;
		align-items: center;
		gap: 4px;
	}

	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
	}

	.why {
		color: var(--text-2);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
