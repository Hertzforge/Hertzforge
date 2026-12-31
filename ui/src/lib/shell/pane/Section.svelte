<script lang="ts">
	/**
	 * A part of a form or a notice that is closed until it is wanted: the browser's own triangle, and a
	 * summary that names what is inside. It opens itself, and stays open, while something in it needs
	 * attention.
	 */
	import type { Snippet } from 'svelte';

	interface Props {
		summary: string;
		open?: boolean;
		/** Something inside needs attention. */
		needed?: boolean;
		testid?: string;
		children: Snippet;
	}
	let { summary, open = $bindable(false), needed = false, testid, children }: Props = $props();

	function ontoggle(e: Event) {
		const box = e.currentTarget as HTMLDetailsElement;
		if (needed) box.open = true;
		open = box.open;
	}
</script>

<details open={open || needed} {ontoggle} data-testid={testid}>
	<summary>{summary}</summary>
	{@render children()}
</details>

<style>
	summary {
		width: fit-content;
		padding: 2px 0;
		font-size: var(--text-sm);
		color: var(--text-2);
		cursor: pointer;
	}

	summary:hover {
		color: var(--text-1);
	}
</style>
