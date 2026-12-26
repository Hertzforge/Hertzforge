<script lang="ts">
	/** An axis's scale, Lin or Log, the axis named beside it: the same control on every plot. */
	interface Props {
		/** The axis. */
		label: string;
		log: boolean;
		onpick: (log: boolean) => void;
		/** The test ids' head: `spectrum-x` gives `spectrum-x-linear` and `spectrum-x-log`. */
		testid: string;
		/** The key that turns one into the other, where the plot has one. */
		key?: string | null;
	}
	let { label, log, onpick, testid, key = null }: Props = $props();
	const axis = $derived(label.toLowerCase());
</script>

<div class="seg" role="radiogroup" aria-label="{label} scale">
	<span class="lbl">{label}</span>
	<button type="button" role="radio" aria-checked={!log} class:on={!log} data-testid="{testid}-linear" title="Linear {axis} axis{key ? ` (${key})` : ''}" onclick={() => onpick(false)}>Lin</button>
	<button type="button" role="radio" aria-checked={log} class:on={log} data-testid="{testid}-log" title="Log {axis} axis{key ? ` (${key})` : ''}" onclick={() => onpick(true)}>Log</button>
</div>

<style>
	.seg {
		display: inline-flex;
		flex: none;
		align-items: center;
		padding: 2px;
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.seg .lbl {
		padding: 0 var(--sp-2) 0 var(--sp-1);
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.seg button {
		height: 20px;
		padding: 0 var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
		background: transparent;
		border: 0;
		border-radius: 4px;
	}

	.seg button.on {
		color: var(--text-1);
		background: var(--bg-4);
		box-shadow: inset 0 0 0 1px var(--line-3);
	}
</style>
