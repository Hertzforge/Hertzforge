<script lang="ts">
	/**
	 * The agent activity pane beside a run screen: the agent's requests for a person to answer,
	 * then what the seat has done, newest first (hand-offs and take-backs, refusals, stop
	 * conditions, requests and their answers, Gate 2, approvals used or void, the seat's setting,
	 * and the agent's notes). Each entry is named in words.
	 */
	import { counted } from '$lib/viz/format';
	import Pane from '$lib/shell/pane/Pane.svelte';
	import { panes, WORK_LEAST } from '$lib/shell/pane/panes.svelte';
	import AgentGate from './AgentGate.svelte';
	import ApprovalPrompt from './ApprovalPrompt.svelte';
	import { ACTIVITY_WORDS, type AgentSeatFeed } from './feed.svelte';

	let { feed, connected }: { feed: AgentSeatFeed; connected: boolean } = $props();

	const answerRefusal = $derived(feed.refusal && ['Approve', 'Decline', 'Ask Why', 'Setup Is Ready'].includes(feed.refusal.verb) ? `${feed.refusal.title}: ${feed.refusal.message}` : null);

	const newestFirst = $derived([...feed.activity].reverse());

	let here = $state<HTMLElement | null>(null);
	/** What the run beside it has over its least. */
	panes.spare.agent = () => ((here?.closest('aside')?.previousElementSibling as HTMLElement | null)?.offsetWidth ?? WORK_LEAST) - WORK_LEAST;

	function hms(ms: number): string {
		const d = new Date(ms);
		return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, '0')).join(':');
	}
</script>

<AgentGate seat={feed.shownSeat}>
	<Pane id="agent" label="Agent activity" mark={feed.requests.length ? { text: String(feed.requests.length), words: `${counted(feed.requests.length, 'request')} waiting` } : null}>
		<div class="agent-pane" data-agent="activity" bind:this={here}>
			{#if feed.requests.length}
				<div class="requests">
					{#each feed.requests as r (r.id)}
						<ApprovalPrompt
							seat={feed.shownSeat}
							request={r}
							setupReady={feed.setupReady}
							{connected}
							busy={feed.busy !== null}
							refusal={answerRefusal}
							onapprove={(id) => void feed.approve(id)}
							ondecline={(id, why) => void feed.decline(id, why)}
							onwhy={(id, q) => void feed.why(id, q)}
							onsetupready={(ready) => void feed.markSetupReady(ready)}
						/>
					{/each}
				</div>
			{/if}
			{#if feed.activity.length}
				<ol class="feed">
					{#each newestFirst as e (e.seq)}
						<li data-kind={e.kind}>
							<time>{hms(e.at)}</time>
							<div><span class="kind">{ACTIVITY_WORDS[e.kind]}</span>{#if e.by}<span class="by">{e.by}</span>{/if}<span class="text">{e.text}</span></div>
						</li>
					{/each}
				</ol>
			{:else}
				<p class="empty">Nothing yet. What the agent and the seat do appears here.</p>
			{/if}
		</div>
	</Pane>
</AgentGate>

<style>
	/*
	 * The pane is the run screen's sibling, never its wrapper: their parent becomes two columns
	 * only while the pane is there, so the screen is not remounted when the seat turns on or off.
	 */
	:global(:has(> aside[data-pane='agent'])) {
		display: grid;
		/* WORK_LEAST: the run keeps its Stop and Abort, and the pane gives way */
		grid-template-columns: minmax(430px, 1fr) minmax(0, auto);
		grid-template-rows: minmax(0, 1fr);
	}

	/* the room a run screen has is what the pane leaves of the workspace, so its width rules ask that */
	:global(:has(> aside[data-pane='agent']) > :not(aside)) {
		container: workspace / inline-size;
		/* what runs past its side is cut there, and not under the pane: a Stop cut off is then seen to be (`endsSeen`) */
		overflow: clip;
	}

	:global(aside[data-pane='agent']) {
		max-width: 100%;
	}

	.agent-pane {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: 0 var(--sp-3) var(--sp-3);
	}

	.requests {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	.feed {
		display: flex;
		flex-direction: column;
		gap: 6px;
		margin: 0;
		padding: 0;
		list-style: none;
		font-size: var(--text-xs);
	}

	.feed li {
		display: grid;
		grid-template-columns: auto 1fr;
		gap: var(--sp-2);
	}

	time {
		font-family: var(--font-mono);
		color: var(--text-3);
	}

	.kind {
		margin-right: 6px;
		padding: 0 5px;
		font-weight: var(--weight-strong);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm);
	}

	/* A refusal or a stop for a person: a heavier edge as well as its word. */
	[data-kind='refused'] .kind,
	[data-kind='attention'] .kind,
	[data-kind='void'] .kind {
		border: 1.5px solid var(--text-1);
	}

	.by {
		margin-right: 6px;
		color: var(--text-2);
	}

	.text {
		color: var(--text-1);
	}

	.empty {
		font-size: var(--text-xs);
		color: var(--text-3);
	}
</style>
