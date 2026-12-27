<script lang="ts">
	/** A hold: what changed, in the service's words, and the words a person may give, which are the ones the service lists. Each needs the person's name and a reason. */
	import { getApp } from '$lib/app/state.svelte';
	import type { FinderReleaseAction } from '$lib/protocol/modelFinder';
	import ModelMark from '../model/ModelMark.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { continueWords, dateWords, END_CLIMB_WORDS, FAULT_HOLDS, GAUGE_FELL_HELP, GAUGE_HOLDS, holdTitle, repeatWords } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();
	const hold = $derived(finder.now?.state === 'held' ? finder.now.hold : null);
	let reason = $state('');
	/** The person at the station, until another name is typed. */
	let typedName = $state<string | null>(null);
	const name = $derived(typedName ?? getApp().person.name ?? '');
	const LABELS: Record<FinderReleaseAction, string> = { continue: 'Continue', end_climb: 'End the Climb' };
	const why = $derived(hold ? (finder.holdAction(hold.actions[0], reason, name).reason ?? null) : null);
	async function release(a: FinderReleaseAction) {
		if (await finder.releaseHold(a, reason, name)) [reason, typedName] = ['', null];
	}
</script>

{#if hold}
	<section class="hold" aria-labelledby="mf-hold-t" data-testid="mf-hold" data-what={hold.what}>
		<h3 id="mf-hold-t"><ModelMark mark={FAULT_HOLDS.includes(hold.what) ? 'fail' : hold.what === 'not_judged' ? 'unknown' : 'warn'} word={holdTitle(hold)} /></h3>
		<div role="alert">
			<p>{hold.message}</p>
			{#if hold.reasons.length}<ul data-testid="mf-hold-reasons">{#each hold.reasons as r, i (i)}<li>{r}</li>{/each}</ul>{/if}
			{#if hold.what === 'not_repeatable' && finder.now?.repeat}<p>{repeatWords(finder.now.repeat, true)}</p>{/if}
			{#if GAUGE_HOLDS.includes(hold.what)}<p data-testid="mf-hold-gauge"><strong>{GAUGE_FELL_HELP}</strong></p>{/if}
		</div>
		<p class="aq-small aq-muted">Since {dateWords(hold.since_unix)}. A person releases it. Stop ends the run here{hold.what === 'earlier_hold' ? ' and leaves that hold open' : ', and the next run on these channels holds until a person acknowledges it'}.</p>
		<ul class="ways">{#each hold.actions as a (a)}<li>{LABELS[a] ?? a}: {a === 'continue' ? continueWords(hold) : END_CLIMB_WORDS}</li>{/each}</ul>
		<label for="mf-hold-name">Your name</label>
		<input id="mf-hold-name" class="field" bind:value={() => name, (v) => (typedName = v)} autocomplete="name" maxlength="200" disabled={!finder.isController} data-testid="mf-hold-name" />
		<label for="mf-hold-why">Why go on? Your name and your reason are kept with the run and in the service's register of holds.</label>
		<div class="row">
			<input id="mf-hold-why" class="field" bind:value={reason} autocomplete="off" disabled={!finder.isController} data-testid="mf-hold-why" />
			{#each hold.actions as a (a)}
				{@const gate = finder.holdAction(a, reason, name)}
				<button class="btn" class:off={!gate.enabled} aria-disabled={!gate.enabled} title={gate.reason ?? (a === 'continue' ? continueWords(hold) : END_CLIMB_WORDS)} onclick={() => void release(a)} data-testid="mf-release-{a}">{LABELS[a] ?? a}</button>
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
