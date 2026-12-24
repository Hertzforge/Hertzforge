<script lang="ts">
	/**
	 * The series is stopped for a person: the rule that stopped it, what was measured or found, and
	 * the releases that rule allows and no others, the most cautious first, each with what it will
	 * do. None is chosen until the person chooses one. An agent's proposals stand under the reasons,
	 * marked as an agent's, for the person to take or put aside.
	 */
	import type { SeriesStatus, SeriesStop } from '$lib/protocol/series';
	import type { SeriesStore } from './seriesStore.svelte';
	import { sentence } from '../mimo/mimoModel';
	import OperatorField from './OperatorField.svelte';
	import SeriesFound from './SeriesFound.svelte';
	import SeriesMark from './SeriesMark.svelte';
	import SeriesProposals from './SeriesProposals.svelte';
	import UntouchedField from './UntouchedField.svelte';
	import { afterRestart, hasFound, nameWanting, releaseWords, RULE_WORDS, stepTitle, untouchedMeans } from './seriesWords';

	interface Props {
		series: SeriesStore;
		status: SeriesStatus;
		stop: SeriesStop;
	}
	let { series, status, stop }: Props = $props();

	const step = $derived(status.steps[stop.step]);
	const restarted = $derived(afterRestart(stop.why));
	// svelte-ignore state_referenced_locally (the panel is made anew for each stop)
	const draft = series.draftFor(`${status.folder}/${status.stops}/${stop.step}/${stop.rule}`);
	const choice = $derived(draft.choice);
	/** A choice made by hand lets the proposal being taken go. */
	const taken = $derived(stop.proposals.find((p) => p.seq === draft.taking) ?? null);
	const need = $derived(choice !== null && choice !== 'resume');
	const why = $derived(
		series.whyNot ??
			(choice === null
				? 'Choose what to do.'
				: need && !draft.reason.trim()
					? 'Give the reason: it is kept in the record.'
					: need && nameWanting(series.operator)
						? nameWanting(series.operator)
						: draft.untouched !== null && !draft.untouched.trim()
							? 'Say how you know nobody has touched the setup, or turn that statement off.'
							: null)
	);

	async function release() {
		if (why || choice === null) return;
		await series.release(choice, draft.reason, choice === 'end' ? null : draft.untouched, taken?.seq ?? null);
	}
</script>

<section class="aq-panel stop" aria-labelledby="st-title" data-testid="series-stop" data-rule={stop.rule} data-restart={restarted}>
	<div class="aq-head">
		<SeriesMark mark="stopped" />
		<h2 id="st-title">{restarted ? 'Stopped: the Control Service Restarted' : `Stopped: ${RULE_WORDS[stop.rule]}`}</h2>
		<span class="aq-sub">Rule <code data-testid="stop-rule">{stop.rule}</code></span>
	</div>
	<p class="where">At step {stop.step + 1}, {step ? stepTitle(step) : ''}{stop.test ? `, test ${stop.test}` : ''}. {restarted ? 'Nothing was carried on by itself: a series read back after a restart waits for a person.' : 'It waits for a person, and no further step begins until one releases it.'}</p>
	<ul class="why" data-testid="stop-why">{#each stop.why as w, i (i)}<li>{sentence(w)}</li>{/each}</ul>
	{#if hasFound(stop.saw)}
		<h3>What Was Found</h3>
		<SeriesFound saw={stop.saw} />
	{/if}

	<SeriesProposals {series} {stop} step={step?.step ?? 'run'} taking={taken?.seq ?? null} ontake={(p) => { draft.choice = p.choice; draft.taking = p.seq; }} />

	<h3 id="st-do">What May Be Done</h3>
	<p class="aq-small order">The most cautious first. Nothing is chosen for you.</p>
	<div class="choices" role="radiogroup" aria-labelledby="st-do">
		{#each stop.choices as c (c)}
			{@const w = releaseWords(c, stop.rule, step?.step ?? 'run')}
			<label class:on={choice === c} data-testid="release-{c}">
				<input type="radio" name="release" value={c} bind:group={draft.choice} onchange={() => (draft.taking = null)} />
				<span><strong>{w.label}</strong><small>{w.does}</small></span>
			</label>
		{/each}
	</div>
	<label class="lbl" for="st-reason">Reason{choice === 'resume' ? ', if you want one kept' : ''}</label>
	<textarea id="st-reason" class="field" rows="2" bind:value={draft.reason} data-testid="release-reason" placeholder="In your own words. It is kept in the record as written."></textarea>
	<OperatorField {series} id="release" optional={choice === 'resume'} />
	{#if choice !== null && choice !== 'end'}<UntouchedField bind:value={draft.untouched} id="release" means={untouchedMeans(status.given?.terms ?? [])} />{/if}
	<div class="aq-actions">
		<button class="btn primary" class:off={!!why} aria-disabled={!!why} aria-describedby="st-why" data-testid="release-act" onclick={release}>{choice === null ? 'Release the Stop' : releaseWords(choice, stop.rule, step?.step ?? 'run').label}</button>
		<span id="st-why" class="aq-small" data-testid="release-why" aria-live="polite">{why ?? `Released as ${series.operator.trim() || 'the person in control'}${taken ? `, taking the proposal of ${taken.by}` : ''}.`}</span>
	</div>
	<p class="aq-small agent">Only a person releases a stop: an agent is refused (person_only).</p>
</section>

<style>
	.stop {
		border: 1.5px solid var(--amber-2);
	}

	code {
		font-family: var(--font-mono);
	}

	.where {
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.why {
		margin: var(--sp-2) 0 0;
		padding-left: var(--sp-4);
		font-size: var(--text-sm);
		font-weight: var(--weight-medium);
		color: var(--text-1);
	}

	h3 {
		margin: var(--sp-4) 0 var(--sp-2);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.choices {
		display: grid;
		gap: 4px;
	}

	.choices label {
		display: flex;
		align-items: flex-start;
		gap: var(--sp-2);
		padding: 7px 10px;
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
		cursor: pointer;
	}

	.choices label.on {
		border-color: var(--blue-2);
		background: var(--blue-weak);
	}

	.choices input {
		margin-top: 3px;
	}

	.choices strong {
		display: block;
		font-size: var(--text-sm);
	}

	.choices small {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.lbl {
		display: block;
		margin: var(--sp-3) 0 4px;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	textarea {
		width: 100%;
		height: auto;
		padding: 8px;
		resize: vertical;
	}

	.aq-actions {
		margin-top: var(--sp-3);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.order {
		margin: 0 0 var(--sp-2);
		color: var(--text-2);
	}

	.agent {
		margin-top: var(--sp-2);
		color: var(--text-2);
	}
</style>
