<script lang="ts">
	/**
	 * Holds an error to the pane it happened in: one that throws while it is drawn is replaced by a
	 * line saying so, and everything around it goes on. It is drawn again when what it draws
	 * changes, or when asked to.
	 */
	import { untrack, type Snippet } from 'svelte';

	interface Props {
		/** What the pane draws: a new value of it clears a failure. */
		of?: unknown;
		children: Snippet;
	}
	let { of, children }: Props = $props();

	let again: (() => void) | null = null;
	$effect(() => {
		void of;
		untrack(() => {
			const retry = again;
			again = null;
			retry?.();
		});
	});
</script>

<svelte:boundary
	onerror={(error, reset) => {
		console.error(error);
		again = reset;
	}}
>
	{@render children()}
	{#snippet failed(_error, reset)}
		<p class="failed" role="alert" data-testid="pane-failed">
			This part could not be drawn. The project is not changed by it, and the rest of the window still works.
			<button class="btn sm" type="button" onclick={reset}>Try again</button>
		</p>
	{/snippet}
</svelte:boundary>

<style>
	.failed {
		padding: var(--sp-3);
		color: var(--amber-2);
		background: var(--amber-weak);
		border-left: 2px solid var(--amber-2);
		border-radius: var(--radius-sm);
		font-size: var(--text-xs);
	}
</style>
