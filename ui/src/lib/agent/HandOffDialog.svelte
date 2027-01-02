<script lang="ts">
	/**
	 * Hand the seat to an agent client (`seat.hand_off`): which client, the level (at most the
	 * site's ceiling and the client's own), the scope, and where the agent must stop for a person.
	 * Opened from the seat chip by the person who holds the seat.
	 */
	import { standBeside } from '$lib/acquire/screen/place';
	import { trapFocus } from '$lib/shell/trapFocus';
	import type { AgentSeatState, SeatHandOffParams, SeatScope, SeatStopOn } from '$lib/protocol/types';
	import AgentGate from './AgentGate.svelte';
	import { LEVEL_NAMES, LEVEL_WORDS, SCOPE_WORDS, STOP_WORDS, handOffLevels, handOffParams, type AgentClient } from './feed.svelte';

	interface Props {
		seat: AgentSeatState | null | undefined;
		open: boolean;
		/**
		 * Modal, with a scrim, only while no run is live. During a run the dialog is not modal and
		 * has no scrim, so the first click on Abort is never taken by it, and it stands clear of both.
		 */
		modal?: boolean;
		/** The installed agent clients, when the service lists them; null, and the name is typed. */
		clients: AgentClient[] | null;
		busy: boolean;
		/** The service's refusal of the last hand-off, in words, or null. */
		refusal: string | null;
		onsend: (p: SeatHandOffParams) => Promise<boolean>;
	}
	let { seat, open = $bindable(), modal = true, clients, busy, refusal, onsend }: Props = $props();

	const SCOPES: SeatScope[] = ['run', 'series', 'until_taken_back'];
	const STOPS: SeatStopOn[] = ['warning', 'hold'];

	let to = $state('');
	let level = $state(0);
	let scope = $state<SeatScope>('run');
	let stopOn = $state<SeatStopOn[]>(['warning']);

	const client = $derived(clients?.find((c) => c.name === to) ?? null);
	const ready = $derived(clients?.filter((c) => c.connected) ?? []);
	const away = $derived(clients?.filter((c) => !c.connected) ?? []);
	const levels = $derived(handOffLevels(seat?.ceiling ?? 0, client?.ceiling ?? null));
	const top = $derived(levels[levels.length - 1] ?? 0);
	const params = $derived(clients && to && !client?.connected ? `${to} is not connected now.` : handOffParams(to, level, scope, stopOn, levels));

	// One connected agent is the choice. Among several the person chooses, and a choice whose agent
	// drops off is kept and refused, never moved to another agent.
	$effect(() => {
		if (open && !to && ready.length === 1) to = ready[0].name;
	});
	// A lower ceiling (another client, or the site's lowered) brings the choice down with it.
	$effect(() => {
		if (level > top) level = top;
	});

	function close() {
		open = false;
	}

	function toggleStop(s: SeatStopOn, on: boolean) {
		stopOn = on ? [...stopOn.filter((x) => x !== s), s] : stopOn.filter((x) => x !== s);
	}

	async function send() {
		if (typeof params === 'string') return;
		if (await onsend(params)) close();
	}

</script>

