<script lang="ts">
	/** Lower the ceiling a person typed for the article, while the run is live. It is never raised in a run. */
	import { getApp } from '$lib/app/state.svelte';
	import NumberField from '../NumberField.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { NAME_FIRST } from './finderVerbs';
	import { ceilingInForce } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();

	const gate = $derived(finder.lowering);
	const now = $derived(finder.now ? ceilingInForce(finder.now.ceiling) : 0);
	/** The last time it was lowered in this run. */
	const lowered = $derived(finder.now?.ceiling.typed?.given.slice(1).at(-1) ?? null);
	let asking = $state(false);
	let percent = $state(NaN);
	/** The person at the station, until another name is typed. */
	let typedName = $state<string | null>(null);
	const name = $derived(typedName ?? getApp().person.name ?? '');
	let reason = $state('');
	const wait = $derived(gate.reason ?? (!(percent > 0 && percent < now) ? `Type a ceiling above 0% and under ${now}%.` : !name.trim() ? NAME_FIRST : !reason.trim() ? 'Say why it is lowered.' : null));
	function ask(on: boolean) {
		[asking, percent, typedName, reason] = [on, NaN, null, ''];
	}
	async function lower() {
		if (wait === null && (await finder.lowerCeiling(percent, reason, name))) ask(false);
	}
</script>

{#if lowered}<p data-testid="mf-lowered"><strong>Lowered to {lowered.percent}%</strong> by {lowered.by}: {lowered.reason}</p>{/if}
{#if gate.visible}
	{#if !asking}
		<div class="row"><button class="btn sm" class:off={!gate.enabled} aria-disabled={!gate.enabled} title={gate.reason ?? 'Lower the ceiling for the rest of this run. It asks why.'} onclick={() => { if (gate.enabled) ask(true); }} data-testid="mf-lower">Lower the Ceiling</button>{#if gate.reason}<span class="aq-small aq-muted">{gate.reason}</span>{/if}</div>
	{:else}
		<form class="ask" onsubmit={(e) => { e.preventDefault(); void lower(); }} data-testid="mf-lower-form">
			<p>It stays lowered for the rest of the run. A burst over the new ceiling comes down at the next frame, and no later one passes it. Under the level of the surveys, the run stops.</p>
			<NumberField id="mf-lower-to" label="New ceiling, percent of the highest test" unit="%" min={1} max={now} bind:value={percent} disabled={!gate.enabled} testid="mf-lower-percent" />
			<label for="mf-lower-name">Your name, kept with the run and the model</label>
			<input id="mf-lower-name" class="field" bind:value={() => name, (v) => (typedName = v)} autocomplete="name" maxlength="200" disabled={!gate.enabled} data-testid="mf-lower-name" />
			<label for="mf-lower-why">Why lower it?</label>
			<input id="mf-lower-why" class="field" bind:value={reason} autocomplete="off" disabled={!gate.enabled} data-testid="mf-lower-why" />
			<div class="row"><button class="btn sm" type="submit" disabled={wait !== null} data-testid="mf-lower-confirm">Lower the Ceiling</button><button class="btn sm ghost" type="button" onclick={() => ask(false)}>Leave It at {now}%</button>{#if wait}<span class="aq-small aq-muted" data-testid="mf-lower-wait">{wait}</span>{/if}</div>
		</form>
	{/if}
{/if}

<style>
	.ask {
		display: flex;
		flex-direction: column;
		gap: var(--sp-1);
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
	}

	p {
		margin: 0;
		font-size: var(--text-sm);
	}

	label {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
