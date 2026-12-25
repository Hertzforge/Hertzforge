<script lang="ts">
	import { untrack } from 'svelte';
	/**
	 * Acquire & Control: the test-type chooser, the chosen test type's own screen, or Configure (the
	 * station every test type runs on, opened from the upper right of each). Which one is
	 * on show is kept in the shell state, so it survives moving between workspaces. Until the
	 * control service has said whether a run is live, neither is shown, so a screen opened during
	 * a live run goes straight to it.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import RandomScreen from '$lib/acquire/RandomScreen.svelte';
	import MimoRandomScreen from '$lib/acquire/mimo/MimoRandomScreen.svelte';
	import ShockScreen from '$lib/acquire/shock/ShockScreen.svelte';
	import SrsScreen from '$lib/acquire/srs/SrsScreen.svelte';
	import MimoShockScreen from '$lib/acquire/mimoshock/MimoShockScreen.svelte';
	import MimoSineScreen from '$lib/acquire/mimosine/MimoSineScreen.svelte';
	import MimoTwrScreen from '$lib/acquire/mimotwr/MimoTwrScreen.svelte';
	import SeriesRunNote from '$lib/acquire/series/SeriesRunNote.svelte';
	import SeriesScreen from '$lib/acquire/series/SeriesScreen.svelte';
	import { STATE_WORDS as SERIES_STATE_WORDS } from '$lib/acquire/series/seriesWords';
	import { MTWR_STATE_WORDS } from '$lib/acquire/mimotwr/mtwrWords';
	import { MSINE_STATE_WORDS } from '$lib/acquire/mimosine/msineWords';
	import MimoMixedScreen from '$lib/acquire/mimomixed/MimoMixedScreen.svelte';
	import { MMIX_STATE_WORDS } from '$lib/acquire/mimomixed/mmixWords';
	import { MS_STATE_WORDS } from '$lib/acquire/mimoshock/msWords';
	import SineScreen from '$lib/acquire/sine/SineScreen.svelte';
	import MixedScreen from '$lib/acquire/mixed/MixedScreen.svelte';
	import TwrScreen from '$lib/acquire/twr/TwrScreen.svelte';
	import { TWR_STATE_WORDS } from '$lib/acquire/twr/twrWords';
	import ExplorerScreen from '$lib/acquire/explorer/ExplorerScreen.svelte';
	import { EXPLORER_STATE_WORDS } from '$lib/acquire/explorer/explorerWords';
	import RecorderScreen from '$lib/acquire/recorder/RecorderScreen.svelte';
	import PlaybackScreen from '$lib/acquire/playback/PlaybackScreen.svelte';
	import ModalTestScreen from '$lib/acquire/modal_test/ModalTestScreen.svelte';
	import ModelFinderScreen from '$lib/acquire/modelfinder/ModelFinderScreen.svelte';
	import { chipState as finderChipState, FINDER_CHIP_WORDS } from '$lib/acquire/modelfinder/finderWords';
	import { MODAL_CHIP_WORDS, chipState } from '$lib/acquire/modal_test/modalTestWords';
	import { RECORDER_STATE_WORDS } from '$lib/acquire/recorder/recorderWords';
	import TestTypeChooser from '$lib/acquire/TestTypeChooser.svelte';
	import ConfigureScreen from '$lib/acquire/ConfigureScreen.svelte';
	import CalibrateScreen from '$lib/acquire/calibrate/CalibrateScreen.svelte';
	import { STATE_WORDS } from '$lib/acquire/words';
	import ActivityPane from '$lib/agent/ActivityPane.svelte';
	import AgentGate from '$lib/agent/AgentGate.svelte';
	import { provideAgentSeatFeed } from '$lib/agent/context';
	import { provideNextStation, provideStationRestore } from '$lib/acquire/screen/stationContext';
	import { agentControlsShown } from '$lib/agent/seat';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const tests = $derived(app.tests);
	// The run screens' headers read the agent seat from here. The activity pane follows a test
	// type's screen as its sibling, only while the station's agent seat is on, so the screen is
	// never remounted when the seat turns on or off.
	// svelte-ignore state_referenced_locally (the shell's one state, never replaced)
	provideAgentSeatFeed(app.acquire.agent);
	// The screen headers name the station the next run drives.
	provideNextStation(() => {
		const sel = app.acquire.selected;
		return sel ? { source: sel.source, cls: sel.class, softening: app.acquire.plantHeld?.softening } : null;
	});
	// The last NI station comes back by itself once this window holds control.
	$effect(() => {
		const acq = app.acquire;
		if (acq.isController && !acq.isLive && acq.lastHardware) untrack(() => void acq.restoreHardwareOnce());
	});
	// The table last applied on this computer is applied again by itself when the service restores it.
	$effect(() => {
		const acq = app.acquire;
		if (acq.isController && !acq.isLive && acq.restoredIsLastApplied) untrack(() => void acq.applyLastTableOnce());
	});
	provideStationRestore(() => {
		const acq = app.acquire;
		const devices = acq.lastHardware;
		if (!devices) return null;
		// The chassis by name: the remembered devices are its modules (the button said "cDAQ2Mod1").
		const chassis = devices.find((d) => d.parent === null)?.id ?? devices[0].parent ?? devices[0].id;
		const why = !acq.isController ? 'Take control to choose a station.' : acq.isLive ? 'A run is live.' : null;
		return { label: `Use ${chassis} again`, use: () => acq.useLastHardware(), why };
	});
	const paneShown = $derived(agentControlsShown(app.acquire.agentSeat) && tests.screen !== null && tests.screen !== 'chooser' && tests.screen !== 'configure' && tests.screen !== 'calibrate');
	const liveWord = $derived(
		app.series.isLive
			? SERIES_STATE_WORDS[app.series.state].word
			: app.acquire.isLive && app.acquire.run
			? STATE_WORDS[app.acquire.run.state]
			: app.mimo.isLive && app.mimo.status
				? STATE_WORDS[app.mimo.status.state]
				: app.shock.isLive && app.shock.status
					? STATE_WORDS[app.shock.status.state]
					: app.srs.isLive && app.srs.status
						? STATE_WORDS[app.srs.status.state]
						: app.sine.isLive && app.sine.status
							? STATE_WORDS[app.sine.status.state]
							: app.mixed.isLive && app.mixed.status
							? STATE_WORDS[app.mixed.status.state]
							: app.twr.isLive && app.twr.status
								? TWR_STATE_WORDS[app.twr.status.state]
								: app.explorer.isLive && app.explorer.status
									? EXPLORER_STATE_WORDS[app.explorer.status.state]
									: app.recorder.isLive && app.recorder.status
										? RECORDER_STATE_WORDS[app.recorder.status.state]
										: app.mimoShock.isLive && app.mimoShock.status
											? MS_STATE_WORDS[app.mimoShock.status.state]
											: app.mimoSine.isLive && app.mimoSine.status
												? MSINE_STATE_WORDS[app.mimoSine.status.state]
												: app.modalTest.isLive && app.modalTest.now
													? MODAL_CHIP_WORDS[chipState(app.modalTest.now.state)]
													: app.mimoMixed.isLive && app.mimoMixed.status
														? MMIX_STATE_WORDS[app.mimoMixed.status.state]
														: app.mimoTwr.isLive && app.mimoTwr.status
															? MTWR_STATE_WORDS[app.mimoTwr.status.state]
															: app.modelFinder.isLive && app.modelFinder.now
																? FINDER_CHIP_WORDS[finderChipState(app.modelFinder.now.state)]
																: null
	);
</script>

{#if tests.deciding}
	<p class="waiting" role="status" data-testid="acquire-waiting">Waiting for the control service</p>
{:else if tests.screen === 'configure'}
	<ConfigureScreen {app} />
{:else if tests.screen === 'calibrate'}
	<CalibrateScreen {app} />
{:else if tests.screen === 'random'}
	<RandomScreen {app} />
{:else if tests.screen === 'mimo_random'}
	{#if app.series.underWay && app.mimo.isLive}<div class="insidenote"><SeriesRunNote {app} /><div class="run"><MimoRandomScreen {app} /></div></div>{:else}<MimoRandomScreen {app} />{/if}
{:else if tests.screen === 'shock'}
	<ShockScreen {app} />
{:else if tests.screen === 'mimo_shock'}
	<MimoShockScreen {app} />
{:else if tests.screen === 'mimo_sine'}
	<MimoSineScreen {app} />
{:else if tests.screen === 'mimo_mixed'}
	<MimoMixedScreen {app} />
{:else if tests.screen === 'mimo_twr'}
	<MimoTwrScreen {app} />
{:else if tests.screen === 'srs'}
	<SrsScreen {app} />
{:else if tests.screen === 'sine'}
	<SineScreen {app} />
{:else if tests.screen === 'mixed'}
	<MixedScreen {app} />
{:else if tests.screen === 'twr'}
	<TwrScreen {app} />
{:else if tests.screen === 'explorer'}
	<ExplorerScreen {app} />
{:else if tests.screen === 'recorder'}
	<RecorderScreen {app} />
{:else if tests.screen === 'playback'}
	<PlaybackScreen {app} />
{:else if tests.screen === 'modal_test'}
	<ModalTestScreen {app} />
{:else if tests.screen === 'series'}
	<SeriesScreen {app} />
{:else if tests.screen === 'model_finder'}
	<ModelFinderScreen {app} />
{:else}
	<TestTypeChooser {tests} {liveWord} />
{/if}{#if paneShown}<AgentGate seat={app.acquire.agentSeat}><ActivityPane feed={app.acquire.agent} connected={app.acquire.connected} /></AgentGate>{/if}

<style>
	/* Shown only if the answer is slow; a quick one never draws it. */
	.waiting {
		padding: var(--sp-5);
		font-size: var(--text-sm);
		color: var(--text-3);
		animation: appear 0s linear 0.6s both;
	}

	@keyframes appear {
		from {
			visibility: hidden;
		}
		to {
			visibility: visible;
		}
	}
</style>
