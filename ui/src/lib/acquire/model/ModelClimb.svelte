<script lang="ts">
	/**
	 * What the climb that made a model met, wherever the model is about to be used: the levels where
	 * the response jumped, and a closing survey that did not read unchanged. In the words of the
	 * model's own page. Nothing is shown for a clean climb, or a model no climb made.
	 */
	import type { ModelClimb } from '$lib/protocol/mimo';
	import { askedWords } from '$lib/model/modelWords';
	import FinderMark from '../modelfinder/FinderMark.svelte';
	import ModelMark from './ModelMark.svelte';
	import { ABRUPT_WORDS, CLOSING_SAID, jumpedTitle } from './model';

	interface Props {
		climb: ModelClimb | null | undefined;
		testid: string;
	}
	let { climb, testid }: Props = $props();
	const abrupt = $derived(climb?.abrupt ?? []);
	const closing = $derived(climb?.closing && climb.closing.state !== 'unchanged' ? climb.closing : null);
</script>

{#if abrupt.length}
	<div class="aq-notice warn aq-small" data-testid="{testid}-jumped" data-levels={abrupt.length}>
		<div>
			<ModelMark mark="fail" word={jumpedTitle(abrupt.length)} />
			<p>{ABRUPT_WORDS}</p>
			<ul>{#each abrupt as b, i (i)}<li>{b.level === null ? 'A burst no level holds' : `Level ${b.level}`}, {askedWords(b)}: {b.reasons.length ? b.reasons.join(' ') : 'the step was abrupt.'}</li>{/each}</ul>
		</div>
	</div>
{/if}
{#if closing}
	{@const said = CLOSING_SAID[closing.state]}
	<div class="aq-notice warn aq-small" data-testid="{testid}-closing" data-state={closing.state}>
		<div>
			<p class="of">The closing survey, when the model was stored</p>
			<FinderMark mark={closing.state === 'different' && closing.changed ? 'fail' : said.mark} word={said.word} />
			<p>{said.message}</p>
		</div>
	</div>
{/if}

<style>
	p,
	ul {
		margin: 2px 0 0;
	}

	ul {
		padding-left: var(--sp-4);
	}

	.of {
		margin: 0;
		color: var(--text-2);
	}
</style>
