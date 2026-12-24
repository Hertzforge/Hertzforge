<script lang="ts">
	/** Beside Start, for a run that identifies by itself or compares: the holds nobody has answered. */
	import ModelHolds from './ModelHolds.svelte';
	import { openHoldsBeside } from './model';
	import type { StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
		testid?: string;
	}
	let { model, testid = 'model-beside-start' }: Props = $props();
	const started = $derived(!['unconfigured', 'configured', 'blocked', 'armed'].includes(model.status?.state ?? 'unconfigured'));
</script>

<ModelHolds holds={model.besideStart} effect={openHoldsBeside(model.besideStart.length, started)} {testid} />
