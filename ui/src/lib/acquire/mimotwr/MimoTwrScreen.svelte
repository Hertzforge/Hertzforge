<script lang="ts">
	/**
	 * The operator's screen for MIMO TWR, on the test screen's frame: Setup in sections with its
	 * summary beside every one, then Run with its pages of plots and the control dock. The header
	 * carries the rung and the plays. A prediction hold, and the review after the prediction, bring
	 * the identification page (with the prediction) forward, once per run.
	 */
	import { untrack } from 'svelte';
	import type { AppState } from '$lib/app/state.svelte';
	import RunRecord from '../record/RunRecord.svelte';
	import PulseScreen from '../pulse/PulseScreen.svelte';
	import SetupFileBar from '../setupFiles/SetupFileBar.svelte';
	import MtwrChannels from './MtwrChannels.svelte';
	import MtwrIdentification from './MtwrIdentification.svelte';
	import MtwrLadder from './MtwrLadder.svelte';
	import MtwrLaw from './MtwrLaw.svelte';
	import MtwrPrediction from './MtwrPrediction.svelte';
	import MtwrReference from './MtwrReference.svelte';
	import MtwrRunView from './MtwrRunView.svelte';
	import MtwrSummary from './MtwrSummary.svelte';
	import MtwrTolerances from './MtwrTolerances.svelte';
	import { MTWR_SECTIONS, type MtwrSection } from './mtwrSetup';
	import { repeatWords, rungWords } from './mtwrWords';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const mt = $derived(app.mimoTwr);
	const views = $derived(app.mimoTwrViews);
	const tests = $derived(app.tests);
	const now = $derived(mt.now);

	let reviewed: string | null = null;
	$effect(() => {
		const s = mt.status;
		if ((s?.state !== 'review' && s?.state !== 'held') || !s.run_id || reviewed === s.run_id || s.plays.done > 0) return;
		reviewed = s.run_id;
		untrack(() => {
			mt.step = 'run';
			views.bringForward('prediction');
		});
	});

	const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
	const abortKeys = isMac ? 'Cmd .' : 'Ctrl .';
</script>

{#snippet nums()}
	<div>
		<dt>Step</dt>
		<dd class="num" data-testid="run-rung">{rungWords(now)}</dd>
	</div>
	<div>
		<dt>Plays</dt>
		<dd class="num" data-testid="run-plays">{now ? now.end?.outcome === 'completed' && now.plays.repeats === 0 ? `${now.plays.done}` : `${now.plays.done}, ${repeatWords(now)} ${now.plays.repeats === 1 ? 'repeat' : 'repeats'}` : '-'}</dd>
	</div>
{/snippet}

{#snippet setup(section: string)}
	{#if section === 'channels'}
		<MtwrChannels {mt} />
	{:else if section === 'reference'}
		<MtwrReference {mt} />
	{:else if section === 'identification'}
		<MtwrIdentification {mt} />
	{:else if section === 'prediction'}
		<MtwrPrediction {mt} />
	{:else if section === 'tolerances'}
		<MtwrTolerances {mt} />
	{:else if section === 'ladder'}
		<MtwrLadder {mt} />
	{:else if section === 'law'}
		<MtwrLaw {mt} />
	{:else}
		<RunRecord host={mt} kept="The setup, the channel table, the log, the reference set's digest, the identification, the prediction, every play's results and the law's calls are still kept." />
	{/if}
{/snippet}

{#snippet files()}
	<SetupFileBar {app} module="mimo_twr" />
{/snippet}

{#snippet summary(open: (id: string) => void)}
	<!-- One element: the frame lays the summary beside the section as its second column. -->
	<div class="side">
		<MtwrSummary {mt} onopen={(s: MtwrSection) => open(s)} />
	</div>
{/snippet}

{#snippet run()}
	<MtwrRunView {mt} {views} {abortKeys} onpopout={(id) => app.openDisplayWindow(id, 'mimo_twr')} opener={app.mimoTwrRunOpen} />
{/snippet}

<PulseScreen
	host={mt}
	screen={views}
	name="MIMO TWR"
	testid="mimo-twr-screen"
	ids="mtwr"
	sections={MTWR_SECTIONS}
	{setup}
	{summary}
	{files}
	{run}
	{nums}
	onleave={tests.canLeave ? () => tests.toChooser() : null}
	onconfigure={() => tests.toConfigure()}
	takeFocus={() => app.tests.takeFocus()}
	proceedTitle="Apply the setup and show the run: start identification from there."
	{abortKeys}
/>

<style>
	.side {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}
</style>
