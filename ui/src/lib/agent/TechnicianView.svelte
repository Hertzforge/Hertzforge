<script lang="ts">
	/**
	 * The technician's view, sized for a tablet at the shaker: who holds the seat, the setup
	 * checklist, Setup is ready (Gate 2) once every item is ticked, and Abort, always in reach. An
	 * agent's request is shown for information only: it is answered at the operator's screen.
	 */
	import type { AgentSeatState, SeatRequest } from '$lib/protocol/types';
	import AgentGate from './AgentGate.svelte';
	import SeatChip from './SeatChip.svelte';
	import { runsWords, type SeatHolder } from './feed.svelte';
	import type { ChecklistItem } from './technician';

	interface Props {
		seat: AgentSeatState | null | undefined;
		holder: SeatHolder | null;
		items: ChecklistItem[];
		setupReady: boolean;
		requests: SeatRequest[];
		connected: boolean;
		busy: boolean;
		refusal: string | null;
		/** A run is live and may be aborted. */
		abortEnabled: boolean;
		/** What the run is, in words, or null with none. */
		runWords: string | null;
		onsetupready: (ready: boolean) => void;
		onabort: () => void;
	}
	let { seat, holder, items, setupReady, requests, connected, busy, refusal, abortEnabled, runWords, onsetupready, onabort }: Props = $props();

	let ticked = $state<Record<string, boolean>>({});
	const done = $derived(items.filter((i) => ticked[i.id]).length);
	const all = $derived(items.length > 0 && done === items.length);
	const readyWhy = $derived(!connected ? 'The control service is not connected.' : !all ? `Tick every item first (${done} of ${items.length}).` : null);
</script>

<AgentGate {seat}>
	<main class="tech" data-agent="technician">
		<header class="top">
			<div>
				<h1>Setup at the Shaker</h1>
				<p class="sub">{runWords ?? 'No run is live.'}</p>
			</div>
			<SeatChip {seat} {holder} />
		</header>

		{#if holder?.kind === 'agent' && !setupReady}
			<p class="wait">
				<svg viewBox="0 0 12 12" width="14" height="14" aria-hidden="true"><path d="M6 0.8L11.2 6 6 11.2 0.8 6z" fill="currentColor" /></svg>
				The agent waits for you to finish this setup.
			</p>
		{/if}

		<ol class="steps" aria-label="Setup checklist">
			{#each items as it (it.id)}
				<li>
					<label class:on={ticked[it.id]}>
						<input type="checkbox" checked={!!ticked[it.id]} disabled={setupReady} onchange={(e) => (ticked = { ...ticked, [it.id]: e.currentTarget.checked })} />
						<span><b>{it.title}</b><small>{it.detail}</small></span>
					</label>
				</li>
			{/each}
		</ol>

		{#if requests.length}
			<ul class="asks" aria-label="Requests waiting at the operator's screen" data-agent="tech-requests">
				{#each requests as r (r.id)}
					<li>{r.agent} asks to start {runsWords(r)}. The operator answers it.</li>
				{/each}
			</ul>
		{/if}

		{#if refusal}<p class="err" role="alert">{refusal}</p>{/if}

		<footer class="foot">
			{#if setupReady}
				<p class="ready" data-agent="gate-2" data-ready="true">
					<svg viewBox="0 0 14 14" width="16" height="16" aria-hidden="true"><path d="M2.5 7.5l3 3 6-7" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" /></svg>
					Setup is ready
				</p>
				<button class="btn big" disabled={!connected || busy} onclick={() => onsetupready(false)}>Not Ready</button>
			{:else}
				<button class="btn primary big" data-agent="setup-ready" disabled={readyWhy !== null || busy} title={readyWhy ?? 'Tell the station the setup is ready for the run (Gate 2).'} onclick={() => onsetupready(true)}>Setup Is Ready</button>
			{/if}
			<button class="btn big abort" data-agent="tech-abort" disabled={!abortEnabled} title={abortEnabled ? 'Abort the run now.' : 'No run is live.'} onclick={onabort}>
				<svg viewBox="0 0 14 14" width="16" height="16" aria-hidden="true"><path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M4.8 7h4.4" stroke="var(--bg-0)" stroke-width="1.8" stroke-linecap="round" /></svg>
				Abort
			</button>
		</footer>
		{#if readyWhy && !setupReady}<p class="hint">{readyWhy}</p>{/if}
	</main>
</AgentGate>

<style>
	.tech {
		display: flex;
		flex-direction: column;
		gap: var(--sp-4);
		max-width: 900px;
		min-height: 100dvh;
		margin: 0 auto;
		padding: var(--sp-5);
		font-size: var(--text-md);
	}

	.top {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: var(--sp-3);
	}

	h1 {
		font-size: var(--text-xl);
		font-weight: var(--weight-strong);
	}

	.sub,
	.hint {
		font-size: var(--text-sm);
		color: var(--text-3);
	}

	.wait {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-3);
		border: 1.5px dashed var(--line-3);
		border-radius: var(--radius-lg);
	}

	.steps {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.steps label {
		display: flex;
		align-items: flex-start;
		gap: var(--sp-3);
		min-height: 52px;
		padding: var(--sp-3);
		background: var(--bg-1);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-lg);
		cursor: pointer;
	}

	.steps label.on {
		border: 1.5px solid var(--text-2);
	}

	.steps input {
		width: 24px;
		height: 24px;
		flex: none;
	}

	.steps span {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.steps small {
		font-size: var(--text-sm);
		color: var(--text-3);
	}

	.foot {
		position: sticky;
		bottom: 0;
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-3);
		padding: var(--sp-3) 0;
		background: var(--bg-0);
	}

	.big {
		min-height: 56px;
		padding: 0 var(--sp-5);
		font-size: var(--text-lg);
	}

	.abort {
		gap: var(--sp-2);
		margin-left: auto;
		color: var(--status-fail-text);
		border: 2px solid currentColor;
	}

	.ready {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		font-size: var(--text-lg);
		font-weight: var(--weight-strong);
	}

	.asks {
		margin: 0;
		padding: var(--sp-3) var(--sp-3) var(--sp-3) var(--sp-6);
		font-size: var(--text-sm);
		color: var(--text-2);
		border: 1.5px dashed var(--line-3);
		border-radius: var(--radius-lg);
	}

	.err {
		font-size: var(--text-sm);
		color: var(--amber-1);
	}
</style>
