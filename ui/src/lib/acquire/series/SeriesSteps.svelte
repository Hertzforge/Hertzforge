<script lang="ts">
	/**
	 * The series in order: what comes before the tests, then each test with its check before, its run
	 * and its check after. Each step says its state in a word and a shape, what it came to in the
	 * service's words, and who acts in it.
	 */
	import type { SeriesStatus, SeriesStep } from '$lib/protocol/series';
	import { sentence } from '../mimo/mimoModel';
	import SeriesMark from './SeriesMark.svelte';
	import { BY_WORDS, stepMark, STEP_STATE_WORDS, stepTitle, termValue } from './seriesWords';

	interface Props {
		status: SeriesStatus;
	}
	let { status }: Props = $props();

	const TEST_STEPS: readonly SeriesStep['step'][] = ['check_before', 'run', 'check_after'];
	const before = $derived(status.steps.filter((s) => !TEST_STEPS.includes(s.step)));
	const tests = $derived.by(() => {
		const names = [...new Set(status.steps.filter((s) => s.step === 'run').map((s) => s.test ?? ''))];
		return names.map((name) => ({ name, start: status.given?.terms.find((t) => t.term === 'start_mode' && t.test === name) ?? null, steps: status.steps.filter((s) => s.test === name && TEST_STEPS.includes(s.step)) }));
	});
</script>

{#snippet rows(steps: SeriesStep[])}
	<ol>
		{#each steps as s (s.index)}
			{@const mark = stepMark(s, status.state)}
			<li class={mark} data-testid="series-step-{s.index}" data-step={s.step} data-state={mark} aria-current={status.step === s.index ? 'step' : undefined}>
				<SeriesMark {mark} n={s.index + 1} />
				<div class="what">
					<p class="line"><span class="name">{stepTitle(s)}</span> <span class="state">{STEP_STATE_WORDS[mark]}</span></p>
					{#if s.detail && mark !== 'pending'}<p class="detail">{sentence(s.detail)}</p>{/if}
				</div>
				<span class="by" title={BY_WORDS[s.by].title}>{BY_WORDS[s.by].word}</span>
			</li>
		{/each}
	</ol>
{/snippet}

<section class="aq-panel steps" aria-labelledby="ss-title" data-testid="series-steps">
	<div class="aq-head">
		<h2 id="ss-title">Steps</h2>
		<span class="aq-sub">Who acts is at the right</span>
	</div>
	<h3>Before the Tests</h3>
	{@render rows(before)}
	{#each tests as t, i (t.name)}
		<h3 data-testid="series-test-{i}">Test {i + 1}: {t.name}{#if t.start}<span class="start" title={t.start.words}>signed to start: {termValue(t.start)}</span>{/if}</h3>
		{@render rows(t.steps)}
	{/each}
</section>

<style>
	h3 {
		display: flex;
		align-items: baseline;
		flex-wrap: wrap;
		gap: 2px var(--sp-2);
		margin: var(--sp-3) 0 4px;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.start {
		font-size: var(--text-xs);
		font-weight: var(--weight-normal, 400);
		color: var(--text-3);
	}

	ol {
		margin: 0;
		padding: 0;
		list-style: none;
	}

	li {
		display: grid;
		grid-template-columns: auto minmax(0, 1fr) auto;
		align-items: start;
		gap: var(--sp-2);
		padding: 6px var(--sp-2);
		border: 1px solid transparent;
		border-top-color: var(--line-1);
	}

	li.running,
	li.sign,
	li.stopped {
		border-color: var(--blue-line);
		background: var(--blue-weak);
		border-radius: var(--radius-md);
	}

	li.stopped {
		border-color: var(--amber-line);
		background: var(--amber-weak);
	}

	.line {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 0 var(--sp-2);
		font-size: var(--text-sm);
	}

	.name {
		font-weight: var(--weight-medium);
		color: var(--text-1);
	}

	li.left_out .name {
		text-decoration: line-through;
	}

	.state {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	li.stopped .state,
	li.running .state,
	li.sign .state {
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.detail {
		font-size: var(--text-xs);
		color: var(--text-2);
		overflow-wrap: anywhere;
	}

	.by {
		padding: 1px 6px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.04em;
		text-transform: uppercase;
		color: var(--text-2);
		border: 1px solid var(--line-2);
		border-radius: 10px;
	}
</style>
