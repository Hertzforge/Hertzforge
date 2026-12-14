<script lang="ts">
	/**
	 * The unseen drive's hold: the next play was not sent because too much of its drive is drive the
	 * controls do not see (drives working against each other) or drive outside the band; on a setup
	 * with as many controls as drives or more, drive outside the band alone. The card gives the reason, the
	 * refused drive's reading, and the choices the hold offers: play the last drive that was played
	 * once more at the lower of the rung it was played at and the rung in force, take it one rung below
	 * that, or end the run. No answer raises the level. New Run, Stop and Abort stay on the run bar.
	 */
	import { formatNumber } from '$lib/viz/format';
	import type { MimoTwrStore } from './mtwrStore.svelte';
	import { UNSEEN_CHOICE_WORDS } from './mtwrWords';

	interface Props {
		mt: MimoTwrStore;
		compact?: boolean;
	}
	let { mt, compact = false }: Props = $props();

	const hold = $derived(mt.now?.unseen_hold ?? null);
	const drives = $derived(mt.runDrives);
	const act = $derived(mt.own.unseen);
	const wide = $derived(mt.judgesInBand);
</script>

{#if hold}
	<div class="hold" role="alert" data-testid="mtwr-unseen-hold">
		<p class="head">
			<svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true"><rect x="3.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" /><rect x="8.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" /></svg>
			<strong>{wide ? 'Holding: Too Much Unseen Drive' : 'Holding: Too Much Drive Outside the Band'}</strong>
		</p>
		<p class="msg" data-testid="mtwr-unseen-hold-why">{hold.message}</p>
		{#if !compact}
			{#if hold.reading}
				<p class="aq-small" data-testid="mtwr-unseen-hold-reading">
					The refused drive: {formatNumber(hold.reading.share_pct, 3)} % of its energy {wide ? 'unseen' : 'outside the band'}; {wide ? 'unseen peak' : 'peak outside the band'} {hold.reading.peak_pct
						.map((p, i) => `${formatNumber(p, 3)} % of drive ${drives[i] ?? i + 1}'s ceiling (${formatNumber(hold.reading?.peak_v[i] ?? 0, 3)} V)`)
						.join(', ')}.
				</p>
			{/if}
			<div class="choices">
				{#each hold.choices as c (c)}
					<button class="btn" class:primary={c !== 'end'} aria-disabled={!act.enabled} class:off={!act.enabled} title={act.reason ?? UNSEEN_CHOICE_WORDS[c].help} onclick={() => act.enabled && mt.answerUnseenHold(c)} data-testid="mtwr-unseen-{c}">{UNSEEN_CHOICE_WORDS[c].label}</button>
				{/each}
			</div>
			{#if act.reason}<p class="aq-small why">{act.reason}</p>{/if}
		{/if}
	</div>
{/if}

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

	.msg {
		font-size: var(--text-sm);
	}

	.choices {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}

	.why {
		color: var(--text-2);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
