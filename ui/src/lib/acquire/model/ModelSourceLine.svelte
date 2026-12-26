<script lang="ts">
	/** Where this test's identification comes from, in a line at the top of the tab that sets it. */
	import { MODE_WORDS, modelName } from './model';
	import type { StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
	}
	let { model }: Props = $props();

	const words = $derived.by(() => {
		if (model.draft.source !== 'model') return 'Measured in this run, with the settings below.';
		const m = model.current;
		if (!m) return 'From a stored model, which is not loaded yet.';
		const own = m.mode === 'compare' ? 'measured in this run, then compared with' : 'taken from';
		return `${own.replace(/^./, (c) => c.toUpperCase())} the stored model ${modelName(m)} (${MODE_WORDS[m.mode].label}).`;
	});
	function show() {
		const card = document.querySelector<HTMLElement>('[data-testid="model-card"]');
		card?.scrollIntoView({ block: 'start' });
		card?.querySelector<HTMLElement>('[role="radio"][aria-checked="true"]')?.focus({ preventScroll: true });
	}
</script>

<p class="line aq-small" data-testid="model-source-line"><span><strong>Identification source:</strong> {words}</span> <button class="btn ghost sm" onclick={show} data-testid="model-source-show">Choose the Source</button></p>

<style>
	.line {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
		margin: 0;
	}
</style>
