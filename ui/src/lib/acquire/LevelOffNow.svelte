<script lang="ts">
	/** During a run, that the level it is at has its alarms or aborts on the control off. Nothing otherwise. */
	import { offNow, offWords, STILL_ON } from './levelsOff';
	import type { RunHead } from './actions';

	interface Props {
		run: RunHead | null;
		/** The level the drive is at now, where it is known. */
		level_db?: number | null;
	}
	let { run, level_db = null }: Props = $props();

	const words = $derived(run?.state === 'running' ? offWords(offNow(run, level_db ?? run.level_db)) : null);
</script>

{#if words}
	<p class="now" title={STILL_ON} role="status" data-testid="level-off-now">
		<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><path d="M7 1.8l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /><path d="M7 5.4v3M7 10v.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /></svg>
		{words} at this level
	</p>
{/if}

<style>
	.now {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		width: fit-content;
		margin: 0;
		padding: 2px 8px;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		color: var(--text-1);
		background: var(--above-stripes);
		border: 1px solid var(--above-1);
		border-radius: 3px;
	}
</style>
