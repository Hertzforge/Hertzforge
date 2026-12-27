<script lang="ts">
	/**
	 * The pre-run checks under a review hold: a heading that counts the warnings, then each
	 * check's sentence, warnings first. Nothing here stops the run; the hold's Proceed is the
	 * only verb. Draws nothing while there are no checks.
	 */
	import type { FeasibilityVerdict } from '$lib/protocol/types';
	import { checksHeading, checksOf, inShort, ordered } from './prerunChecks';

	interface Props {
		feasibility: FeasibilityVerdict | null | undefined;
		/** Where a drive over its limit is brought down in this test's setup, in words. */
		lower?: string;
	}
	let { feasibility, lower }: Props = $props();

	const checks = $derived(checksOf(feasibility));
	const shown = $derived(ordered(checks));
</script>

{#if checks.length > 0}
	<div class="checks" data-testid="prerun-checks">
		<p class="title">{checksHeading(checks)}</p>
		<ul>
			{#each shown as c, i (i)}
				{@const said = inShort(c.message)}
				<li class={c.severity} data-code={c.code} data-severity={c.severity}>
					<span class="sev">{c.severity === 'warning' ? 'Warning' : 'Info'}</span>
					<div class="text">{said.first}{#if said.rest}<details><summary>The rest</summary>{said.rest}</details>{/if}{#if lower && c.code === 'drive_headroom' && c.severity === 'warning'}<p data-testid="prerun-lower">{lower}</p>{/if}</div>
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

	/* the word over the sentence, which has the card's whole width: beside it a long one ran to a column of 17 lines */
	li {
		display: flex;
		flex-direction: column;
		gap: 2px;
		align-items: flex-start;
	}

	summary {
		cursor: pointer;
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
