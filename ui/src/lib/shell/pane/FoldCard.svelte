<script lang="ts">
	/**
	 * A card that folds to its title: the arrow before the title, down when it is open, and the whole
	 * title the button. Used for the cards inside a pane and for a result pane; what remembers it is
	 * the caller's.
	 */
	import type { Snippet } from 'svelte';
	import Arrow from './Arrow.svelte';

	interface Props {
		title: string;
		open: boolean;
		ontoggle: () => void;
		testid?: string;
		/** The title read whole where it is cut short. */
		hint?: string;
		/** The title's heading level. */
		level?: 3 | 4;
	}
	let { title, open, ontoggle, testid, hint, level = 3 }: Props = $props();
</script>

<button type="button" class="foldhead" aria-expanded={open} data-testid={testid} title="{open ? 'Fold' : 'Open'} {hint ?? title}" onclick={ontoggle}>
	<Arrow to={open ? 'down' : 'right'} size={10} />
	<svelte:element this={`h${level}`} class="title">{title}</svelte:element>
</button>

<style>
	.foldhead {
		display: flex;
		flex: 1;
		align-items: center;
		gap: 6px;
		min-width: 0;
		min-height: 28px;
		padding: 0 6px 0 8px;
		color: var(--text-3);
		background: transparent;
		border: 0;
		border-radius: var(--radius-md);
		cursor: pointer;
	}

	.foldhead:hover {
		color: var(--text-1);
	}

	.foldhead :global(svg) {
		flex: none;
	}

	.title {
		margin: 0;
		overflow: hidden;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		color: var(--text-2);
		text-overflow: ellipsis;
		white-space: nowrap;
	}
</style>
