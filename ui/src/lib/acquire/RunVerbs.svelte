<script lang="ts">
	/**
	 * The verbs that apply now: Apply Setup, Arm, Start, Proceed, New Run, a test type's own, the
	 * level ladder, and Stop and Abort. Stop and Abort are offered to every screen while a run is
	 * live; everything else needs control. A verb that cannot run says why, in words, when it is
	 * focused or hovered, and the next step's reason is always shown.
	 *
	 * In the run bar they sit in a row; in a screen's Run card, large and stacked, the ends full
	 * width at the bottom.
	 */
	import Icon from '$lib/shell/Icon.svelte';
	import type { Snippet } from 'svelte';
	import type { ActionId, RunBarHost } from './actions';
	import { endsSeen } from './screen/endsSeen.svelte';
	import SetupOriginNote from './setupFiles/SetupOriginNote.svelte';
	import RestoredTable from './RestoredTable.svelte';
	import LevelOffNow from './LevelOffNow.svelte';
	import TestLine from './TestLine.svelte';
	import { acquireTable } from './store.svelte';
	import { db } from './words';

	interface Props {
		acq: RunBarHost;
		/** Open the acknowledgement dialog for arming past a feasibility exceedance. */
		onoverride: () => void;
		abortKeys: string;
		/** A window on another monitor: Stop and Abort only. */
		compact?: boolean;
		/** A test type's own verbs, after the shared ones (classical shock's Fire and level moves). */
		verbs?: Snippet;
		/** A row in the run bar, or the stack of a Run card. */
		layout?: 'bar' | 'card';
		/** Verbs drawn elsewhere on the screen, left out here. */
		omit?: ActionId[];
	}
	let { acq, onoverride, abortKeys, compact = false, verbs, layout = 'bar', omit = [] }: Props = $props();

	const run = $derived(acq.run);
	const a = $derived(acq.actions);
	const primary = $derived(acq.primary);

	/** The verb under the pointer or the keyboard focus; its reason is read live from the state. */
	let focusId = $state<ActionId | null>(null);
	let pressedId = $state<ActionId | null>(null);
	let stepDb = $state(1);

	/**
	 * What a verb does, said when the pointer or focus is on it and it can run. Arm and Start sat
	 * side by side with nothing to tell them apart (HMI review, 2026-12-12).
	 */
	const DOES: Partial<Record<ActionId, string>> = {
		apply: 'Apply Setup: send this setup to the control service; nothing drives.',
		arm: 'Arm: open the station and its channels and check the setup; nothing drives until Start.',
		start: 'Start: arm if needed, then begin the run.',
		proceed: 'Proceed: leave the review hold and drive at test level.',
		reset: 'New Run: clear the finished run so the setup can be changed and run again.'
	};
	const hint = $derived.by(() => {
		// what holds the run is said whatever the pointer is on: another verb's reason read beside it as its own.
		// The hold and end boxes draw their own verb and write its reason beside it.
		const boxed = (primary === 'proceed' || primary === 'reset') && omit.includes(primary);
		if (primary && !boxed && a[primary].visible && !a[primary].enabled) return a[primary].reason;
		if (primary === 'apply' && a.start.visible && !a.start.enabled && !focusId) return a.start.reason;
		for (const id of [pressedId, focusId]) if (id && a[id].visible && !a[id].enabled) return a[id].reason;
		if (focusId && a[focusId].visible && a[focusId].enabled) return DOES[focusId] ?? null;
		return null;
	});

	function run_(id: ActionId, fn: () => unknown) {
		if (!a[id].enabled) {
			pressedId = id;
			return;
		}
		pressedId = null;
		void fn();
	}

	function tip(id: ActionId) {
		const leave = () => {
			if (focusId === id) focusId = null;
			if (pressedId === id) pressedId = null;
		};
		return { onfocus: () => (focusId = id), onblur: leave, onmouseenter: () => (focusId = id), onmouseleave: leave };
	}

	const shown = (id: ActionId) => a[id].visible && !omit.includes(id);
	/** Some verb is drawn, so its reason may be said under it; a finished run's card has none and keeps no room. */
	const speaks = $derived((Object.keys(a) as ActionId[]).some(shown));
	/** The window's channel table: a restored one is said beside Arm, with Review and Apply. */
	const tableState = acquireTable();
</script>

