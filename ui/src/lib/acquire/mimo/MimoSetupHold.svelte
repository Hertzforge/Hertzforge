<script lang="ts">
	/**
	 * The holds that earlier checks left open on this setup, in a run that uses no stored model. A
	 * run that identifies only lists them; one with a loaded identification set waits for a person's
	 * reason, which is about every hold listed.
	 */
	import ModelMark from '../model/ModelMark.svelte';
	import ModelReason from '../model/ModelReason.svelte';
	import { closedWords, holdKey, openHoldWords, plainWords, recordedWords, type Answer } from '../model/model';
	import type { MimoState } from './mimoStore.svelte';

	interface Props {
		mimo: MimoState;
	}
	let { mimo }: Props = $props();

	const h = $derived(mimo.status?.setup_hold ?? null);
	const why = $derived(mimo.setupHoldWhy);
	let ackOpen = $state(false);
	const VERB = 'Acknowledge the Hold';
	const ANSWER: Answer = {
		title: 'Go On After an Earlier Hold',
		then: 'When you confirm, the run goes on from the loaded identification set to its prediction.',
		confirm: 'Go On With This Reason'
	};
</script>

{#if h}
	<section class="aq-panel hold" class:blocked={h.waiting} aria-labelledby="sh-title" data-testid="setup-hold" data-waiting={h.waiting}>
		<div class="aq-head">
			<h2 id="sh-title">{h.open_holds.length > 1 ? 'Earlier Holds on This Setup' : 'Earlier Hold on This Setup'}</h2>
			<span class="aq-spacer"></span>
			{#if h.acknowledged}<ModelMark mark="pass" word="Acknowledged" />{:else}<ModelMark mark="fail" word={h.open_holds.length > 1 ? `${h.open_holds.length} Open Holds` : 'Open Hold'} />{/if}
		</div>
		<p class="aq-notice aq-small" class:warn={!h.acknowledged} role={h.waiting ? 'alert' : 'status'} data-testid="setup-hold-message">{plainWords(h.message)}</p>
		{#if h.open_holds.length}
			<ul class="aq-small" data-testid="setup-hold-list" data-count={h.open_holds.length}>
				{#each h.open_holds as o (holdKey(o))}<li data-seq={o.seq}>{openHoldWords(o)}</li>{/each}
			</ul>
		{/if}
		{#if h.acknowledged}
			<p class="aq-small" data-testid="setup-hold-acknowledged">Reason given: "{h.acknowledged.reason}" ({h.acknowledged.by}). {closedWords(h.acknowledged.closes)} {recordedWords(h.acknowledged.recorded_in, true)}</p>
		{/if}
		{#if h.waiting}
			<div class="aq-actions">
				<button class="btn" disabled={why !== null} title={why ?? undefined} onclick={() => (ackOpen = true)} data-testid="setup-hold-acknowledge">Go On With a Reason</button>
				{#if why}<span class="aq-muted aq-small">{why}</span>{/if}
			</div>
		{/if}
	</section>
{/if}

<ModelReason
	bind:open={ackOpen}
	answer={ANSWER}
	about="Say why the setup can be driven after what the earlier checks found."
	closes={h?.open_holds ?? []}
	only
	refusal={mimo.refusal?.verb === VERB ? [`${mimo.refusal.title}: ${mimo.refusal.message}`, ...mimo.refusal.facts].join(' ') : null}
	busy={mimo.busy !== null}
	send={(name, text) => mimo.acknowledgeSetupHold(name, text)}
	stop={() => mimo.stop()}
/>

<style>
	.hold {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		margin-bottom: var(--sp-3);
	}

	.hold.blocked {
		border: 2px solid var(--amber-2);
	}

	.hold p,
	.hold ul {
		margin: 0;
	}

	.hold ul {
		padding-left: 18px;
	}
</style>
