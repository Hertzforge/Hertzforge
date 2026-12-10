<script lang="ts">
	/**
	 * The run screen's agent seat controls, in its header: the seat chip, Take Back while an agent
	 * holds the seat (beside Abort, which follows in the header), and Hand Off for the person who
	 * holds it. Reads the workspace's feed (`agentSeatFeed`); with none, or the seat off, nothing.
	 */
	import AgentGate from './AgentGate.svelte';
	import HandOffDialog from './HandOffDialog.svelte';
	import SeatChip from './SeatChip.svelte';
	import TakeBack from './TakeBack.svelte';
	import { agentSeatFeed } from './context';

	let { connected }: { connected: boolean } = $props();

	const feed = agentSeatFeed();
	let handing = $state(false);
	const refusal = $derived(feed?.refusal && feed.refusal.verb === 'Hand Off' ? `${feed.refusal.title}: ${feed.refusal.message}` : null);
	const takeRefusal = $derived(feed?.refusal && feed.refusal.verb === 'Take Back' && feed.busy === null ? `${feed.refusal.title}: ${feed.refusal.message}` : null);
</script>

{#if feed}
	<AgentGate seat={feed.seat}>
		<span class="seatctl" data-agent="seat-controls">
			<SeatChip seat={feed.seat} holder={feed.holder} />
			<TakeBack seat={feed.seat} holder={feed.holder} {connected} busy={feed.busy !== null} ontakeback={() => void feed.takeBack()} />
			{#if feed.role === 'controller' && feed.holder?.kind !== 'agent'}
				<button class="btn ghost sm" data-agent="hand-off-open" disabled={!connected} title="Hand the seat to an agent client at a level and scope you choose." onclick={() => (handing = true)}>Hand Off</button>
			{/if}
			{#if takeRefusal}<span class="err" role="alert">{takeRefusal}</span>{/if}
		</span>
		<HandOffDialog seat={feed.seat} bind:open={handing} clients={feed.clients} busy={feed.busy !== null} {refusal} onsend={(p) => feed.handOff(p)} />
	</AgentGate>
{/if}

<style>
	.seatctl {
		display: inline-flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
		min-width: 0;
	}

	.err {
		font-size: var(--text-xs);
		color: var(--amber-1);
	}
</style>
