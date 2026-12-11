<script lang="ts">
	/**
	 * The agent activity pane beside a run screen: the agent's requests for a person to answer,
	 * then what the seat has done, newest last (hand-offs and take-backs, refusals, stop
	 * conditions, requests and their answers, Gate 2, approvals used or void, the seat's setting,
	 * and the agent's notes). Each entry is named in words.
	 */
	import AgentGate from './AgentGate.svelte';
	import ApprovalPrompt from './ApprovalPrompt.svelte';
	import { ACTIVITY_WORDS, type AgentSeatFeed } from './feed.svelte';

	let { feed, connected }: { feed: AgentSeatFeed; connected: boolean } = $props();

	let shown = $state(true);
	const answerRefusal = $derived(feed.refusal && ['Approve', 'Decline', 'Ask Why', 'Setup Is Ready'].includes(feed.refusal.verb) ? `${feed.refusal.title}: ${feed.refusal.message}` : null);

	function hms(ms: number): string {
		const d = new Date(ms);
		return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, '0')).join(':');
	}
</script>

<AgentGate seat={feed.seat}>
	<aside class="pane agent-pane" class:folded={!shown} aria-label="Agent activity" data-agent="activity">
		<div class="head">
			<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M6 0.8L11.2 6 6 11.2 0.8 6z" fill="currentColor" /></svg>
			{#if shown}<h2>Agent Activity</h2>{/if}
			<button class="btn ghost sm" aria-expanded={shown} title={shown ? 'Fold the agent activity pane' : 'Show the agent activity pane'} onclick={() => (shown = !shown)}>{shown ? 'Fold' : 'Agent'}</button>
		</div>
		{#if shown}
			{#if feed.requests.length}
				<div class="requests">
					{#each feed.requests as r (r.id)}
						<ApprovalPrompt
							seat={feed.seat}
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
					{#each feed.activity as e (e.seq)}
						<li data-kind={e.kind}>
							<time>{hms(e.at)}</time>
							<div><span class="kind">{ACTIVITY_WORDS[e.kind]}</span>{#if e.by}<span class="by">{e.by}</span>{/if}<span class="text">{e.text}</span></div>
						</li>
					{/each}
				</ol>
			{:else}
				<p class="empty">Nothing yet. What the agent and the seat do appears here.</p>
			{/if}
		{/if}
	</aside>
</AgentGate>

<style>
	/*
	 * The pane is the run screen's sibling, never its wrapper: their parent becomes two columns
	 * only while the pane is there, so the screen is not remounted when the seat turns on or off.
	 */
	:global(:has(> aside.agent-pane)) {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		grid-template-rows: minmax(0, 1fr);
	}

	.pane {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		width: 320px;
		min-height: 0;
		height: 100%;
		padding: var(--sp-3);
		overflow-y: auto;
		background: var(--bg-1);
		border-left: 1px solid var(--line-1);
	}

	.pane.folded {
		width: auto;
		padding: var(--sp-2);
	}

	.head {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
	}

	.folded .head {
		flex-direction: column;
	}

	h2 {
		flex: 1;
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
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
