<script lang="ts">
	/** Top bar: where you are, the palette trigger, service state and theme. */
	import { isMac } from '$lib/platform';
	import FileBar from '$lib/project/FileBar.svelte';
	import { hasFileMenu } from '$lib/project/files';
	import type { AppState } from '$lib/app/state.svelte';
	import { theme } from '$lib/theme/theme.svelte';
	import ConnectionPill from './ConnectionPill.svelte';
	import { db } from '$lib/acquire/words';
	import { runLevel, runState } from '$lib/app/liveRun';
	import { unitsLong, unitsSaid } from '$lib/app/unitNames';
	import SeriesMark from '$lib/acquire/series/SeriesMark.svelte';
	import { STATE_WORDS as SERIES_STATE_WORDS, STOP_WORDS } from '$lib/acquire/series/seriesWords';
	import { nameParts, projectName } from '$lib/project/names';
	import Icon from './Icon.svelte';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const themeLabel = $derived(theme.pref === 'system' ? 'System' : theme.pref === 'dark' ? 'Dark' : 'Light');
	/** A live run of any test type stays in reach from wherever it is not on screen: another workspace, the test-type chooser, or another window. */
	const live = $derived(app.tests.live);
	const away = $derived(live && live !== 'series' && !app.runOnScreen ? app.runs[live] : null);
	const level = $derived(away ? runLevel(away) : null);
	/** A series under way stays in reach too, from its run's own screen as well. */
	const seriesAway = $derived(app.series.underWay && !(app.workspace === 'acquire' && app.tests.screen === 'series') ? app.series : null);

	/** The open project's name, once it has one or a file: the rail says which workspace this is. */
	const named = $derived.by(() => {
		const said = projectName(app.project.summary?.title, app.project.summary?.file);
		return said === 'Project' ? '' : said;
	});

	/** Another test's run holds the screen, so the board cannot be opened: the pill then says it. */
	const seriesWhyNot = $derived(app.tests.whyNot('series'));

	function toSeries() {
		app.tests.choose('series');
		app.go('acquire');
	}
</script>

