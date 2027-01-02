<script lang="ts">
	/**
	 * The setup's summary at the right of every test's setup, whichever section is open. It folds
	 * itself while the room is too narrow for the channel table beside it, and its strip then says
	 * how many things stand before a run.
	 */
	import { untrack, type Snippet } from 'svelte';
	import { counted } from '$lib/viz/format';
	import Pane from '$lib/shell/pane/Pane.svelte';
	import { panes } from '$lib/shell/pane/panes.svelte';

	interface Props {
		/** The width the section and this pane share. */
		room: number;
		/** How many things stand before a run. */
		stand: number;
		children: Snippet;
	}
	let { room, stand, children }: Props = $props();

	/** The width a section and an open summary need: under it the channel table's last columns are out of sight. */
	const NEEDS = 1345;
	const narrow = $derived(room > 0 && room < NEEDS);
	$effect(() => {
		const on = narrow;
		untrack(() => panes.tuck('summary', 'narrow', on));
		return () => untrack(() => panes.tuck('summary', 'narrow', false));
	});
</script>

<Pane id="summary" label="Setup summary" mark={stand ? { text: String(stand), words: `${counted(stand, 'thing')} before a run` } : null}>
	<div class="summed">{@render children()}</div>
</Pane>

<style>
	.summed {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		padding: var(--sp-1) var(--sp-4) var(--sp-4);
	}
</style>
