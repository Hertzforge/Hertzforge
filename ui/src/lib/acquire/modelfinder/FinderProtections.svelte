<script lang="ts">
	/**
	 * The three protections, each On or Off in words and by shape, with who changed it and why.
	 * Turning one off is a person's act with a reason, on the applied setup before it is armed. On
	 * the run screen they are only shown.
	 */
	import { FINDER_PROTECTIONS, type FinderProtectionId } from '$lib/protocol/modelFinder';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { dateWords, PROTECTION_HELP, protectionSettings } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
		/** Offer the changes; off on the run screen. */
		edit?: boolean;
	}
	let { finder, edit = false }: Props = $props();

	const LABELS: Record<FinderProtectionId, string> = { measured_limit: 'Limit on the Measured Response', widened_dips: 'Widened Dips', neighbor_bound: 'Bound Against Neighboring Lines' };
	/** The applied run's protections; before one is applied, or once the draft has moved on, every one is on, as a new setup starts. */
	const held = $derived(finder.setupStatus === 'applied' || !edit ? (finder.now?.protections ?? null) : null);
	const gate = $derived(finder.setting);
	let asking = $state<FinderProtectionId | null>(null);
	let reason = $state('');

	async function change(id: FinderProtectionId, on: boolean) {
		if (await finder.setProtection(id, on, reason)) {
			asking = null;
			reason = '';
		}
	}
</script>

<ul class:edit data-testid="mf-protections">
	{#each FINDER_PROTECTIONS as id (id)}
		{@const p = held?.[id]}
		{@const on = p?.on ?? true}
		<li data-testid="mf-protection-{id}" data-on={on}>
			<div class="top">
				<MimoModelMark mark={on ? 'pass' : 'fail'} word={on ? 'On' : 'Off'} />
				<span class="name">{p?.label ?? LABELS[id]}</span>
				{#if edit && asking !== id}
					<button class="btn sm ghost" class:off={!gate.enabled} aria-disabled={!gate.enabled} title={gate.reason ?? (on ? 'Turn this protection off for this run. It asks why.' : 'Turn this protection on again. It asks why.')} onclick={() => { if (gate.enabled) { asking = id; reason = ''; } }} data-testid="mf-turn-{id}">{on ? 'Turn Off' : 'Turn On'}</button>
				{/if}
			</div>
			{#if edit}<p>{PROTECTION_HELP[id]}{#if p}{' '}{protectionSettings(id, p.settings)}{/if}</p>{/if}
			{#if p?.changed}<p class="who">Turned {on ? 'on' : 'off'} by {p.changed.by}, {dateWords(p.changed.at_unix)}: {p.changed.reason}</p>{/if}
			{#if edit && asking === id}
				<form class="ask" onsubmit={(e) => { e.preventDefault(); void change(id, !on); }}>
					<label for="mf-why-{id}">Why turn it {on ? 'off' : 'on'}? Kept in the record, with the name of this seat. Give your own name here if others use it.</label>
					<div class="row">
						<!-- svelte-ignore a11y_autofocus -->
						<input id="mf-why-{id}" class="field" bind:value={reason} autocomplete="off" autofocus data-testid="mf-why-{id}" />
						<button class="btn sm" type="submit" disabled={!reason.trim() || !gate.enabled} data-testid="mf-confirm-{id}">{on ? 'Turn Off' : 'Turn On'}</button>
						<button class="btn sm ghost" type="button" onclick={() => (asking = null)}>Leave It {on ? 'On' : 'Off'}</button>
					</div>
				</form>
			{/if}
		</li>
	{/each}
</ul>
{#if edit && !gate.enabled}<p class="aq-small aq-muted" data-testid="mf-setting-why">{gate.reason}</p>{/if}

<style>
	ul {
		display: flex;
		flex-direction: column;
		gap: var(--sp-1);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.edit li + li {
		padding-top: var(--sp-2);
		border-top: 1px solid var(--line-1);
	}

	.top,
	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
		font-size: var(--text-sm);
	}

	.top .btn {
		margin-left: auto;
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.name {
		color: var(--text-1);
	}

	p {
		margin: 4px 0 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.who {
		color: var(--text-1);
	}

	.ask {
		margin-top: var(--sp-2);
	}

	.ask label {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.ask .field {
		flex: 1;
		min-width: 180px;
	}
</style>
