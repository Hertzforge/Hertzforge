<script lang="ts">
	import { simulation } from '$lib/app/simulation.svelte';
	import { openLogWindow } from '$lib/runlog/ownWindow';
	/** The shell frame: top bar, workspace rail, the active workspace, and the command palette. */
	import { onMount } from 'svelte';
	import { getApp } from '$lib/app/state.svelte';
	import { hasFileMenu, listenForDrops, listenForFileMenu, listenForOpenedFiles } from '$lib/project/files';
	import { theme } from '$lib/theme/theme.svelte';
	import Acquire from '$lib/workspaces/Acquire.svelte';
	import Analysis from '$lib/workspaces/Analysis.svelte';
	import PaneGuard from './PaneGuard.svelte';
	import Specify from '$lib/workspaces/Specify.svelte';
	import Simulate from '$lib/workspaces/Simulate.svelte';
	import CommandPalette from './CommandPalette.svelte';
	import { listenForUpdateMenu } from './updates';
	import UpdateProgress from './UpdateProgress.svelte';
	import DisplayWindow from './DisplayWindow.svelte';
	import Report from '$lib/workspaces/Report.svelte';
	import FrameNotices from './FrameNotices.svelte';
	import Console from './Console.svelte';
	import Rail from './Rail.svelte';
	import RunLogPanel from '$lib/runlog/RunLogPanel.svelte';
	import TopBar from './TopBar.svelte';

	const app = getApp();
	// Simulate's frame stays once it has been opened, so a simulation and its screens go on
	// while another workspace is shown
	let simulateOpened = $state(false);
	$effect(() => {
		if (app.workspace === 'simulate') simulateOpened = true;
	});
	// the module the person was in before Report, for the template it makes by default
	$effect(() => {
		if (app.workspace !== 'report') app.lastModule = app.workspace;
	});

	onMount(() => {
		if (app.config.popout) return;
		// the Simulate frame reads the window's project again when the window says it changed
		if (app.config.embed) {
			window.addEventListener('message', (e) => {
				if (e.origin !== location.origin) return;
				if (e.data?.hertzforge === 'project') void app.project.join().then(() => simulation.changed(app));
				if (e.data?.hertzforge === 'simulate') simulation.take(app, e.data.flags);
				if (e.data?.hertzforge === 'simulate-shown') app.control.rest(!e.data.shown);
			});
			// the window sends the project and its flags again once the frame can hear them
			window.parent?.postMessage({ hertzforge: 'simulation-ready' }, location.origin);
		}
		theme.init(app.config.theme);
		app.start();
		const stopMenu = listenForFileMenu((act) => void app.project.fileAct(act as 'new' | 'open' | 'import' | 'save' | 'save-as'));
		const stopUpdates = listenForUpdateMenu();
		// files dropped anywhere on the window are imported into the project, or open when
		// `opensOnDrop` says so: by their paths in the desktop app, by their contents in a browser,
		// which gives no path
		const stopDrops = listenForDrops(
			(paths) => void app.project.dropPaths(paths),
			(files) => void app.project.dropFiles(files)
		);
		// files the app was asked to open (a double-clicked project, a run's run.json): opened
		// once the analysis service has the project, as a drop opens them
		const stopOpened = listenForOpenedFiles((paths) => (opening = [...opening, ...paths]));
		return () => {
			stopMenu();
			stopUpdates();
			stopDrops();
			stopOpened();
		};
	});

	let opening = $state<string[]>([]);
	$effect(() => {
		if (!opening.length || !app.analysis.isOpen || !app.project.summary) return;
		const paths = opening;
		opening = [];
		void app.project.openPaths(paths);
	});

	// each time the analysis service connects it is told the display units chosen before, and the
	// shell takes up the empty project the connection starts with
	$effect(() => {
		if (app.config.popout || !app.analysis.isOpen) return;
		void app.person.tell();
		void app.units.sync();
		void app.project.connected();
	});

	// `--run-log [file]`: the log alone, for the keeper's own computer
	let logAsked = false;
	$effect(() => {
		if (!app.config.runLog || logAsked) return;
		logAsked = true;
		app.runLog.shown = true;
		app.runLog.alone = true;
	});
	let logOpened = false;
	$effect(() => {
		if (!app.config.runLogFile || logOpened || !app.analysis.isOpen) return;
		logOpened = true;
		void app.runLog.openLog(app.config.runLogFile);
	});

	// a log opened before the service reconnected is shown again as the service holds it
	$effect(() => {
		if (!app.config.popout && app.analysis.isOpen && app.runLog.shown) void app.runLog.sync();
	});

	/** Drag the run log's edge to size it beside the workspace. */
	function resizeLog(e: PointerEvent) {
		const handle = e.currentTarget as HTMLElement;
		handle.setPointerCapture(e.pointerId);
		const right = window.innerWidth;
		const move = (m: PointerEvent) => app.runLog.resize(right - m.clientX);
		const up = () => {
			handle.removeEventListener('pointermove', move);
			handle.removeEventListener('pointerup', up);
		};
		handle.addEventListener('pointermove', move);
		handle.addEventListener('pointerup', up);
	}

	function onKey(e: KeyboardEvent) {
		// A display window keeps its own keys (it aborts on Cmd or Ctrl and period too).
		if (app.config.popout) return;
		// Abort a live run from anywhere in the shell, whatever has focus (Cmd or Ctrl and period).
		if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && (e.key === '.' || e.code === 'Period')) {
			if (app.acquire.actions.abort.enabled) {
				e.preventDefault();
				void app.acquire.abort();
			} else if (app.shock.actions.abort.enabled) {
				e.preventDefault();
				void app.shock.abort();
			} else if (app.srs.actions.abort.enabled) {
				e.preventDefault();
				void app.srs.abort();
			} else if (app.sine.actions.abort.enabled) {
				e.preventDefault();
				void app.sine.abort();
			} else if (app.twr.actions.abort.enabled) {
				e.preventDefault();
				void app.twr.abort();
			} else if (app.explorer.actions.abort.enabled) {
				e.preventDefault();
				void app.explorer.abort();
			} else if (app.recorder.actions.abort.enabled) {
				e.preventDefault();
				void app.recorder.abort();
			} else if (app.modalTest.actions.abort.enabled) {
				e.preventDefault();
				void app.modalTest.abort();
			}
			return;
		}
		if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 'k') {
			e.preventDefault();
			app.paletteOpen = !app.paletteOpen;
			return;
		}
		// the File menu's keys, where there is no File menu to take them
		if ((e.metaKey || e.ctrlKey) && !e.altKey && !hasFileMenu() && app.analysis.isOpen) {
			const key = e.key.toLowerCase();
			const act = key === 'n' ? 'new' : key === 'o' ? 'open' : key === 's' ? (e.shiftKey ? 'save-as' : 'save') : null;
			if (act) {
				e.preventDefault();
				void app.project.fileAct(act);
				return;
			}
		}
		if (e.altKey && !e.metaKey && !e.ctrlKey && /^Digit[1-9]$/.test(e.code)) {
			e.preventDefault();
			const w = app.workspaces[Number(e.code.slice(5)) - 1];
			if (w) app.go(w.id);
		}
	}

	const info = $derived(app.info);
	let work = $state<HTMLElement | null>(null);

	/** Past the top bar and the rail: the workspace's first control, or the workspace itself. */
	function toWorkspace() {
		work?.focus();
	}

	/** A tab closed or read again loses what the project has not saved: the browser asks first. */
	function onLeave(e: BeforeUnloadEvent) {
		if (app.config.popout || app.config.embed || !app.project.summary?.modified) return;
		e.preventDefault();
	}
