<script lang="ts">
	/** A table that scrolls sideways where the room is too narrow for it, and says that it does: a column out of sight is otherwise not known to be there. */
	import type { Snippet } from 'svelte';

	interface Props {
		label: string;
		onkeydown?: (e: KeyboardEvent) => void;
		children: Snippet;
	}
	let { label, onkeydown, children }: Props = $props();

	let box = $state<HTMLElement | null>(null);
	let over = $state(false);
	$effect(() => {
		const el = box;
		if (!el || typeof ResizeObserver === 'undefined') return;
		const watch = new ResizeObserver(() => (over = el.scrollWidth > el.clientWidth + 1));
		watch.observe(el);
		for (const each of el.children) watch.observe(each);
		return () => watch.disconnect();
	});
</script>

{#if over}<p class="aq-small more" data-testid="more-across">This table is wider than its room. Scroll it sideways for its last columns.</p>{/if}
<!-- svelte-ignore a11y_no_noninteractive_element_interactions (keys pressed in the table's own controls) -->
<div class="aq-scroll" role="group" aria-label={label} {onkeydown} bind:this={box}>
	{@render children()}
</div>

<style>
	.more {
		margin: 0 0 var(--sp-1);
		color: var(--text-2);
	}
</style>
