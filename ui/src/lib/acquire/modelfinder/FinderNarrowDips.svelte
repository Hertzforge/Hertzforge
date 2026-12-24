<script lang="ts">
	/**
	 * The last burst with narrow dips: a person's switch, off for every new setup, with what it costs
	 * beside it. Switching it asks why, on the applied setup before it is armed.
	 */
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { dateWords } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();

	const held = $derived(finder.setupStatus === 'applied' ? (finder.now?.narrow_dips ?? null) : null);
	const on = $derived(held?.on ?? false);
	const gate = $derived(finder.narrowDips(!on));
	const rise = $derived(held?.settings.growth_cap_db ?? 12);
	let asking = $state(false);
	let reason = $state('');

	async function change() {
		if (await finder.setNarrowDips(!on, reason)) {
			asking = false;
			reason = '';
		}
	}
</script>

<div data-testid="mf-narrow-dips" data-on={on}>
	<div class="row">
		<MimoModelMark mark={on ? 'warn' : 'unknown'} word={on ? 'On' : 'Off'} />
		<span class="name">{held?.label ?? 'Last Burst with Narrow Dips'}</span>
		{#if !asking}<button class="btn sm ghost" class:off={!gate.enabled} aria-disabled={!gate.enabled} title={gate.reason ?? 'It asks why.'} onclick={() => { if (gate.enabled) { asking = true; reason = ''; } }} data-testid="mf-turn-narrow">{on ? 'Turn Off' : 'Turn On'}</button>{/if}
	</div>
	<p>Plays the top level once more, with narrower dips in the drive at the resonances, so each is measured nearer the amplitude the test asks of it.</p>
	<p data-testid="mf-narrow-cost"><strong>What it costs.</strong> One more burst at the ceiling, counted in the exposure. The drive may rise by {rise} dB on a line over the burst before. It is played only after a climb with no abrupt or unjudged step and no cut, and needs all three protections on. It has not been proven: in development it did not do what it is for.</p>
	{#if held?.changed}<p class="who">Turned {on ? 'on' : 'off'} by {held.changed.by}, {dateWords(held.changed.at_unix)}: {held.changed.reason}</p>{/if}
	{#if asking}
		<form onsubmit={(e) => { e.preventDefault(); void change(); }}>
			<label for="mf-why-narrow">Why turn it {on ? 'off' : 'on'}? Kept in the record with your name.</label>
			<div class="row">
				<!-- svelte-ignore a11y_autofocus -->
				<input id="mf-why-narrow" class="field" bind:value={reason} autocomplete="off" autofocus data-testid="mf-why-narrow" />
				<button class="btn sm" type="submit" disabled={!reason.trim() || !gate.enabled} data-testid="mf-confirm-narrow">{on ? 'Turn Off' : 'Turn On'}</button>
				<button class="btn sm ghost" type="button" onclick={() => (asking = false)}>Leave It {on ? 'On' : 'Off'}</button>
			</div>
		</form>
	{:else if !gate.enabled}<p data-testid="mf-narrow-why">{gate.reason}</p>{/if}
</div>

<style>
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
		font-size: var(--text-sm);
	}

	.row > .btn.ghost {
		margin-left: auto;
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.name,
	.who {
		color: var(--text-1);
	}

	p {
		margin: 4px 0 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	form {
		margin-top: var(--sp-2);
	}

	label {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.field {
		flex: 1;
		min-width: 180px;
	}
</style>
