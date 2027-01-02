<script lang="ts">
	/**
	 * The operator's screen for MIMO Random, on the test screen's frame: Setup in sections with its
	 * summary beside every one, Predict, then Run with its views and the control dock. After
	 * identification the service holds for the prediction, which comes forward by itself; engaging
	 * brings the run forward.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import ChannelTable from '../ChannelTable.svelte';
	import PulseScreen from '../pulse/PulseScreen.svelte';
	import RunRecord from '../record/RunRecord.svelte';
	import ScheduleEditor from '../ScheduleEditor.svelte';
	import SetupFileBar from '../setupFiles/SetupFileBar.svelte';
	import SetupOriginNote from '../setupFiles/SetupOriginNote.svelte';
	import MimoChannels from './MimoChannels.svelte';
	import MimoControl from './MimoControl.svelte';
	import MimoFeasibility from './MimoFeasibility.svelte';
	import MimoIdentification from './MimoIdentification.svelte';
	import MimoLimits from './MimoLimits.svelte';
	import MimoPredict from './MimoPredict.svelte';
	import MimoReference from './MimoReference.svelte';
	import MimoSpace from './MimoSpace.svelte';
	import MimoSummary from './MimoSummary.svelte';
	import { sectionsOf } from './sections';
	import { missingList } from './summary';
	import { MIMO_SECTIONS } from './mimoSetup';
	import MimoRunView from './views/MimoRunView.svelte';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const mimo = $derived(app.mimo);
	const views = $derived(app.mimoViews);
	const tests = $derived(app.tests);

	const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
	const abortKeys = isMac ? 'Cmd .' : 'Ctrl .';
</script>

{#snippet setup(section: string)}
	{#if section === 'channels'}
		<div class="stack">
			<MimoChannels {mimo} />
			<MimoSpace {mimo} />
			<ChannelTable acq={mimo.acq} />
			<MimoFeasibility {mimo} />
		</div>
	{:else if section === 'reference'}
		<MimoReference {mimo} onanalyze={() => app.go('signals')} />
	{:else if section === 'identification'}
		<MimoIdentification {mimo} />
	{:else if section === 'schedule'}
		<div class="narrow"><ScheduleEditor acq={mimo} /></div>
	{:else if section === 'control'}
		<MimoControl {mimo} />
	{:else if section === 'limits'}
		<MimoLimits {mimo} />
	{:else}
		<RunRecord host={mimo} kept="The setup, the channel table, the log, the reference, the identification, every loop's spectra and the law's calls are still kept." />
	{/if}
{/snippet}

{#snippet files()}
	<SetupFileBar {app} module="mimo_random" />
{/snippet}

{#snippet summary(open: (id: string) => void)}
	<MimoSummary {mimo} onopen={open} />
{/snippet}

{#snippet predict()}
	<SetupOriginNote host={mimo} />
	<MimoPredict {mimo} />
{/snippet}

{#snippet run()}
	<MimoRunView {mimo} {views} {abortKeys} onpopout={(id) => app.openDisplayWindow(id, 'mimo_random')} opener={app.mimoRunOpen} />
{/snippet}

<PulseScreen
	host={mimo}
	screen={views}
	name="MIMO Random"
	testid="mimo-screen"
	ids="mm"
	sections={MIMO_SECTIONS}
	{setup}
	{summary}
	{files}
	{predict}
	{run}
	onleave={tests.canLeave ? () => tests.toChooser() : null}
	onconfigure={() => tests.toConfigure()}
	takeFocus={() => app.tests.takeFocus()}
	missing={mimo.model.missing}
	stand={missingList(sectionsOf(mimo)).length}
	proceedTitle="Apply the setup and show the run: start identification from there."
	{abortKeys}
/>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.narrow {
		max-width: 720px;
	}
</style>