</script>

<svelte:window onkeydown={onKey} onbeforeunload={onLeave} />
<svelte:head>{#if !app.config.popout}<title>{info.title} | Hertzforge</title>{/if}</svelte:head>

{#if app.config.popout}
	<DisplayWindow {app} />
{:else if app.config.embed}
	<div class="embedded"><Acquire {app} /></div>
{:else}
<div class="shell">
	<div class="head">
		<button class="skip btn sm" data-testid="skip-link" onclick={toWorkspace}>Skip to the Workspace</button>
		<TopBar {app} />
		<FrameNotices {app} />
	</div>
	<div class="body" class:collapsed={app.railCollapsed} class:logged={app.runLog.shown && !app.runLog.windowed} class:alone={app.runLog.shown && !app.runLog.windowed && app.runLog.alone} style:--runlog-width="{app.runLog.width}px">
		{#if !app.railCollapsed}<Rail workspaces={app.workspaces} current={app.workspace} onselect={(ws) => app.go(ws)} specify={app.specifyShown} onspecify={(on) => app.showSpecify(on)} />{/if}
		<div class="workspace" hidden={app.runLog.shown && !app.runLog.windowed && app.runLog.alone}>
			<div class="ws" role="main" tabindex="-1" aria-label={info.title} bind:this={work}>
			{#if simulateOpened}<div class="kept" hidden={app.workspace !== 'simulate'}><Simulate {app} /></div>{/if}
			{#if app.workspace === 'acquire'}
				<Acquire {app} />
			{:else if app.workspace === 'simulate'}
				<!-- drawn above, where it stays -->
			{:else if app.workspace === 'specify'}
				<PaneGuard><Specify {app} /></PaneGuard>
			{:else if app.workspace === 'report'}
				<Report {app} />
			{:else}
				<Analysis {app} />
			{/if}
			</div>
			{#if app.project.summary}<Console console={app.console} />{/if}
		</div>
		{#if app.runLog.shown && !app.runLog.windowed}
			<div class="logside">
				{#if !app.runLog.alone}
					<!-- svelte-ignore a11y_no_static_element_interactions (a pointer handle; the width is kept between launches) -->
					<div class="edge" title="Drag to size the run log" onpointerdown={resizeLog}></div>
				{/if}
				<RunLogPanel rl={app.runLog} onownwindow={() => { app.runLog.message = openLogWindow(app.runLog) ? '' : 'The window was refused; allow pop-ups for the shell'; }} />
			</div>
		{/if}
	</div>
	<CommandPalette {app} />
	<UpdateProgress />
</div>
{/if}

<style>
	.kept {
		height: 100%;
		min-height: 0;
	}

	.kept[hidden] {
		display: none;
	}

	.embedded {
		height: 100vh;
		min-height: 0;
		display: flex;
		flex-direction: column;
	}

	.shell {
		display: grid;
		grid-template-rows: auto minmax(0, 1fr);
		height: 100vh;
		height: 100dvh;
	}

	.head {
		position: relative;
		min-width: 0;
	}

	/* the first stop of the page, seen only while it has the focus */
	.skip {
		position: absolute;
		top: 6px;
		left: 8px;
		z-index: 30;
	}

	.skip:not(:focus) {
		clip-path: inset(50%);
		pointer-events: none;
	}

	.ws:focus {
		outline: none;
	}

	.ws:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}

	.body {
		display: grid;
		grid-template-columns: var(--rail-width) minmax(0, 1fr);
		min-height: 0;
	}

	.body.collapsed {
		grid-template-columns: minmax(0, 1fr);
	}

	.body.logged {
		grid-template-columns: var(--rail-width) minmax(0, 1fr) var(--runlog-width);
	}

	.body.logged.collapsed {
		grid-template-columns: minmax(0, 1fr) var(--runlog-width);
	}

	.body.logged.alone {
		grid-template-columns: var(--rail-width) minmax(0, 1fr);
	}

	.body.logged.alone.collapsed {
		grid-template-columns: minmax(0, 1fr);
	}

	.logside {
		position: relative;
		min-width: 0;
		min-height: 0;
	}

	.edge {
		position: absolute;
		top: 0;
		bottom: 0;
		left: -3px;
		z-index: 2;
		width: 6px;
		cursor: col-resize;
	}

	.workspace[hidden] {
		display: none;
	}

	.workspace {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
		/* What a pane places without a place of its own (the hidden box of a switch far down a form) is held
		   here. Held by the page, it makes the page taller than the window, and moving focus to it pushes
		   the header out of sight. Clip, not hidden: a hidden box can still be scrolled by focus. */
		position: relative;
		overflow: clip;
	}

	.ws {
		flex: 1;
		min-height: 0;
		min-width: 0;
	}
</style>
