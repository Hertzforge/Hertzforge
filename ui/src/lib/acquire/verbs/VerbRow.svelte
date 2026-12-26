<script lang="ts">
	/**
	 * A test type's own verbs, beside the shared ones in the Run card: `VerbButton`s and a
	 * `LevelMoves` in a row that wraps, and under them why the verb pointed at cannot run. Every
	 * test type draws its verbs with these, so one act looks and answers the same in each.
	 */
	import type { Snippet } from 'svelte';
	import { provideVerbHint, VerbHint } from './verbHint.svelte';

	interface Props {
		/** What the group is, for a screen reader. */
		label: string;
		testid: string;
		/** A word before the verbs, when they belong to one mode of the run. */
		eyebrow?: string | null;
		children: Snippet;
	}
	let { label, testid, eyebrow = null, children }: Props = $props();

	const hint = provideVerbHint(new VerbHint());
</script>

<div class="verbrow" role="group" aria-label={label} data-testid={testid}>
	{#if eyebrow}<span class="eyebrow">{eyebrow}</span>{/if}
	{@render children()}
	{#if hint.words}<span class="hint" aria-live="polite" data-testid="verb-hint">{hint.words}</span>{/if}
</div>

<style>
	.verbrow {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
	}

	.hint {
		flex-basis: 100%;
		font-size: var(--text-xs);
		color: var(--text-2);
	}
</style>
