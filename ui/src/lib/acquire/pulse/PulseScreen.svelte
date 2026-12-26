<script lang="ts">
	/**
	 * The screen of a test type on the pulse page layer, in two steps as Random's: Setup (the setup
	 * in sections with its summary beside every one, so whatever is missing is one click away, and
	 * Apply Setup and Proceed to Run in the bar at the bottom), then Run (the pages of plots and the
	 * control dock). A test that holds for its prediction has a Predict step between them. One header line heads them all: the way back to the test types while no run is
	 * live, the steps, the run's state, clock, level and the type's own numbers, where the data comes
	 * from, and who holds control.
	 */
	import { onMount, type Snippet } from 'svelte';
	import '$lib/acquire/acquire.css';
	import { appliesFirst, flowNoteOf, proceedHold, runHold, opensNew } from '../setupFlow';
	import { acquireTable } from '../store.svelte';
	import { setupHelp } from '$lib/acquire/helpText.svelte';
	import Findings from '../Findings.svelte';
	import Notices from '../Notices.svelte';
	import ScreenHeader from '../screen/ScreenHeader.svelte';
	import type { PulseScreenHost } from './pulseScreen';

	interface Props {
		host: PulseScreenHost;
		/** The run's screen, for whether its Run card is in view. */
		screen: { cardInView(kind: string): boolean };
		/** The test's name. */
		name: string;
		/** The screen's test id (`sine-screen`). */
		testid: string;
		/** The setup tabs' and panel's id prefix. */
		ids: string;
		sections: { id: string; label: string }[];
		/** The setup section shown. */
		setup: Snippet<[string]>;
		/** The setup's summary, beside every section; it opens a section by its id. */
		summary: Snippet<[(id: string) => void]>;
		/** The setup file bar, across the whole section above it and the summary, where a seed waiting for an answer has room to be read. */
		files?: Snippet;
		/** The prediction, a step between Setup and Run; absent on a test with none. */
		predict?: Snippet;
		/** The run: its pages and its dock. */
		run: Snippet;
		/** The type's own numbers in the header, in place of the time at level. */
		nums?: Snippet;
		/** Back to the test types; absent while the screen cannot be left. */
		onleave?: (() => void) | null;
		/** Open Configure (the station). */
		onconfigure?: (() => void) | null;
		/** True when the keyboard should land on the test's name on arrival. */
		takeFocus?: () => boolean;
		/** The footer's words while the run is live. */
		liveNote?: string;
		/** What the setup lacks before a run beyond its fields (a stored model not loaded); null when nothing. */
		missing?: string | null;
		/** Proceed to Run's title when it can run. */
		proceedTitle?: string;
		abortKeys: string;
		/** Notices take room of their own over the page, for a screen that scrolls, and cover nothing. */
		clearNotices?: boolean;
	}
	let { host, screen, name, testid, ids, sections, setup, summary, files, predict, run, nums, onleave = null, onconfigure = null, takeFocus, liveNote = 'The run is live; the setup is locked until it ends.', missing = null, proceedTitle = 'Apply the setup and show the run.', abortKeys, clearNotices = false }: Props = $props();

	let heading = $state<HTMLElement | null>(null);
	onMount(() => {
		if (takeFocus?.()) heading?.focus();
	});

	/** The window's channel table and seed bar. */
	const station = acquireTable();
	const step = $derived(host.step);
	/** The run holds for its stored model's check, which is then the next thing to press. */
	const checking = $derived(host.run?.phase === 'model_check');
	const section = $derived(host.section);
	/** What the check says about the setup as a whole, which no field shows. */
	const general = $derived([...(host.fieldErrors.setup ?? []).map((message) => ({ level: 'error' as const, message })), ...(host.fieldWarnings.setup ?? []).map((message) => ({ level: 'warning' as const, message }))]);
	const tabs = $derived(sections.map((s) => ({ ...s, errors: host.counts[s.id]?.errors ?? 0, warnings: host.counts[s.id]?.warnings ?? 0 })));

	/** Why Proceed to Run waits, or null. An observer only looks, so it never waits. */
	const proceedWhy = $derived(proceedHold(host, tabs, station));
	/** Why Run in the header waits: a run the service holds can be looked at whatever this setup lacks. */
	const runWhy = $derived(runHold(host, tabs, station));
	const flowNote = $derived(flowNoteOf(host, tabs, station, proceedWhy, liveNote, missing));
	let proceeding = $state(false);

	/** Setup to Run: apply the setup if this screen holds control and it changed, then show the run. */
	async function proceed(fresh = false) {
		// Past Setup the step is only a look at the run: the setup is not sent again from there.
		if (step !== 'setup') {
			host.step = 'run';
			return;
		}
		if ((fresh ? proceedWhy : runWhy) || proceeding) return;
		if (appliesFirst(host, fresh)) {
			proceeding = true;
			const ok = await host.apply();
			proceeding = false;
			if (!ok) return;
		}
		// the footer's Proceed is to the next run, not to the one that ended
		else if (fresh && opensNew(host)) {
			proceeding = true;
			await host.reset();
			proceeding = false;
		}
		host.step = 'run';
	}

	function open(id: string) {
		host.step = 'setup';
		host.section = id;
	}

	const apply = $derived(host.actions.apply);
	let applying = $state(false);
	async function applySetup() {
		if (!apply.enabled || applying) return;
		applying = true;
		await host.apply();
		applying = false;
	}

	/** Stop and Abort stay in reach: in the header whenever a live run's Run card is out of view. */
	const endsInHeader = $derived(host.isLive && !(step === 'run' && screen.cardInView('run')));
	/** What the state chip says on hover: how the run ended, or what the next step waits on. */
	const reason = $derived.by(() => {
		const r = host.run;
		if (r?.state === 'finished' && r.end) return r.end.message;
		const p = host.primary;
		return p && host.actions[p].visible && !host.actions[p].enabled ? host.actions[p].reason : null;
	});

	let tablist = $state<HTMLElement | null>(null);
	let body = $state<HTMLElement | null>(null);
	/** The height the section is shown in: the notices above it and a second row of tabs take from it. */
	let room = $state(600);

	// Each section opens at its top.
	$effect(() => {
		void host.section;
		void host.step;
		body?.scrollTo({ top: 0 });
	});

	function onTabKey(e: KeyboardEvent) {
		const list = sections.map((t) => t.id);
		const i = list.indexOf(section);
		let next = -1;
		if (e.key === 'ArrowRight') next = (i + 1) % list.length;
		else if (e.key === 'ArrowLeft') next = (i - 1 + list.length) % list.length;
		else if (e.key === 'Home') next = 0;
		else if (e.key === 'End') next = list.length - 1;
		if (next < 0) return;
		e.preventDefault();
		open(list[next]);
		tablist?.querySelector<HTMLButtonElement>(`[data-tab="${list[next]}"]`)?.focus();
	}
