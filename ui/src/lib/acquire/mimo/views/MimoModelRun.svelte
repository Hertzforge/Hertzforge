<script lang="ts">
	/** The stored model a run holds, beside its level: which one, the mode in force, and its checks. */
	import type { MimoModelStatus } from '$lib/protocol/mimo';
	import { formatDb } from '$lib/viz/format';
	import MimoModelMark from '../MimoModelMark.svelte';
	import { MODE_WORDS, VERDICT_WORDS, change, lastCheck, modelName, sentence } from '../mimoModel';

	interface Props {
		model: MimoModelStatus;
		compact?: boolean;
	}
	let { model, compact = false }: Props = $props();

	const check = $derived(lastCheck(model));
	const verdict = $derived(check ? VERDICT_WORDS[check.verdict] : null);
</script>

<section class="held" aria-label="Stored model" data-testid="mimo-model-run" data-held={model.held}>
	<h3>{model.held ? 'Stored Model Held' : 'Compared With a Stored Model'}</h3>
	<p>{modelName(model)}</p>
	{#if !compact}
		<p class="more">{model.held ? 'The run uses the stored FRF, unchanged throughout.' : "The run uses its own identification and nothing of the model."}</p>
	{/if}
	<dl>
		<div><dt>Mode</dt><dd>{MODE_WORDS[model.mode_in_force].label}{model.mode_in_force !== model.mode ? `, asked for ${MODE_WORDS[model.mode].label}` : ''}</dd></div>
		<div><dt>Last check</dt><dd data-testid="mimo-model-run-verdict">{#if check && verdict}<MimoModelMark mark={verdict.mark} word={verdict.word} />{#if check.reading}<span class="num">{change(check.reading.worst_third_octave.value)}</span>{/if}{:else}None yet{/if}</dd></div>
		{#each model.start_checks as x, i (i)}
			<div><dt>At {formatDb(x.level_db)}</dt><dd>{x.passed ? 'As predicted' : 'Not as predicted'}, {(x.lines_out * 100).toFixed(1)}% of lines out</dd></div>
		{/each}
	</dl>
	{#if model.mode_reason}<p class="more">{sentence(model.mode_reason)}</p>{/if}
</section>

<style>
	.held {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: var(--text-xs);
	}

	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	p,
	dl {
		margin: 0;
	}

	.more,
	dt {
		color: var(--text-2);
	}

	dl div {
		display: flex;
		justify-content: space-between;
		gap: var(--sp-2);
	}

	dd {
		display: inline-flex;
		gap: 6px;
		margin: 0;
		text-align: right;
	}
</style>
