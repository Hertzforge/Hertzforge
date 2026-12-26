<script lang="ts">
	/** What is on the table: the run's title, and the design, unit and setup the model will say it is of. */
	import Findings from '../Findings.svelte';
	import ModelIdentity from '../model/ModelIdentity.svelte';
	import type { StoredModel } from '../model/storedModel.svelte';
	import { under } from '../setup';
	import type { ModelFinderStore } from './finderStore.svelte';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();

	const d = $derived(finder.setup);
	// The identity form is the stored-model card's, which reads its model for these alone.
	const model = $derived({ draft: { identity: d.identity }, host: { drives: finder.channels.drives, article: d.record.article, places: { article: 'on the Run Record tab' } } } as unknown as StoredModel);
	const items = $derived([...under(finder.fieldErrors, 'identity').map((message) => ({ level: 'error' as const, message })), ...under(finder.fieldWarnings, 'identity').map((message) => ({ level: 'warning' as const, message }))]);
</script>

<section class="aq-panel" aria-labelledby="mf-article-t" data-testid="mf-article">
	<div class="aq-head"><h2 id="mf-article-t">Article and Setup</h2><span class="aq-sub">Stored with the model, and compared when a test starts from it.</span></div>
	<div class="title">
		<label for="mf-title">Title</label>
		<input id="mf-title" class="field" bind:value={d.title} disabled={finder.locked} autocomplete="off" data-testid="mf-title" />
		<Findings items={(finder.fieldErrors.title ?? []).map((message) => ({ level: 'error' as const, message }))} />
	</div>
	<p class="aq-small aq-muted" data-testid="mf-design-why">The design is needed: it names the model, and a test that starts from the model compares it with the article on the station.</p>
	<ModelIdentity {model} disabled={finder.locked} idPrefix="mf-id" />
	<Findings {items} testid="mf-identity-said" />
</section>

<style>
	.title {
		display: flex;
		flex-direction: column;
		gap: 4px;
		max-width: 420px;
		margin-bottom: var(--sp-3);
	}

	label {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}
</style>