</script>

<div class="acquire" data-testid={testid}>
	<ScreenHeader acq={host} {name} {step} onsetup={() => (host.step = 'setup')} onpredict={predict ? () => (host.step = 'predict') : null} onrun={() => proceed()} runWhy={step === 'setup' ? runWhy : null} {onleave} {onconfigure} {reason} ends={endsInHeader} {abortKeys} {nums} bind:heading />
	<!-- Notices float over the top of a run, so one never pushes the plots down; the setup makes room, so one never covers a tab. -->
	<div class="notices" class:clear={clearNotices || step === 'setup'}><div class="stack"><Notices acq={host} /></div></div>

	{#if step === 'setup'}
		<div class="tabrow">
		<div class="tabs" role="tablist" aria-label="{name} setup sections" bind:this={tablist} tabindex="-1" onkeydown={onTabKey}>
			{#each tabs as t (t.id)}
				<button role="tab" id="{ids}-tab-{t.id}" data-tab={t.id} data-testid="tab-{t.id}" aria-selected={section === t.id} aria-controls="{ids}-panel" tabindex={section === t.id ? 0 : -1} class:on={section === t.id} onclick={() => open(t.id)}>
					{t.label}
					{#if t.errors > 0}
						<span class="mark err" title="{t.errors} {t.errors === 1 ? 'error' : 'errors'}">
							<svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true"><path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--status-fail-text)" stroke-width="1.7" stroke-linecap="round" /></svg>
							<span class="num">{t.errors}</span><span class="visually-hidden">{t.errors === 1 ? 'error' : 'errors'}</span>
						</span>
					{:else if t.warnings > 0}
						<span class="mark warn" title="{t.warnings} {t.warnings === 1 ? 'warning' : 'warnings'}">
							<svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true"><path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /></svg>
							<span class="num">{t.warnings}</span><span class="visually-hidden">{t.warnings === 1 ? 'warning' : 'warnings'}</span>
						</span>
					{/if}
				</button>
			{/each}
			{#if host.locked}
				<span class="locked" data-testid="setup-locked">
					<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><rect x="3" y="6.5" width="8" height="6" rx="1" fill="currentColor" /><path d="M4.8 6.5V4.8a2.2 2.2 0 014.4 0v1.7" fill="none" stroke="currentColor" stroke-width="1.4" /></svg>
					Locked while the run is live
				</span>
			{/if}
		</div>
		<button type="button" class="helptoggle" aria-pressed={setupHelp.shown} data-testid="setup-help-toggle" title="Show or hide the explanation under each heading" onclick={() => setupHelp.toggle()}>
			{setupHelp.shown ? 'Hide Explanations' : 'Show Explanations'}
		</button>
		</div>

		<div class="body" class:quiet={!setupHelp.shown} bind:this={body} bind:clientHeight={room} style:--room="{room}px" id="{ids}-panel" role="tabpanel" aria-labelledby="{ids}-tab-{section}" tabindex="-1">
			{#if files}<div class="files">{@render files()}</div>{/if}
			<div class="withsum">
				<div class="main">
					<Findings items={general} testid="setup-findings" />
					{@render setup(section)}
				</div>
				<!-- One column: the summary snippet renders the setup file bar and the summary, and as
				     two grid items the summary wrapped under the section, half a screen down (HMI
				     review, 2026-12-12). -->
				<div class="side">{@render summary(open)}</div>
			</div>
		</div>

		<footer class="flowbar" data-testid="setup-footer">
			<p class="flownote {flowNote.tone}" data-testid="flow-check" aria-live="polite">
				{#if flowNote.tone === 'warn'}
					<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /><path d="M7 5.4v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /></svg>
				{:else if flowNote.tone === 'pass'}
					<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><path d="M2.5 7.3l2.8 2.8 6-6.3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" /></svg>
				{/if}
				{flowNote.text}
			</p>
			{#if apply.visible}
				<button class="btn" data-testid="act-apply" aria-disabled={!apply.enabled || applying} class:off={!apply.enabled} title={apply.reason ?? 'Send this setup to the control service.'} onclick={applySetup}>
					{#if applying}<svg class="spin" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M6 1.5a4.5 4.5 0 104.5 4.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>{/if}
					Apply Setup
				</button>
			{/if}
			<button class="btn" class:primary={!checking} data-testid="proceed-to-run" aria-disabled={!!proceedWhy || proceeding} class:off={!!proceedWhy} title={proceedWhy ?? proceedTitle} onclick={() => proceed(true)}>
				Proceed to Run
				<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M4.5 2.5L8 6l-3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
			</button>
		</footer>
	{:else if step === 'predict' && predict}
		<div class="body" bind:this={body} data-testid="predict-step">{@render predict()}</div>
	{:else}
		<div class="run" id="{ids}-panel-live" data-testid="run-view">{@render run()}</div>
	{/if}
</div>

<style>
	.acquire {
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 0;
	}

	.notices {
		position: relative;
		height: 0;
		z-index: 40;
	}

	.stack {
		position: absolute;
		top: var(--sp-2);
		left: 50%;
		transform: translateX(-50%);
		width: min(640px, calc(100% - 32px));
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		pointer-events: none;
	}

	.notices.clear {
		height: auto;
	}

	.notices.clear .stack {
		position: static;
		margin: 0 auto;
		transform: none;
	}

	.notices.clear .stack:not(:empty) > :global(:first-child) {
		margin-top: var(--sp-2);
	}

	.stack > :global(*) {
		pointer-events: auto;
		box-shadow: var(--shadow-pop);
	}

	/* The tinted notices are translucent: lay them on the page colour so a plot never shows through. */
	.stack > :global(.aq-notice.warn) {
		background: linear-gradient(var(--amber-weak), var(--amber-weak)), var(--bg-2);
	}

	.stack > :global(.aq-notice.pass) {
		background: linear-gradient(var(--blue-weak), var(--blue-weak)), var(--bg-2);
	}

	.tabrow {
		display: flex;
		align-items: flex-end;
		gap: var(--sp-3);
		margin: var(--sp-3) var(--sp-5) 0;
		border-bottom: 1px solid var(--line-2);
	}

	.tabs {
		display: flex;
		flex: 1;
		min-width: 0;
		align-items: flex-end;
		gap: 2px;
		/* a second row before a tab nobody can see */
		flex-wrap: wrap;
	}

	.tabs button {
		position: relative;
		display: inline-flex;
		align-items: center;
		gap: 6px;
		height: 34px;
		padding: 0 14px;
		font-size: var(--text-sm);
		font-weight: var(--weight-medium);
		color: var(--text-3);
		background: transparent;
		border: 0;
		border-radius: var(--radius-md) var(--radius-md) 0 0;
		white-space: nowrap;
	}

	.tabs button:hover {
		color: var(--text-1);
		background: var(--bg-2);
	}

	.tabs button.on {
		color: var(--text-1);
		font-weight: var(--weight-strong);
	}

	.tabs button.on::after {
		content: '';
		position: absolute;
		left: 8px;
		right: 8px;
		bottom: -1px;
		height: 3px;
		background: var(--blue-2);
		border-radius: 2px 2px 0 0;
	}

	.mark {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		font-size: var(--text-2xs);
	}

	.mark.err {
		color: var(--amber-1);
	}

	.mark.warn {
		color: var(--amber-2);
	}

	.locked {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		margin: 0 0 8px auto;
		padding-left: var(--sp-3);
		font-size: var(--text-xs);
		color: var(--text-2);
		white-space: nowrap;
	}

	.body {
		/* holds the hidden labels and boxes inside it, or they stretch the page */
		position: relative;
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: var(--sp-3) var(--sp-5) var(--sp-6);
		/* what a seed's buttons, held to its foot, go down past to stand on its very edge */
		--foot: var(--sp-6);
	}

	.body:focus {
		outline: none;
	}

	/* Explanations hidden: a section opens on its fields. */
	.body.quiet :global(.aq-lead) {
		display: none;
	}

	.helptoggle {
		flex: none;
		margin-bottom: 4px;
		padding: 2px 8px;
		border: 1px solid var(--line-1);
		border-radius: var(--radius-sm, 4px);
		background: transparent;
		color: var(--text-2);
		font-size: var(--text-xs);
		cursor: pointer;
	}

	.helptoggle[aria-pressed='true'] {
		color: var(--text-1);
		border-color: var(--line-2, var(--line-1));
	}

	.files {
		margin-bottom: var(--sp-3);
	}

	.withsum {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 300px;
		gap: var(--sp-3);
		align-items: start;
	}

	.main {
		min-width: 0;
	}

	/* The summary stays in view while a long section scrolls. */
	.side {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
		position: sticky;
		top: 0;
		max-height: calc(var(--room) - var(--sp-3));
		--foot: 0px;
		overflow-y: auto;
	}

	.flowbar {
		display: flex;
		align-items: center;
		gap: var(--sp-3);
		padding: var(--sp-2) var(--sp-5);
		background: var(--bg-1);
		border-top: 1px solid var(--line-1);
	}

	.flownote {
		display: inline-flex;
		flex: 1;
		align-items: center;
		gap: 6px;
		min-width: 0;
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.flownote.warn {
		font-weight: var(--weight-strong);
		color: var(--amber-1);
	}

	.flownote.pass {
		color: var(--blue-1);
	}

	.flowbar .btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.flowbar .spin {
		animation: spin 0.8s linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	/* The run fills what the header leaves: the plots on their page, the controls beside them. */
	.run {
		flex: 1;
		min-height: 0;
		padding: 6px 6px 4px var(--sp-3);
	}

	@media (max-width: 1100px) {
		.withsum {
			grid-template-columns: minmax(0, 1fr);
		}
		.side {
			position: static;
			max-height: none;
			/* in one column its scroll is the section's, on whose edge a seed's buttons stand */
			overflow: visible;
			--foot: var(--sp-6);
		}
		/* a seed waiting for an answer comes first, or it would stand under the whole setup */
		.side:has(:global(.pending)) {
			order: -1;
		}
	}

	@media (max-width: 760px) {
		.body {
			padding-left: var(--sp-3);
			padding-right: var(--sp-3);
		}
		.tabrow {
			margin-left: var(--sp-3);
			margin-right: var(--sp-3);
		}
	}
</style>