<AgentGate {seat}>
	{#if open}
		{#if modal}
			<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
			<div class="scrim" data-agent="hand-off-scrim" onclick={close}></div>
		{/if}
		<div class="dialog" role="dialog" aria-modal={modal ? 'true' : 'false'} aria-labelledby="handoff-title" data-agent="hand-off" tabindex="-1" use:trapFocus={{ close, loose: !modal }} use:standBeside={!modal}>
			<h2 id="handoff-title">Hand the Seat to an Agent</h2>
			<p class="lead">The agent drives within the level and scope you choose. You can take the seat back at any time, in one click.</p>

			<label class="lbl" for="handoff-to">Agent client</label>
			{#if clients}
				<select id="handoff-to" class="field" bind:value={to} disabled={!ready.length && !to} data-first>
					<option value="" disabled>{ready.length ? 'Choose an agent' : 'No agent is connected'}</option>
					{#each ready as c (c.name)}<option value={c.name}>{c.name}{c.ceiling !== null ? ` (up to level ${c.ceiling})` : ''}</option>{/each}
					{#each away as c (c.name)}<option value={c.name} disabled>{c.name} (not connected)</option>{/each}
				</select>
				{#if !clients.length}<span class="hint">No agent client is installed on this station. Its administrator installs one.</span>
				{:else if !ready.length}<span class="hint">{away.map((c) => c.name).join(', ')}: installed, not connected. An agent can be chosen here as soon as it connects.</span>{/if}
			{:else}
				<input id="handoff-to" class="field" type="text" bind:value={to} data-first placeholder="The name the client was installed under" autocomplete="off" />
				<span class="hint">A connected client, by the name the station's administrator installed it under.</span>
			{/if}

			<fieldset>
				<legend class="lbl">Level</legend>
				{#each levels as n (n)}
					<label class="radio" class:on={level === n}>
						<input type="radio" name="handoff-level" value={n} checked={level === n} onchange={() => (level = n)} />
						<span><b>{LEVEL_NAMES[n]}</b><span class="hint">{LEVEL_WORDS[n]}</span></span>
						<em>Level {n}</em>
					</label>
				{/each}
				{#if top < 3}<span class="hint">Levels above {top} are not allowed {client?.ceiling !== null && client && client.ceiling < (seat?.ceiling ?? 0) ? 'for this client' : 'at this station'}.</span>{/if}
			</fieldset>

			<fieldset>
				<legend class="lbl">Scope</legend>
				<div class="aq-seg" role="radiogroup" aria-label="Scope">
					{#each SCOPES as s (s)}
						<button type="button" role="radio" aria-checked={scope === s} onclick={() => (scope = s)}>{SCOPE_WORDS[s]}</button>
					{/each}
				</div>
			</fieldset>

			<fieldset>
				<legend class="lbl">Stop for me</legend>
				{#each STOPS as s (s)}
					<label class="check"><input type="checkbox" checked={stopOn.includes(s)} onchange={(e) => toggleStop(s, e.currentTarget.checked)} />{STOP_WORDS[s]}</label>
				{/each}
			</fieldset>

			<p class="cannot"><b>The agent cannot, at any level:</b> change abort limits, drive ceilings or interlocks; power the amplifier before Setup is ready; widen a tolerance at a hold; keep the seat when you take it back.</p>

			{#if refusal}<p class="err" role="alert">{refusal}</p>{:else if typeof params === 'string' && to.trim()}<p class="err" role="alert">{params}</p>{/if}
			<div class="row">
				<button class="btn ghost" onclick={close}>Cancel</button>
				<button class="btn primary" disabled={typeof params === 'string' || busy} onclick={send}>Hand Off</button>
			</div>
		</div>
	{/if}
</AgentGate>

<style>
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 40;
		background: var(--scrim);
	}

	.dialog {
		position: fixed;
		z-index: 41;
		top: 8vh;
		left: 50%;
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		width: min(560px, calc(100vw - 32px));
		max-height: 84vh;
		overflow-y: auto;
		transform: translateX(-50%);
		padding: var(--sp-5);
		background: var(--bg-2);
		border: 1.5px dashed var(--line-3);
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-pop);
	}

	/* Where the box is less high than what is in it, it scrolls. */
	.dialog > :global(*) {
		flex: none;
	}

	h2 {
		font-size: var(--text-lg);
		font-weight: var(--weight-strong);
	}

	.lead,
	.hint {
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.lbl {
		display: block;
		margin-top: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	fieldset {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin: 0;
		padding: 0;
		border: 0;
	}

	.radio {
		display: grid;
		grid-template-columns: auto 1fr auto;
		align-items: center;
		gap: var(--sp-2);
		padding: 6px var(--sp-2);
		font-size: var(--text-sm);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
		cursor: pointer;
	}

	.radio.on {
		border: 1.5px solid var(--text-1);
	}

	.radio > span {
		display: flex;
		flex-direction: column;
	}

	.radio em {
		font-style: normal;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.check {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		font-size: var(--text-sm);
	}

	.cannot {
		padding: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
		background: var(--bg-1);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.err {
		font-size: var(--text-xs);
		color: var(--amber-1);
	}

	.row {
		display: flex;
		justify-content: flex-end;
		gap: var(--sp-2);
		margin-top: var(--sp-2);
	}
</style>
