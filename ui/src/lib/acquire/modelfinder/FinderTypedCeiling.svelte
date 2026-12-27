<script lang="ts">
	/** The ceiling a person types for this article before a station that needs one is armed. The ceiling and the reason start empty in every run, and only a person in control may type them. */
	import { getApp } from '$lib/app/state.svelte';
	import NumberField from '../NumberField.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { CEILING_FIRST } from './finderVerbs';
	import { NOT_CERTIFIED, typedCeilingWords } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();

	const gate = $derived(finder.setting);
	const said = $derived(finder.now ? typedCeilingWords(finder.now.ceiling) : null);
	let percent = $state(NaN);
	/** The person at the station, until another name is typed. */
	let typedName = $state<string | null>(null);
	const name = $derived(typedName ?? getApp().person.name ?? '');
	let reason = $state('');
	const wait = $derived(gate.reason ?? (!(percent > 0 && percent <= 100) ? 'Type the ceiling, above 0 and at most 100%.' : !name.trim() ? 'Give your name.' : !reason.trim() ? 'Say why this ceiling.' : null));
	async function type() {
		if (wait === null && (await finder.setCeiling(percent, reason, name))) [percent, typedName, reason] = [NaN, null, ''];
	}
</script>

<form class="aq-group" onsubmit={(e) => { e.preventDefault(); void type(); }} data-testid="mf-typed-ceiling">
	<h3>Ceiling for This Article</h3>
	<p data-testid="mf-typed-said"><strong>{said ? 'Typed.' : 'Not typed yet.'}</strong> {said ?? CEILING_FIRST}</p>
	<NumberField id="mf-typed" label="The highest level the climb may play, percent of the highest test" unit="%" min={1} max={100} bind:value={percent} disabled={!gate.enabled} testid="mf-typed-percent" />
	<div class="tf"><label for="mf-typed-name">Your name, kept with the run and the model</label><input id="mf-typed-name" class="field" bind:value={() => name, (v) => (typedName = v)} autocomplete="name" maxlength="200" disabled={!gate.enabled} data-testid="mf-typed-name" /></div>
	<div class="tf"><label for="mf-typed-why">Why this ceiling?</label><input id="mf-typed-why" class="field" bind:value={reason} autocomplete="off" disabled={!gate.enabled} data-testid="mf-typed-why" /></div>
	<div class="row"><button class="btn sm" type="submit" disabled={wait !== null} data-testid="mf-typed-confirm">Set the Ceiling</button>{#if wait}<span class="aq-small aq-muted" data-testid="mf-typed-wait">{wait}</span>{/if}</div>
	<p class="aq-small aq-muted">{NOT_CERTIFIED}</p>
</form>

<style>
	.tf {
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
</style>
