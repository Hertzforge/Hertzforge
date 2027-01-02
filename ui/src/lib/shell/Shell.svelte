<script lang="ts">
	import { projectName } from '$lib/project/names';
	import { abortAny, isAbortKey } from '$lib/app/liveRun';
	import { simulation } from '$lib/app/simulation.svelte';
	import { openLogWindow } from '$lib/runlog/ownWindow';
	/** The shell frame: top bar, the project, the package menu, the active workspace, and the command palette. */
	import { onMount, untrack } from 'svelte';
	import { getApp } from '$lib/app/state.svelte';
	import { hasFileMenu, listenForDrops, listenForFileMenu, listenForOpenedFiles } from '$lib/project/files';
	import { theme } from '$lib/theme/theme.svelte';
	import Acquire from '$lib/workspaces/Acquire.svelte';
	import Analysis from '$lib/workspaces/Analysis.svelte';
	import PaneGuard from './PaneGuard.svelte';
	import Specify from '$lib/workspaces/Specify.svelte';
	import Simulate from '$lib/workspaces/Simulate.svelte';
	import AskBox from './AskBox.svelte';
	import CommandPalette from './CommandPalette.svelte';
	import { listenForUpdateMenu } from './updates';
	import UpdateProgress from './UpdateProgress.svelte';
	import DisplayWindow from './DisplayWindow.svelte';
	import Report from '$lib/workspaces/Report.svelte';
	import FrameNotices from './FrameNotices.svelte';
	import Awaited from './Awaited.svelte';
	import Landing from './Landing.svelte';
	import ProjectFormBox from '$lib/project/ProjectFormBox.svelte';
	import Console from './Console.svelte';
	import Rail from './Rail.svelte';
	import AgentGate from '$lib/agent/AgentGate.svelte';
	import RequestWaits from '$lib/agent/RequestWaits.svelte';
	import Pane from './pane/Pane.svelte';
	import { MENU_ICONS, PANES, panes, STRIP, WORK_LEAST, WORK_LEAST_HIGH } from './pane/panes.svelte';
	import MenuItem from '$lib/acquire/screen/MenuItem.svelte';
	import ProjectPanel from '$lib/project/ProjectPanel.svelte';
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
		const stopOpened = listenForOpenedFiles((paths) => {
			app.landing.leave();
			opening = [...opening, ...paths];
		});
		return () => {
			stopMenu();
			stopUpdates();
			stopDrops();
			stopOpened();
		};
	});

	let opening = $state<string[]>([]);
	$effect(() => {
		if (!opening.length || !app.analysis.isOpen || app.project.bringing || !app.project.summary) return;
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

	// a run's screen has the window: the project folds itself while one is on show, a simulation's too
	$effect(() => {
		const running = app.runShowing || (app.workspace === 'simulate' && simulation.runShowing);
		untrack(() => panes.tuck('project', 'run', running));
	});
	// the Simulate frame says when a run's screen is on show in it: the project beside it is the window's
	$effect(() => {
		if (app.config.embed) window.parent?.postMessage({ hertzforge: 'simulation-run', showing: app.runShowing }, location.origin);
	});
	// what was picked in the tree elsewhere is read once a workspace that draws it is on show
	$effect(() => {
		void app.workspace;
		untrack(() => {
			panes.reread();
			app.analyze.catchUp();
		});
	});

	const logged = $derived(app.runLog.shown && !app.runLog.windowed);
	/** The run log fills the window, for a keeper who analyzes elsewhere; the top bar then has the run's Stop and Abort. */
	const alone = $derived(app.logFills);

	// The panes give way before the package does: drawn narrower first, by the rules below, then folded.
	let across = $state(0);
	let working = $state<HTMLElement | null>(null);
	/** The agent's activity stands inside the package's room, beside the run, and adds its own least to it. */
	const agent = $derived(panes.drawn.has('agent') ? (panes.folded('agent') ? STRIP : PANES.agent.min) : 0);
	const least = $derived(WORK_LEAST + agent);
	$effect(() => {
		const room = alone || !across ? Infinity : across - (panes.shut('menu') ? MENU_ICONS : PANES.menu.size);
		untrack(() => (panes.room = room));
	});
	panes.spare.project = panes.spare.runlog = () => (working?.offsetWidth ?? 0) - least;
	panes.spare.console = () => (work?.offsetHeight ?? 0) - WORK_LEAST_HIGH;
	function logInWindow() {
		app.runLog.message = openLogWindow(app.runLog) ? '' : 'The window was refused; allow pop-ups for the shell';
	}

	function onKey(e: KeyboardEvent) {
		// A display window keeps its own keys (it aborts on Cmd or Ctrl and period too).
		if (app.config.popout) return;
		// Abort a live run from anywhere in the shell, whatever has focus (Cmd or Ctrl and period).
		if (isAbortKey(e)) {
			if (abortAny(app.runs)) e.preventDefault();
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

	/** The project's name goes first: it is what a browser tab has room for. */
	const open = $derived.by(() => {
		const said = projectName(app.project.summary?.title, app.project.summary?.file);
		return said === 'Project' ? '' : said;
	});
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
<svelte:head>{#if !app.config.popout}<title>{open ? `${open} | ` : ''}{app.landing.page ? 'Open a Project' : info.title} | Hertzforge</title>{/if}</svelte:head>

{#if app.config.popout}
	<DisplayWindow {app} />
{:else if app.config.embed}
	<div class="embedded"><AgentGate seat={app.acquire.agentSeat}><RequestWaits {app} /></AgentGate><div class="framed"><Acquire {app} /></div></div>
{:else}
<div class="shell">
	<div class="head">
		<button class="skip btn sm" data-testid="skip-link" onclick={toWorkspace}>Skip to the Workspace</button>
		<TopBar {app} />
		<FrameNotices {app} />
		<AgentGate seat={app.acquire.agentSeat}><RequestWaits {app} /></AgentGate>
	</div>
	{#if app.landing.shown}
	<div class="first" role="main" tabindex="-1" aria-label="Open a Project" bind:this={work}><Landing {app} /></div>
	{:else if app.landing.page}
	<div class="first" role="main" tabindex="-1" aria-label="Looking for the Project" bind:this={work}><Awaited {app} /></div>
	{:else}
	<div class="body" bind:clientWidth={across} style:--work-least="{least}px" style:--work-least-high="{WORK_LEAST_HIGH}px">
		<!-- the project, the packages, the package: left to right the same in every one -->
		<div class="beside" hidden={alone}><ProjectPanel {app} /></div>
		<Rail workspaces={app.workspaces} current={app.workspace} onselect={(ws) => app.go(ws)} specify={app.specifyShown} onspecify={(on) => app.showSpecify(on)} />
		<div class="workspace" hidden={alone} bind:this={working}>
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
		{#if logged}
			<Pane id="runlog" fill={alone} fixed>
				{#snippet menu(close: () => void)}
					<MenuItem kind="check" label="Fill the Window" checked={app.runLog.alone} testid="runlog-alone" onclick={() => (close(), (app.runLog.alone = !app.runLog.alone))} />
					<MenuItem label="Open in Its Own Window" testid="runlog-own-window" onclick={() => (close(), logInWindow())} />
				{/snippet}
				<RunLogPanel rl={app.runLog} paned />
			</Pane>
		{/if}
	</div>
	{/if}
	{#if !(app.landing.shown && app.project.form === 'new')}<ProjectFormBox {app} />{/if}
	<CommandPalette {app} />
	<UpdateProgress />
	<AskBox />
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
		container: workspace / inline-size;
	}

	/* no display of its own: the agent's activity makes two columns of whatever holds it */
	.framed {
		flex: 1;
		min-height: 0;
	}

	.shell {
		display: grid;
		/* the window's width and no more: sized by their content, the panes ran past its side and took the top bar with them */
		grid-template-columns: minmax(0, 1fr);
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

	.first {
		min-height: 0;
	}

	.first:focus {
		outline: none;
	}

	.first:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}

	.body {
		display: flex;
		min-height: 0;
	}

	/* no box of its own: the pane in it gives way as the others do */
	.beside {
		display: contents;
	}

	.body > :global(.pane:not(.folded)),
	.beside > :global(.pane:not(.folded)) {
		flex-shrink: var(--gives);
		min-width: var(--least);
	}

	.workspace > :global(.pane:not(.folded)) {
		flex-shrink: 1;
		min-height: var(--least);
	}

	.beside[hidden] {
		display: none;
	}

	.workspace[hidden] {
		display: none;
	}

	.workspace {
		display: flex;
		flex: 1 0 0;
		flex-direction: column;
		/* Stop and Abort of any run screen stand in this much: the panes beside it give way first */
		min-width: var(--work-least);
		min-height: 0;
		/* What a pane places without a place of its own (the hidden box of a switch far down a form) is held
		   here. Held by the page, it makes the page taller than the window, and moving focus to it pushes
		   the header out of sight. Clip, not hidden: a hidden box can still be scrolled by focus. */
		position: relative;
		overflow: clip;
	}

	/* what a package lays out by: the room it has, whatever panes are open beside it, not the window */
	.ws {
		flex: 1 0 0;
		min-height: var(--work-least-high);
		min-width: 0;
		container: workspace / inline-size;
	}
</style>