<header class="topbar" class:pills={away || seriesAway}>
	<div class="brand" class:named>
		<button
			class="btn ghost icon sm railbtn"
			data-testid="rail-toggle"
			aria-expanded={!app.railCollapsed}
			aria-label={app.railCollapsed ? 'Show the workspace rail' : 'Minimize the workspace rail'}
			title={app.railCollapsed ? 'Show the workspace rail' : 'Minimize the workspace rail, to give the plots the screen'}
			onclick={() => app.toggleRail()}
		>
			<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true">
				<rect x="1.5" y="2.5" width="13" height="11" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.3" />
				{#if app.railCollapsed}
					<path d="M5 2.5v11" stroke="currentColor" stroke-width="1.3" /><path d="M8.5 6l2 2-2 2" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" />
				{:else}
					<rect x="1.5" y="2.5" width="4" height="11" rx="1.2" fill="currentColor" opacity="0.35" /><path d="M5.5 2.5v11" stroke="currentColor" stroke-width="1.3" /><path d="M10.5 6l-2 2 2 2" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" />
				{/if}
			</svg>
		</button>
		<svg class="mark" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
			<rect x="0.75" y="0.75" width="22.5" height="22.5" rx="6" fill="var(--bg-3)" stroke="var(--line-2)" />
			<path d="M4 13.5c2.2 0 2.2-6 4.4-6s2.2 10 4.4 10 2.2-7 4.4-7H20" fill="none" stroke="var(--blue-2)" stroke-width="1.8" stroke-linecap="round" />
		</svg>
		<span class="name">Hertzforge</span>
		<span class="sep" aria-hidden="true">/</span>
		{#if named}
			{@const parts = nameParts(named)}
			<span class="proj" data-testid="bar-project" title="{named}{app.project.summary?.file ? `, saves to ${app.project.summary.file}` : ''}"><span class="start">{parts ? parts[0] : named}</span>{#if parts}<span class="end">{parts[1]}</span>{/if}</span>
		{:else}
			<span class="ws">{app.info.title}</span>
		{/if}
	</div>

	<button class="trigger" data-testid="palette-trigger" onclick={() => (app.paletteOpen = true)} aria-keyshortcuts={isMac ? 'Meta+K' : 'Control+K'}>
		<Icon name="search" size={15} />
		<span class="ph">Search tools, datasets, actions</span>
		<span class="keys"><kbd>{isMac ? 'Cmd' : 'Ctrl'}</kbd><kbd>K</kbd></span>
	</button>

	<div class="right">
		{#if app.project.summary?.modified}<span class="unsaved" data-testid="unsaved" title="{app.project.summary.title} has changes that are not saved">Unsaved</span>{/if}
		{#if !hasFileMenu()}<FileBar {app} />{/if}
		{#if app.config.mock}
			<span class="mock" data-testid="mock-indicator" title="In-process mock services with synthetic data. Remove ?mock=1 to use the real services.">
				<svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true"><rect x="1.5" y="1.5" width="9" height="9" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.3" stroke-dasharray="2 1.5" /></svg>
				Mock Services
			</span>
		{/if}
		{#if away}
			<span class="runpill" data-testid="run-pill">
				<button class="go" data-testid="run-pill-go" onclick={() => app.showRun()} title="Return to the run">
					<svg viewBox="0 0 10 10" width="8" height="8" aria-hidden="true"><circle cx="5" cy="5" r="4" fill="currentColor" /></svg>
					<span class="which">{app.tests.type(live ?? 'random')?.title}</span> {runState(away)}{#if level !== null}<span class="num lv">{db(level)}</span>{/if}
				</button>
				<button class="btn abort" data-testid="run-pill-abort" disabled={!away.actions.abort.enabled} onclick={() => away.abort()} title="Abort the run now ({isMac ? 'Cmd' : 'Ctrl'} and period)">Abort</button>
			</span>
		{/if}
		{#if seriesAway}
			<span class="runpill series" data-testid="series-pill">
				<button class="go" data-testid="series-pill-go" disabled={seriesWhyNot !== null} onclick={toSeries} title={seriesWhyNot ?? 'Return to the Series board'}>
					<SeriesMark mark={SERIES_STATE_WORDS[seriesAway.state].mark} size={13} />
					<span class="which">{seriesAway.status?.name ?? 'Series'}{seriesAway.step?.test ? `, ${seriesAway.step.test}` : ''}</span>: {SERIES_STATE_WORDS[seriesAway.state].word}
				</button>
				{#if seriesAway.isLive}<button class="stopseries" data-testid="series-pill-stop" disabled={seriesAway.stopping} onclick={() => seriesAway.stop()} title={STOP_WORDS}>{seriesAway.stopping ? 'Stopping' : 'Stop the Series'}</button>{/if}
			</span>
		{/if}
		{#if app.units.systems.length}
			<select class="field units" data-testid="unit-system" aria-label="Display units" title="Display units, now {unitsLong(app.units.name ?? '')}. Plots, readings and forms of the analysis workspaces are in them, and so are the masses of a test's setup. A test's levels stay in the units of its channels, as the channel table states them."
				value={app.units.name} onchange={(e) => app.units.choose(e.currentTarget.value)}>
				{#each app.units.systems as name (name)}<option value={name} title={unitsLong(name)}>{unitsSaid(name)}</option>{/each}
			</select>
		{/if}
		{#if app.person.asked}
			<button class="btn ghost sm who" data-testid="station-who" title="At the station: {app.person.words}. Click to change." aria-label="At the station: {app.person.words}. Change" onclick={() => (app.person.changing = true)}>{app.person.words}</button>
		{/if}
		<button class="btn ghost sm" class:on={app.runLog.shown} data-testid="runlog-toggle" aria-pressed={app.runLog.shown} onclick={() => app.runLog.toggle()}
			title="The run log, written while a test runs, beside any workspace">Run Log</button>
		<ConnectionPill client={app.analysis} label="Analysis" testid="conn-analysis" />
		{#if app.config.control}<ConnectionPill client={app.control} label="Control" testid="conn-control" />{/if}
		<button class="btn ghost sm themebtn" data-testid="theme-toggle" onclick={() => theme.cycle()} title="Theme: {themeLabel}. Click to change." aria-label="Theme: {themeLabel}">
			<Icon name={theme.pref === 'system' ? 'system' : theme.pref === 'dark' ? 'moon' : 'sun'} size={16} />
			<span>{themeLabel}</span>
		</button>
	</div>
</header>

<style>
	.btn.on {
		color: var(--text-1);
		background: var(--bg-4);
		box-shadow: inset 0 0 0 1px var(--line-3);
	}

	.units {
		width: auto;
		max-width: 190px;
		font-size: var(--text-xs);
	}

	.topbar {
		/* The workspace's name gives way first, then the names in the pills; the search gives way before anything is drawn over it. */
		display: flex;
		min-width: 0;
		align-items: center;
		gap: var(--sp-4);
		height: var(--topbar-height);
		padding: 0 var(--sp-3) 0 var(--sp-4);
		background: var(--bg-1);
		border-bottom: 1px solid var(--line-1);
	}

	.brand {
		flex: 1 1000 auto;
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		min-width: 170px;
		overflow: hidden;
		white-space: nowrap;
	}

	.mark {
		flex: none;
	}

	.name {
		font-weight: 760;
		letter-spacing: 0.06em;
		font-size: var(--text-sm);
	}

	.sep {
		color: var(--text-4);
	}

	.ws {
		color: var(--text-2);
		font-size: var(--text-sm);
		overflow: hidden;
		text-overflow: ellipsis;
	}

	/* a long name is cut in its middle: projects of one program often differ only at the end */
	.proj {
		display: flex;
		min-width: 0;
		max-width: 200px;
		color: var(--text-2);
		font-size: var(--text-sm);
	}

	.proj .start {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: pre;
	}

	.proj .end {
		flex: none;
		white-space: pre;
	}

	.trigger {
		flex: 1000 100000 170px;
		min-width: 36px;
		max-width: 400px;
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		height: 30px;
		padding: 0 6px 0 10px;
		color: var(--text-3);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
		transition: border-color var(--dur-fast) var(--ease);
		overflow: hidden;
	}

	.trigger:hover {
		border-color: var(--line-3);
		color: var(--text-2);
	}

	.ph {
		flex: 1;
		text-align: left;
		font-size: var(--text-sm);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.keys {
		display: inline-flex;
		gap: 3px;
	}

	.right > :global(*) {
		flex-shrink: 0;
	}

	/* A series' name is the longer and gives way before a test's. */
	.right > .runpill {
		flex-shrink: 1;
		min-width: 0;
	}

	.right > .runpill.series {
		flex-shrink: 6;
	}

	.right {
		flex: 0 1 auto;
		display: flex;
		align-items: center;
		justify-content: flex-end;
		gap: var(--sp-2);
		min-width: 0;
	}

	.unsaved {
		padding: 1px 6px;
		color: var(--text-2);
		font-size: var(--text-2xs);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm);
	}

	.who {
		display: block;
		max-width: 110px;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.mock {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		height: 22px;
		padding: 0 8px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--text-2);
		border: 1px dashed var(--line-3);
		border-radius: 11px;
		white-space: nowrap;
	}

	.runpill {
		display: inline-flex;
		align-items: stretch;
		height: 26px;
		overflow: hidden;
		border: 1px solid var(--blue-line);
		border-radius: var(--radius-md);
		font-size: var(--text-xs);
	}

	.runpill .go {
		min-width: 0;
		display: inline-flex;
		align-items: center;
		gap: 6px;
		padding: 0 9px;
		color: var(--blue-1);
		background: var(--blue-weak);
		border: 0;
		white-space: nowrap;
	}

	.runpill .go:disabled {
		cursor: default;
		color: var(--text-2);
	}

	.runpill .lv {
		margin-left: 2px;
		padding-left: 7px;
		border-left: 1px solid var(--blue-line);
	}

	.runpill .go :global(svg),
	.runpill .lv,
	.runpill .abort,
	.runpill .stopseries {
		flex-shrink: 0;
	}

	.runpill .go svg {
		animation: pulse 1.2s ease-in-out infinite;
	}

	.which {
		display: inline-block;
		min-width: 0;
		max-width: 30ch;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		vertical-align: bottom;
	}

	.runpill .stopseries {
		padding: 0 10px;
		font-weight: var(--weight-strong);
		color: var(--amber-1);
		background: var(--amber-weak);
		border: 0;
		border-left: 1px solid var(--amber-line);
	}

	.runpill .abort {
		height: auto;
		padding: 0 10px;
		font-size: inherit;
		border: 0;
		border-radius: 0;
	}

	@keyframes pulse {
		50% {
			opacity: 0.35;
		}
	}

	.themebtn span {
		min-width: 5ch;
		text-align: left;
	}

	/* Beside a run's or a series' pill, what is said elsewhere goes: a connection that is up keeps its mark. */
	@media (max-width: 1500px) {
		.pills .sep,
		.pills .ws,
		.pills .mock,
		.pills .themebtn span,
		.pills .right :global(.pill.open .word),
		.pills .name,
		.pills .runpill .lv {
			display: none;
		}

		.pills .brand {
			min-width: 60px;
		}

		.pills .units {
			max-width: 90px;
		}
	}

	/* the rail names the workspace too, and an open project's name says more than the product's */
	@media (max-width: 1400px) {
		.brand.named .name {
			display: none;
		}

		.sep,
		.ws {
			display: none;
		}
	}

	/* the file buttons, the units and the person keep their words, so a connection that is up keeps its mark alone */
	@media (max-width: 1350px) {
		.right :global(.pill.open .word),
		.keys {
			display: none;
		}
	}

	/* the product's name is gone here (below): its room is the search's */
	@media (max-width: 1180px) {
		.brand {
			min-width: 60px;
		}

		/* the search is its mark here, and its room is an open project's name, which had room for one letter */
		.brand.named {
			min-width: 160px;
		}

		.ph {
			display: none;
		}

		.trigger {
			flex-basis: 36px;
			justify-content: center;
			padding: 0;
		}

		.who {
			max-width: 64px;
		}
	}

	@media (max-width: 1020px) {
		.brand,
		.brand.named,
		.pills .brand {
			min-width: 24px;
		}

		.ph,
		.keys,
		.sep,
		.ws,
		.name,
		.runpill .lv {
			display: none;
		}

		.trigger {
			flex-basis: 36px;
			justify-content: center;
			padding: 0;
		}

		/* the right side gives way, or its last button is past the edge: the units keep their words,
		   whose end tells one from another, and a service that answers is its name and its mark */
		.right {
			gap: 4px;
		}

		.who {
			max-width: 64px;
		}
	}

	/* the name of the window's own workspace is on the rail: the product's name keeps its room */
	@media (max-width: 1180px) {
		.sep,
		.ws,
		/* its mark stays: with a project unsaved the name would push the theme button past the edge */
		.name,
		.keys {
			display: none;
		}

		.themebtn span,
		.mock,
		/* beside a pill the project's name had room for one letter */
		.pills .proj {
			display: none;
		}

		/* the units stay beside a pill, so the gaps and the person's name give way: the pill names its test */
		.pills .brand {
			min-width: 46px;
		}

		.pills .right {
			gap: 4px;
		}

		.pills .who {
			max-width: 64px;
		}
	}

	/* Narrower still, the data-source badge keeps its SIM or LIVE stamp and drops the words beside it. */
	@media (max-width: 860px) {
		.right :global(.sim .text),
		.right :global(.live .text) {
			display: none;
		}
	}
</style>
