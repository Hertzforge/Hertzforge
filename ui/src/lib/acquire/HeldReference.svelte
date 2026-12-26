<script lang="ts">
	/**
	 * A reference that came with a setup or a seed, when the draft's controls are no longer the ones
	 * it was given for: each control it is for beside the one it would go to, and the operator's word
	 * to keep it for them.
	 */
	import { untiedWords } from './controlTie';

	interface Props {
		was: string[];
		now: string[];
		locked: boolean;
		onkeep: () => void;
	}
	let { was, now, locked, onkeep }: Props = $props();
</script>

<div class="untied" role="alert" data-testid="reference-untied">
	<p>{untiedWords(was, now)}</p>
	{#if was.length === now.length}
		<table class="num">
			<thead><tr><th scope="col">Row and Column</th><th scope="col">Given For</th><th scope="col">Would Go To</th></tr></thead>
			<tbody>{#each was as w, i (i)}<tr><td>{i + 1}</td><td>{w}</td><td>{now[i]}{w === now[i] ? '' : ' (another)'}</td></tr>{/each}</tbody>
		</table>
		<button class="btn sm" disabled={locked} onclick={onkeep} data-testid="reference-keep">Keep It for These Controls</button>
	{/if}
</div>

<style>
	.untied {
		border-left: 4px double var(--border, #888);
		padding: 6px 8px;
		overflow-wrap: anywhere;
	}
	.untied p {
		margin: 0 0 6px;
	}
	.untied table {
		margin-bottom: 6px;
		font-size: var(--text-xs);
	}
	.untied th,
	.untied td {
		text-align: left;
		padding: 2px 12px 2px 0;
	}
</style>
