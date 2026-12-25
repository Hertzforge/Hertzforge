<script lang="ts">
	/**
	 * A hold that an earlier check left open on this setup, in a run that uses no stored model. A run
	 * that identifies only says so; one with a loaded identification set waits for a person's reason.
	 */
	import OverrideDialog from '../OverrideDialog.svelte';
	import MimoModelMark from './MimoModelMark.svelte';
	import type { MimoState } from './mimoStore.svelte';

	interface Props {
		mimo: MimoState;
	}
	let { mimo }: Props = $props();

	const h = $derived(mimo.status?.setup_hold ?? null);
	const why = $derived(mimo.setupHoldWhy);
	let ackOpen = $state(false);
	const VERB = 'Acknowledge the Hold';
</script>

{#if h}
	<section class="aq-panel hold" class:blocked={h.waiting} aria-labelledby="sh-title" data-testid="setup-hold" data-waiting={h.waiting}>
		<div class="aq-head">
			<h2 id="sh-title">Earlier Hold on This Setup</h2>
			<span class="aq-spacer"></span>
			{#if h.acknowledged}<MimoModelMark mark="pass" word="Acknowledged" />{:else}<MimoModelMark mark="fail" word="Open Hold" />{/if}
		</div>
		<p class="aq-notice aq-small" class:warn={!h.acknowledged} role={h.waiting ? 'alert' : 'status'} data-testid="setup-hold-message">{h.message}</p>
		{#if h.acknowledged}
			<p class="aq-small" data-testid="setup-hold-acknowledged">Acknowledged: "{h.acknowledged.reason}" ({h.acknowledged.by}). Recorded in {h.acknowledged.recorded_in.join(' and ')}.</p>
		{/if}
		{#if h.waiting}
			<div class="aq-actions">
				<button class="btn" disabled={why !== null} title={why ?? undefined} onclick={() => (ackOpen = true)} data-testid="setup-hold-acknowledge">{VERB}</button>
			</div>
		{/if}
	</section>
{/if}

<OverrideDialog
	acq={mimo.acq}
	bind:open={ackOpen}
	variant={{
		title: 'Go On After an Earlier Hold',
		lead: h?.message ?? '',
		verb: 'Going on',
		confirm: 'Go On With This Reason',
		send: (text) => mimo.acknowledgeSetupHold(text),
		refusal: mimo.refusal?.verb === VERB ? [`${mimo.refusal.title}: ${mimo.refusal.message}`, ...mimo.refusal.facts].join(' ') : null,
		busy: mimo.busy !== null
	}}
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

	.hold p {
		margin: 0;
	}
</style>
