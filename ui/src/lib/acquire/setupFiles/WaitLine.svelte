<script lang="ts">
	/** Something the analysis service is still reading: what, for how long, and a way out of waiting for it. Said once it has taken a second. */
	import { onMount } from 'svelte';
	interface Props {
		what: string;
		onstop: () => void;
	}
	let { what, onstop }: Props = $props();
	let seconds = $state(0);
	/** The button that was pressed is gone while this is read: the keyboard goes to what can be pressed. */
	const takesFocus = (node: HTMLElement) => {
		if (!document.activeElement || document.activeElement.matches('body, :disabled')) node.focus();
	};
	onMount(() => {
		const from = Date.now();
		const t = setInterval(() => (seconds = Math.round((Date.now() - from) / 1000)), 250);
		return () => clearInterval(t);
	});
</script>

<p class="aq-small wait" data-testid="setup-seed-wait">
	<span role="status">{what}</span>{#if seconds >= 1}<span class="for">, {seconds} s so far</span>
		<button class="btn sm" data-testid="setup-seed-stop" use:takesFocus onclick={onstop}>Cancel</button>{/if}
</p>

<style>
	.wait {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		row-gap: 4px;
		margin: 0;
	}
	.for {
		font-variant-numeric: tabular-nums;
		margin-right: 8px;
	}
</style>
