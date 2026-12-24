<script lang="ts">
	/**
	 * The operator's screen for the Model Finder, on the test screen's frame: Setup in sections with
	 * its summary beside every one (channels, article, tests, levels, records), then the climb with
	 * the shared run bar on top. It runs only on the simulator, which the screen says in the
	 * service's own words when another station is selected.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import { timeWords } from '$lib/model/modelWords';
	import PulseScreen from '../pulse/PulseScreen.svelte';
	import RunRecordEditor from '../RunRecordEditor.svelte';
	import SetupFileBar from '../setupFiles/SetupFileBar.svelte';
	import type { ScreenState } from '../screen/screen.svelte';
	import FinderArticle from './FinderArticle.svelte';
	import FinderChannels from './FinderChannels.svelte';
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
	<div><dt>Levels</dt><dd class="num">{now ? `${now.progress.levels_done} of ${now.progress.levels_planned}` : '-'}</dd></div>
	<div><dt>Still to Drive</dt><dd class="num">{now ? timeWords(now.clock.left_s) : '-'}</dd></div>
{/snippet}

{#snippet setup(section: string)}
	{#if section === 'channels'}<FinderChannels {finder} />
	{:else if section === 'article'}<FinderArticle {finder} />
	{:else if section === 'tests'}<FinderTests {finder} />
	{:else if section === 'levels'}<FinderLevels {finder} />
	{:else}<RunRecordEditor acq={finder} kept="The setup, the channel table, the log, every burst's results and the model are still kept." />{/if}
{/snippet}

{#snippet summary(open: (id: string) => void)}
	<!-- One column beside the section: the frame's grid has a single cell for the summary. -->
	<div class="side">
		<SetupFileBar {app} module="model_finder" />
		<FinderSummary {finder} onopen={open} onconfigure={() => tests.toConfigure()} />
	</div>
{/snippet}

{#snippet run()}
	<FinderRun {finder} {abortKeys} opener={app.modelFinderRunOpen} modelOpener={app.modelFinderModelOpen} />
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
