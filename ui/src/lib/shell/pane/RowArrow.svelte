<script lang="ts">
	/** The one way a row of a table opens on more of itself: a small arrow, right while it is closed and down while it is open. */
	import type { Snippet } from 'svelte';
	import Arrow from './Arrow.svelte';

	interface Props {
		open: boolean;
		/** The row as its table counts it: "Open Row 3". */
		row: number | string;
		/** What it opens on, for a screen reader and the tooltip. */
		holds?: string;
		onclick: () => void;
		disabled?: boolean;
		testid?: string;
		/** Words that say something of the row, beside the arrow. */
		children?: Snippet;
	}
	let { open, row, holds, onclick, disabled = false, testid, children }: Props = $props();

	const words = $derived(`${open ? 'Close' : 'Open'} Row ${row}${holds ? `: ${holds}` : ''}`);
</script>

<button type="button" class="rowarrow" class:worded={!!children} aria-expanded={open} aria-label={words} title={words} {disabled} {onclick} data-testid={testid}>
	<Arrow to={open ? 'down' : 'right'} size={12} />{@render children?.()}
</button>

<style>
	.rowarrow {
		display: inline-flex;
		flex: none;
		gap: 4px;
		align-items: center;
		justify-content: center;
		min-width: 24px;
		height: 24px;
		padding: 0;
		font-size: var(--text-xs);
		color: var(--text-3);
		white-space: nowrap;
		background: transparent;
		border: 1px solid transparent;
		border-radius: var(--radius-sm);
	}

	.worded {
		padding: 0 6px 0 3px;
		color: var(--text-2);
	}

	.rowarrow:hover:not(:disabled) {
		color: var(--text-1);
		background: var(--bg-3);
		border-color: var(--line-2);
	}

	.rowarrow:disabled {
		opacity: 0.35;
	}
</style>
