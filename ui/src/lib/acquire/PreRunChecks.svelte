<script lang="ts">
	/**
	 * The pre-run checks under a review hold: a heading that counts the warnings, then each
	 * check's sentence, warnings first. Nothing here stops the run; the hold's Proceed is the
	 * only verb. Draws nothing while there are no checks.
	 */
	import type { FeasibilityVerdict } from '$lib/protocol/types';
	import { checksHeading, checksOf, ordered } from './prerunChecks';

	let { feasibility }: { feasibility: FeasibilityVerdict | null | undefined } = $props();

	const checks = $derived(checksOf(feasibility));
	const shown = $derived(ordered(checks));
</script>

{#if checks.length > 0}
	<div class="checks" data-testid="prerun-checks">
		<p class="title">{checksHeading(checks)}</p>
		<ul>
			{#each shown as c, i (i)}
				<li class={c.severity} data-code={c.code} data-severity={c.severity}>
					<span class="sev">{c.severity === 'warning' ? 'Warning' : 'Info'}</span>
					<span class="text">{c.message}</span>
				</li>
			{/each}
		</ul>
	</div>
{/if}

<style>
	.checks {
		margin-top: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-1);
	}

	.title {
		font-weight: 600;
	}

	ul {
		margin: 2px 0 0;
		padding: 0;
		list-style: none;
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	li {
		display: flex;
		gap: 6px;
		align-items: baseline;
	}

	.sev {
		flex: none;
		padding: 0 4px;
		border-radius: var(--radius-sm);
		color: var(--text-2);
		border: 1px solid var(--line-2);
	}

	li.warning .sev {
		color: var(--amber-1);
		background: var(--amber-weak);
		border-color: var(--amber-2);
	}

	.text {
		color: var(--text-2);
	}

	li.warning .text {
		color: var(--text-1);
	}
</style>
