<script lang="ts">
	/**
	 * The run screen's agent seat controls: the seat chip, Take Back while an agent holds the seat,
	 * and Hand Off for the person who holds it. They sit in a slot of fixed width, so the chip's
	 * words and the buttons that come and go never move Abort beside them. Reads the workspace's
	 * feed (`agentSeatFeed`); with none, or the seat off, nothing.
	 */
	import AgentGate from './AgentGate.svelte';
	import HandOffDialog from './HandOffDialog.svelte';
	import SeatChip from './SeatChip.svelte';
	import TakeBack from './TakeBack.svelte';
	import { agentSeatFeed } from './context';

	/** `live`: a run is live, so the hand-off dialog leaves the rest of the screen (Abort) usable. */
	let { connected, live = false }: { connected: boolean; live?: boolean } = $props();

	const feed = agentSeatFeed();
	let handing = $state(false);

	/** How often the open dialog reads which agents are connected, ms. */
	const CLIENTS_MS = 2000;
	$effect(() => {
		if (!handing || !connected || !feed) return;
		void feed.readClients();
		const timer = setInterval(() => void feed.readClients(), CLIENTS_MS);
		return () => clearInterval(timer);
	});
	const refusal = $derived(feed?.refusal && feed.refusal.verb === 'Hand Off' ? `${feed.refusal.title}: ${feed.refusal.message}` : null);
	const takeRefusal = $derived(feed?.refusal && feed.refusal.verb === 'Take Back' && !feed.takingBack ? `${feed.refusal.title}: ${feed.refusal.message}` : null);
</script>

{#if feed}
	<AgentGate seat={feed.shownSeat}>
		<span class="seatctl" data-agent="seat-controls">
			<SeatChip seat={feed.shownSeat} holder={feed.holder} />
			<TakeBack seat={feed.shownSeat} holder={feed.holder} {connected} busy={feed.takingBack} ontakeback={() => void feed.takeBack()} />
			{#if feed.role === 'controller' && feed.holder?.kind !== 'agent'}
				<button class="btn ghost sm" data-agent="hand-off-open" disabled={!connected} title="Hand the seat to an agent client at a level and scope you choose." onclick={() => (handing = true)}>Hand Off</button>
			{/if}
			{#if takeRefusal}<span class="err" role="alert" title={takeRefusal}>{takeRefusal}</span>{/if}
		</span>
		<HandOffDialog seat={feed.shownSeat} bind:open={handing} modal={!live} clients={feed.clients} busy={feed.busy !== null} {refusal} onsend={(p) => feed.handOff(p)} />
	</AgentGate>
{/if}

<style>
	/* One width whatever it holds: Abort, beside it, never moves as the seat changes hands. */
	.seatctl {
		display: inline-flex;
		align-items: center;
		gap: var(--sp-2);
		flex: none;
		width: 21rem;
		max-width: 100%;
		min-width: 0;
		overflow: hidden;
	}

	.seatctl > :global(.chip) {
		flex: 1;
	}

	.err {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: var(--text-xs);
		color: var(--amber-1);
	}
</style>
