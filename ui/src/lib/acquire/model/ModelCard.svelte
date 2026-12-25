<script lang="ts">
	/** The Identification card of a test's setup: where the identification comes from. */
	import ModelSource from './ModelSource.svelte';
	import type { StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
	}
	let { model }: Props = $props();
</script>

<section class="aq-panel" aria-labelledby="mc-title" data-testid="model-card">
	<div class="aq-head"><h2 id="mc-title">Identification Source</h2><span class="aq-sub">Measured in this run, or kept from an earlier test of the same article.</span></div>
	<ModelSource {model} />
</section>
