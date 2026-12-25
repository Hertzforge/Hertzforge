<script lang="ts">
	/**
	 * Store this run's identification as a model, for a later test of the same article: a new
	 * folder, and what the article is and how it is mounted. The service writes the rest, and
	 * answers with the content hash a later load names the model by.
	 */
	import { formatNumber } from '$lib/viz/format';
	import ModelIdentity from './ModelIdentity.svelte';
	import { alreadyStoredWords, modelName, plainWords, signed } from './model';
	import { MODEL_VERBS, type StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
	}
	let { model }: Props = $props();

	const why = $derived(model.storeWhy);
	const storing = $derived(model.host.busy === MODEL_VERBS.store);
	const refusal = $derived(model.host.refusal?.verb === MODEL_VERBS.store ? model.host.refusal : null);
	const stored = $derived(model.storedHere);
	const none = $derived(model.nothingToStore !== null);
</script>

<section class="aq-panel store" aria-labelledby="mo-title" data-testid="model-store">
	<div class="aq-head"><h2 id="mo-title">Store as a Model</h2></div>
	{#if none}
		<p class="aq-small" data-testid="model-store-why">{why}</p>
	{:else}
		<p class="aq-small">Keeps this run's identification with the article it was measured on, so a later test of the same article can start from it.</p>
		<div class="tf">
			<label class="lbl" for="mo-path">New folder</label>
			<input id="mo-path" class="field mono" bind:value={model.draft.store_path} disabled={stored !== null} placeholder="Full path on the computer that runs the test" autocomplete="off" spellcheck="false" data-testid="model-store-path" />
			<p class="help">The folder must be new or empty: a stored model is never changed. Each gauge needs its node, direction and channel type in the channel table, and {model.host.drives.length === 1 ? 'the' : 'each'} drive its node and direction.</p>
		</div>
		<ModelIdentity {model} disabled={!model.host.isController || stored !== null} idPrefix="store" />
		{#if !stored}
		<div class="aq-actions">
			<button class="btn" disabled={why !== null || storing} title={why ?? undefined} onclick={() => model.store()} data-testid="model-store-go">{storing ? 'Storing' : 'Store as a Model'}</button>
			{#if why}<span class="aq-small" data-testid="model-store-why">{why}</span>{/if}
		</div>
		{/if}
		{#if refusal}
			<p class="aq-notice warn aq-small" role="alert" data-testid="model-store-refusal"><span><strong>{refusal.title}.</strong> {[plainWords(refusal.message), ...refusal.facts].join(' ')}</span></p>
		{/if}
	{/if}
	{#if stored}
		<div class="aq-notice pass aq-small" role="status" data-testid="model-stored">
			<div>
				<p>Stored {modelName(stored)}: {formatNumber(stored.band_hz[0])} to {formatNumber(stored.band_hz[1])} Hz, {signed(stored.overall_db, 1)} dB from the reference.</p>
				<p class="mono">{stored.path}</p>
				<p class="mono" data-testid="model-stored-hash">{stored.content_hash}</p>
				{#if stored.already_stored_at.length}<p data-testid="model-stored-already">{alreadyStoredWords(stored.already_stored_at)}</p>{/if}
			</div>
		</div>
	{/if}
</section>

<style>
	.store {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	.store p {
		margin: 0;
		overflow-wrap: anywhere;
	}

	.tf {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.help {
		font-size: var(--text-xs);
		color: var(--text-3);
	}
</style>
