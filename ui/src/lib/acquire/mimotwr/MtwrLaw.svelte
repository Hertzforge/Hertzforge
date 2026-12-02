<script lang="ts">
	/**
	 * How the run corrects the drives between plays: the control law, chosen from the catalog's MIMO
	 * TWR laws that accept the setup's shape, with the parameters its manifest declares and its
	 * stated limit; then the laws the setup does not admit, each with why. Nothing here names a law:
	 * the panel lists what the control service lists.
	 */
	import type { LawEntry } from '$lib/protocol/mimo';
	import type { MimoTwrLawEntry } from '$lib/protocol/mimoTwr';
	import LawPanel from '../law/LawPanel.svelte';
	import { shapeOf, SHAPE_WORDS } from './mtwrSetup';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
	}
	let { mt }: Props = $props();

	const d = $derived(mt.setup);
	const locked = $derived(mt.locked);
	const E = $derived(mt.fieldErrors);
	const shape = $derived(d.controls.length && d.drives.length ? SHAPE_WORDS[shapeOf(d.controls.length, d.drives.length)] : null);
	const tw = (e: LawEntry) => e as unknown as MimoTwrLawEntry;
	const dry = $derived(mt.check && mt.checkedKey === mt.key ? mt.check.derived : null);
</script>

<div class="stack">
	<LawPanel
		laws={mt.offeredLaws}
		law={mt.law}
		chosenId={d.law.id}
		values={d.law.params}
		subtitle={shape ? `Fixed for the run. Listed: the laws that accept ${shape}.` : 'Fixed for the run.'}
		{locked}
		connected={mt.connected}
		busy={mt.busy}
		problems={mt.lawProblems}
		errors={E}
		channelLabels={d.controls.map((x) => `Control ${x.channel}`)}
		onchoose={(id) => mt.chooseLaw(id)}
		onimport={(path) => mt.importLaw(path)}
	>
		{#snippet facts(entry)}
			{@const e = tw(entry)}
			<div><dt>Shapes</dt><dd data-testid="mtwr-law-shapes">{e.shapes.map((s) => SHAPE_WORDS[s]).join('; ')}</dd></div>
			{#if e.changes_model !== undefined}<div><dt>Its model</dt><dd data-testid="mtwr-law-model">{e.changes_model ? 'Updated by the law from each play' : 'The identification, fixed for the run'}</dd></div>{/if}
			{#if e.max_record_len}<div><dt>Records</dt><dd>Up to {e.max_record_len} frames{entry.builtin ? ', whole' : e.segmented === false ? ', in one call only' : e.segmented ? ', in segments when one call cannot take the record' : ''}</dd></div>{/if}
			{#if e.limits}<div><dt>Stated limit</dt><dd class="limit" data-testid="mtwr-law-limit">{e.limits}</dd></div>{/if}
		{/snippet}
		{#snippet notice(entry)}
			{#if !entry.builtin && dry?.segmenting}
				<p class="aq-small" data-testid="mtwr-law-segmented">This record is passed to the law in {dry.segmenting.count} segments of {dry.segmenting.segment_len} frames.</p>
			{/if}
		{/snippet}
	</LawPanel>

	{#if mt.refusedLaws.length}
		<section class="aq-panel" aria-labelledby="mtwr-refused-title" data-testid="mtwr-refused-laws">
			<div class="aq-head"><h2 id="mtwr-refused-title">Not Offered for This Setup</h2></div>
			<ul class="refused">
				{#each mt.refusedLaws as r (r.law.id)}
					<li data-testid="mtwr-refused-{r.law.id}"><span class="name">{r.law.name}</span> <span class="aq-small">{r.why}</span></li>
				{/each}
			</ul>
		</section>
	{/if}
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.refused {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.refused .name {
		font-weight: var(--weight-strong);
	}

	.limit {
		max-width: 48rem;
	}

	p {
		margin: var(--sp-1) 0 0;
	}
</style>
