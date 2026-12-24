<script lang="ts">
	/** A hold: what changed, in the service's words, and the words a person may give, which are the ones the service lists. Each needs a reason. */
	import type { FinderReleaseAction } from '$lib/protocol/modelFinder';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { dateWords, HOLD_WORDS } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();
	const hold = $derived(finder.now?.state === 'held' ? finder.now.hold : null);
	let reason = $state('');
	const WORDS: Record<FinderReleaseAction, { label: string; title: string }> = {
		continue: { label: 'Continue', title: 'Go on from the hold.' },
		end_climb: { label: 'End the Climb', title: 'Go straight to the closing survey and store the model.' }
	};
	const why = $derived(hold ? (finder.holdAction(hold.actions[0], reason).reason ?? null) : null);
	async function release(a: FinderReleaseAction) {
		if (await finder.releaseHold(a, reason)) reason = '';
	}
</script>

{#if hold}
	<section class="hold" aria-labelledby="mf-hold-t" data-testid="mf-hold" data-what={hold.what}>
		<h3 id="mf-hold-t"><MimoModelMark mark={hold.what === 'abrupt' || hold.what === 'survey_over_limit' ? 'fail' : 'warn'} word={HOLD_WORDS[hold.what] ?? 'Held'} /></h3>
		<div role="alert">
			<p>{hold.message}</p>
			{#if hold.reasons.length}<ul data-testid="mf-hold-reasons">{#each hold.reasons as r, i (i)}<li>{r}</li>{/each}</ul>{/if}
		</div>
		<p class="aq-small aq-muted">Since {dateWords(hold.since_unix)}. A person releases it. Stop ends the run here.</p>
		<label for="mf-hold-why">Why go on? Kept in the record with your name.</label>
		<div class="row">
			<input id="mf-hold-why" class="field" bind:value={reason} autocomplete="off" disabled={!finder.isController} data-testid="mf-hold-why" />
			{#each hold.actions as a (a)}
				{@const gate = finder.holdAction(a, reason)}
				<button class="btn" class:off={!gate.enabled} aria-disabled={!gate.enabled} title={gate.reason ?? WORDS[a]?.title} onclick={() => void release(a)} data-testid="mf-release-{a}">{WORDS[a]?.label ?? a}</button>
			{/each}
		</div>
		{#if why}<p class="aq-small" data-testid="mf-hold-wait">{why}</p>{/if}
	</section>
{/if}

<style>
	.hold {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-3);
		background: linear-gradient(var(--amber-weak), var(--amber-weak)), var(--bg-1);
		border: 2px solid var(--amber-1);
		border-radius: var(--radius-lg);
	}

	h3 {
		font-size: var(--text-md);
	}

	p,
	ul {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	ul {
		padding-left: var(--sp-4);
	}

	label {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
	}

	.row .field {
		flex: 1;
		min-width: 220px;
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
