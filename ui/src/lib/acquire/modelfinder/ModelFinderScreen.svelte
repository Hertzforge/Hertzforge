<script lang="ts">
	/**
	 * The operator's screen for the Model Finder, on the test screen's frame: Setup in sections with
	 * its summary beside every one (channels, article, tests, levels, records), then the climb with
	 * the shared run bar on top. It runs only on the simulator, which the screen says in the
	 * service's own words when another station is selected.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import PulseScreen from '../pulse/PulseScreen.svelte';
	import RunRecord from '../record/RunRecord.svelte';
	import SetupFileBar from '../setupFiles/SetupFileBar.svelte';
	import type { ScreenState } from '../screen/screen.svelte';
	import FinderArticle from './FinderArticle.svelte';
	import FinderChannels from './FinderChannels.svelte';
	import FinderHere from './FinderHere.svelte';
	import FinderLevels from './FinderLevels.svelte';
	import FinderRun from './FinderRun.svelte';
	import FinderSummary from './FinderSummary.svelte';
	import FinderTests from './FinderTests.svelte';
	import { FINDER_SECTIONS } from './finderSetup';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const finder = $derived(app.modelFinder);
	const tests = $derived(app.tests);
	const now = $derived(finder.now);

	// The run is one fixed layout with its run bar always in view, so the header needs no Stop and Abort of its own.
	const fixed = { cardInView: () => true } as unknown as ScreenState;

	const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
	const abortKeys = isMac ? 'Cmd .' : 'Ctrl .';
</script>

{#snippet nums()}
	{#if now?.run_id}<div><dt>Run</dt><dd class="num" title={now.title}>{now.run_id}</dd></div>{/if}
{/snippet}

{#snippet setup(section: string)}
	{#if section === 'channels'}<FinderChannels {finder} />
	{:else if section === 'article'}<FinderArticle {finder} />
	{:else if section === 'tests'}<FinderTests {finder} />
	{:else if section === 'levels'}<FinderLevels {finder} />
	{:else}<RunRecord host={finder} kept="The setup, the channel table, the log, every burst's results and the model are still kept." />{/if}
{/snippet}

{#snippet files()}
	<!-- above every section, not in the summary: that folds itself in a narrow window, and this must be read -->
	<div class="side">
		<FinderHere {finder} onconfigure={() => tests.toConfigure()} />
		<SetupFileBar {app} module="model_finder" />
	</div>
{/snippet}

{#snippet summary(open: (id: string) => void)}
	<!-- One column beside the section: the frame's grid has a single cell for the summary. -->
	<div class="side">
		<FinderSummary {finder} onopen={open} />
	</div>
{/snippet}

{#snippet run()}
	<FinderRun {finder} {abortKeys} opener={app.modelFinderRunOpen} modelOpener={app.modelFinderModelOpen} deleted={(folder) => app.runFiles.at(folder) === 'done'} />
{/snippet}

<PulseScreen
	host={finder}
	screen={fixed}
	name="Model Finder"
	testid="model-finder-screen"
	ids="model-finder"
	sections={FINDER_SECTIONS}
	{setup}
	{summary}
	{files}
	{run}
	{nums}
	onleave={tests.canLeave ? () => tests.toChooser() : null}
	onconfigure={() => tests.toConfigure()}
	takeFocus={() => app.tests.takeFocus()}
	proceedTitle="Apply the setup, which the control service checks and plans, and show the climb: start from there."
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
