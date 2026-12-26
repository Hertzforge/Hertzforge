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

<div class="aq-seg sm" role="radiogroup" aria-label="{label} scale">
	<span class="lbl">{label}</span>
	<button type="button" role="radio" aria-checked={!log} data-testid="{testid}-linear" title="Linear {axis} axis{key ? ` (${key})` : ''}" onclick={() => onpick(false)}>Lin</button>
	<button type="button" role="radio" aria-checked={log} data-testid="{testid}-log" title="Log {axis} axis{key ? ` (${key})` : ''}" onclick={() => onpick(true)}>Log</button>
</div>
