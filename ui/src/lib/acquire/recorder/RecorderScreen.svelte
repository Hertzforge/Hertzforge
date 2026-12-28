<script lang="ts">
	/**
	 * The operator's screen for the Recorder, on the test screen's frame: Setup in sections with its
	 * summary beside every one, then Run with its pages of plots and the control dock. The header
	 * carries the station's rate, the recording being written and the recordings saved beside the
	 * run's state.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import ChannelTable from '../ChannelTable.svelte';
	import PulseScreen from '../pulse/PulseScreen.svelte';
	import RunRecord from '../record/RunRecord.svelte';
	import NumberField from '../NumberField.svelte';
	import RecorderRunView from './RecorderRunView.svelte';
	import RecorderSetup from './RecorderSetup.svelte';
	import RecorderSummary from './RecorderSummary.svelte';
	import { RECORDER_SECTIONS, recorderRows, type RecorderSection } from './recorderSetup';
	import { rateWords } from './recorderWords';
	import SetupFileBar from '../setupFiles/SetupFileBar.svelte';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const recorder = $derived(app.recorder);
	const views = $derived(app.recorderViews);
	const tests = $derived(app.tests);

	const now = $derived(recorder.now);
	const rows = $derived(recorderRows(recorder.rows));

	const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
	const abortKeys = isMac ? 'Cmd .' : 'Ctrl .';
</script>

{#snippet nums()}
	<div>
		<dt>Rate</dt>
		<dd class="num" data-testid="run-rate">{rateWords(now?.grid?.fs_hz)}</dd>
	</div>
	<div>
		<dt>Recording</dt>
		<dd class="num" data-testid="run-recording">{now?.recording?.name ?? 'None'}</dd>
	</div>
	<div>
		<dt>Saved</dt>
		<dd class="num" data-testid="run-saved">{now?.recordings ?? 0}</dd>
	</div>
{/snippet}

{#snippet setup(section: string)}
	{#if section === 'station'}
		<div class="stack">
			<p class="aq-small aq-muted" data-testid="recorder-run-channels">The run records every enabled input row of the table, in table order: {rows.recorded.length ? `channel${rows.recorded.length === 1 ? '' : 's'} ${rows.recorded.map((r) => r.index).join(', ')}` : 'none yet'}. Each recording holds one column per row. {rows.drives.length ? `Drive row${rows.drives.length === 1 ? '' : 's'} ${rows.drives.map((r) => r.index).join(', ')} ${rows.drives.length === 1 ? 'is' : 'are'} not opened and not recorded: the run opens no output.` : 'The run opens no output.'} A row's abort limits mark the recording and never stop it.</p>
			<ChannelTable acq={recorder.acq} />
		</div>
	{:else if section === 'trigger'}
		<RecorderSetup {recorder} part="trigger" />
	{:else if section === 'analysis'}
		<RecorderSetup {recorder} part="analysis" />
	{:else}
		<RunRecord host={recorder} streams={false} holds="Each recording is a folder of its own in the run folder: its samples (every recorded row, at the rate the station ran at) and its facts. Beside them the run keeps its configuration, its log, its marks and how it ended. Monitoring saves nothing.">
			{#snippet more()}
				<NumberField id="rc-floor" label="Keep free on the data volume" unit="GiB" step={1} min={1} bind:value={recorder.setup.capture.keep_free_gb} errors={recorder.fieldErrors['capture.keep_free_gb'] ?? []} disabled={recorder.locked} testid="recorder-keep-free" help="At least 1. With a timed length, the floor is also at least twice one recording. A run that would cross it is ended and says so." />
			{/snippet}
		</RunRecord>
	{/if}
{/snippet}

{#snippet files()}
	<SetupFileBar {app} module="recorder" />
{/snippet}

{#snippet summary(open: (id: string) => void)}
	<RecorderSummary {recorder} onopen={(s: RecorderSection) => open(s)} />
{/snippet}

{#snippet run()}
	<RecorderRunView {recorder} {views} {abortKeys} onpopout={(id) => app.openDisplayWindow(id, 'recorder')} opener={app.recorderRunOpen} />
{/snippet}

<PulseScreen
	host={recorder}
	screen={views}
	name="Recorder"
	testid="recorder-screen"
	ids="recorder"
	sections={RECORDER_SECTIONS}
	{setup}
	{summary}
	{files}
	{run}
	{nums}
	onleave={tests.canLeave ? () => tests.toChooser() : null}
	onconfigure={() => tests.toConfigure()}
	takeFocus={() => app.tests.takeFocus()}
	proceedTitle="Apply the setup and show the run: start acquisition from there."
	{abortKeys}
/>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.stack p {
		margin: 0;
	}
</style>