<div class="actions" class:card={layout === 'card'} class:compact>
	{#snippet verb(id: ActionId, label: string, icon: 'play' | 'stop' | 'reset' | 'action' | null, onclick: () => unknown, testid: string)}
		{@const s = a[id]}
		{#if s.visible && !omit.includes(id)}
			<button class="btn" class:primary={primary === id} data-testid={testid} aria-disabled={!s.enabled} class:off={!s.enabled} onclick={() => run_(id, onclick)} {...tip(id)}>
				{#if acq.busy === label}
					<svg class="spin" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M6 1.5a4.5 4.5 0 104.5 4.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>
				{:else if icon}
					<Icon name={icon} size={13} />
				{/if}
				{label}
			</button>
		{/if}
	{/snippet}

	<LevelOffNow run={run} level_db={acq.frame?.level_db} />
	{#if !compact}
	<TestLine host={acq} />
	<div class="verbs">
		{@render verb('apply', 'Apply Setup', 'action', () => acq.apply(), 'act-apply')}
		{@render verb('arm', 'Arm', null, () => acq.arm(), 'act-arm')}
		{@render verb('override', 'Arm Past Feasibility', null, onoverride, 'act-override')}
		{@render verb('start', 'Start', 'play', () => acq.start(), 'act-start')}
		{@render verb('proceed', 'Proceed', 'play', () => acq.proceed(), 'act-proceed')}
		{@render verb('reset', 'New Run', 'reset', () => acq.reset(), 'act-reset')}
	</div>
	<SetupOriginNote host={acq} />
	{#if tableState}<RestoredTable acq={tableState} compact />{/if}

	{#if verbs}{@render verbs()}{/if}

	{#if shown('mode')}
		<div class="ladder">
			<span class="eyebrow">Ladder</span>
			<div class="aq-seg sm" role="radiogroup" aria-label="Level ladder" data-testid="mode">
				{#each [['auto', 'Automatic'], ['manual', 'Manual']] as [m, label] (m)}
					<button
						type="button"
						role="radio"
						data-testid="mode-{m}"
						aria-checked={run?.mode === m}
						aria-disabled={!a.mode.enabled}
						onclick={() => run_('mode', () => run?.mode !== m && acq.setMode(m as 'auto' | 'manual'))}
						{...tip('mode')}>{label}</button
					>
				{/each}
			</div>
		</div>
	{/if}

	{#if shown('level')}
		<div class="level" role="group" aria-label="Level">
			<button class="btn icon" data-testid="level-down" aria-label="Level down {stepDb} dB" aria-disabled={!a.level.enabled} class:off={!a.level.enabled} onclick={() => run_('level', () => acq.level(-stepDb))} {...tip('level')}>
				<svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2 6h8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" /></svg>
			</button>
			<select class="field step num" aria-label="Level step" bind:value={stepDb} data-testid="level-step">
				{#each [0.5, 1, 2, 3] as s (s)}<option value={s}>{s} dB</option>{/each}
			</select>
			<button class="btn icon" data-testid="level-up" aria-label="Level up {stepDb} dB" aria-disabled={!a.level.enabled} class:off={!a.level.enabled} onclick={() => run_('level', () => acq.level(stepDb))} {...tip('level')}>
				<svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2 6h8M6 2v8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" /></svg>
			</button>
			<select
				class="field goto num"
				aria-label="Go to a level of the schedule"
				data-testid="level-goto"
				value=""
				disabled={!a.level.enabled}
				title={a.level.reason ?? 'Go to a level of the schedule'}
				onchange={(e) => {
					const v = Number(e.currentTarget.value);
					e.currentTarget.value = '';
					if (Number.isFinite(v)) void acq.goTo(v);
				}}
			>
				<option value="" disabled>Go to level</option>
				{#each run?.levels_db ?? [] as l (l)}<option value={l}>{db(l)}</option>{/each}
			</select>
		</div>
	{/if}

	{/if}

	{#if layout === 'bar'}{@render why()}{/if}

	<div class="ends" data-ends use:endsSeen.watch>
		{#if shown('stop')}
			<button class="btn stop" data-testid="act-stop" aria-disabled={!a.stop.enabled} class:off={!a.stop.enabled} onclick={() => run_('stop', () => acq.stop())} {...tip('stop')}>
				<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M2 4h4l8 8" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" /></svg>
				<span class="two"><span>Stop</span><small>Ramped</small></span>
			</button>
		{/if}
		{#if shown('abort')}
			<button class="btn abort" data-testid="act-abort" aria-disabled={!a.abort.enabled} class:off={!a.abort.enabled} aria-keyshortcuts={abortKeys.replace('Cmd', 'Meta').replace('Ctrl', 'Control').replace(' ', '+')} title={layout === 'card' ? `Abort now (${abortKeys})` : undefined} onclick={() => run_('abort', () => acq.abort())} {...tip('abort')}>
				<svg viewBox="0 0 14 14" width="16" height="16" aria-hidden="true"><path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M4.8 7h4.4" stroke="var(--status-fail-fill)" stroke-width="1.8" stroke-linecap="round" /></svg>
				<span class="two"><span>Abort</span><small>Immediate</small></span>
				<kbd>{abortKeys}</kbd>
			</button>
		{/if}
	</div>
</div>

{#if layout === 'card'}{@render why()}{/if}

{#snippet why()}
<!-- its place is kept while it says nothing: what is under or beside it must not come up under the pointer -->
{#if hint || (!compact && speaks)}
	<p class="hint" class:card-hint={layout === 'card'} class:inline={layout === 'bar'} data-testid="run-hint" aria-live="polite">
		{#if hint}
		<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><circle cx="7" cy="7" r="6" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M7 6.2v4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /><circle cx="7" cy="4.1" r="0.9" fill="currentColor" /></svg>
		<span title={hint}>{hint}</span>
		{/if}
	</p>
{/if}
{/snippet}

<style>
	.actions {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2) var(--sp-4);
		padding: 10px var(--sp-4);
	}

	.verbs {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
	}

	.verbs:empty {
		display: none;
	}

	.btn.off {
		opacity: 0.45;
		cursor: default;
	}

	.btn.primary {
		min-width: 92px;
	}

	.ladder,
	.level {
		display: flex;
		align-items: center;
		gap: 6px;
	}

	.ladder .eyebrow {
		margin-right: 2px;
	}

	.level .field {
		height: var(--control-height);
		width: auto;
		font-size: var(--text-xs);
	}

	.level .step {
		min-width: 74px;
	}

	.level .goto {
		min-width: 118px;
	}

	.ends {
		display: flex;
		gap: var(--sp-2);
		margin-left: auto;
	}

	.ends:empty {
		display: none;
	}

	.two {
		display: inline-flex;
		flex-direction: column;
		align-items: flex-start;
		line-height: 1.05;
	}

	.two small {
		font-size: var(--text-2xs);
		font-weight: var(--weight-regular);
		opacity: 0.8;
	}

	.stop,
	.abort {
		height: 38px;
		padding: 0 14px 0 11px;
	}

	.stop:not(.off) {
		color: var(--amber-1);
		background: var(--amber-weak);
		border-color: var(--amber-line);
	}

	.abort kbd {
		margin-left: 4px;
		/* the button's own ink, whatever it is filled with */
		color: inherit;
		background: transparent;
		border-color: color-mix(in srgb, currentColor 40%, transparent);
	}

	.hint {
		display: flex;
		align-items: flex-start;
		/* its lines are there, said or not */
		min-height: 1.4em;
		line-height: 1.4;
		gap: 6px;
		margin: -2px var(--sp-4) 10px;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	/* In the bar it stands in the row, so the page under it never moves as the pointer crosses a verb. */
	.hint.inline {
		flex: 1 1 200px;
		min-width: 0;
		max-height: 38px;
		margin: 0;
		overflow: hidden;
	}

	.hint svg {
		flex: none;
		margin-top: 0.2em;
		color: var(--text-3);
	}

	.spin {
		animation: spin 0.8s linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}

	@container workspace (max-width: 816px) {
		.ends {
			width: 100%;
			margin-left: 0;
		}
		.ends .btn {
			flex: 1;
		}
	}

	/* A Run card: the verbs large and stacked, Stop and Abort side by side across the bottom. */
	.actions.card {
		flex-direction: column;
		flex-wrap: nowrap;
		align-items: stretch;
		gap: var(--sp-3);
		padding: 0;
	}

	.card .verbs {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
	}

	.card .verbs:empty {
		display: none;
	}

	.card .verbs .btn {
		height: 38px;
		font-size: var(--text-md);
	}

	.card .ladder,
	.card .level {
		flex-wrap: wrap;
	}

	.card .level .goto {
		flex: 1;
	}

	.card .ends {
		display: grid;
		grid-template-columns: 1fr 1fr;
		margin-left: 0;
	}

	.card .stop,
	.card .abort {
		justify-content: flex-start;
		height: 48px;
		min-width: 0;
	}

	/* The key is named on hover in a card, where the button is too narrow to show it. */
	.card .abort kbd {
		display: none;
	}

	.card + .hint {
		min-height: 2.8em;
		margin: var(--sp-2) 0 0;
	}
</style>
