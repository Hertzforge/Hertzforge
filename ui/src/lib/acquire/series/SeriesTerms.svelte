<script lang="ts">
	/** The terms of a series in the words that are signed: the control service's, shown as they are. */
	import type { SeriesTerm } from '$lib/protocol/series';
	import { plainWords, STEP_MEANS, TERM_WORDS, termValue } from './seriesWords';

	interface Props {
		terms: SeriesTerm[];
	}
	let { terms }: Props = $props();
</script>

<dl data-testid="series-terms">
	{#each terms as t (`${t.term}.${t.test}`)}
		<dt>{t.test ? `${t.test}: ${TERM_WORDS[t.term].toLowerCase()}` : TERM_WORDS[t.term]} <span class="value">{termValue(t)}</span></dt>
		<dd>{plainWords(t.words)}</dd>
	{/each}
</dl>
{#if terms.some((t) => t.term !== 'start_mode' && /in Step/.test(t.words))}<p class="means">{STEP_MEANS}</p>{/if}

<style>
	dl {
		margin: 0;
	}

	dt {
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.value {
		margin-left: 4px;
		padding: 0 6px;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		border: 1px solid var(--line-2);
		border-radius: 10px;
	}

	dd {
		margin: 2px 0 var(--sp-3);
		font-size: var(--text-xs);
		color: var(--text-2);
		max-width: 90ch;
	}

	.means {
		margin: 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}
</style>
