<script lang="ts">
	/**
	 * The stored model in the Run card: which one, the mode in force, its last verdict, and what the
	 * run waits for. The check's own page comes over the plots while the run holds for it, and can be
	 * opened again from here; so can the form that stores a finished run's identification.
	 */
	import { formatDb } from '$lib/viz/format';
	import ModelBeside from './ModelBeside.svelte';
	import ModelMark from './ModelMark.svelte';
	import { MODE_WORDS, VERDICT_WORDS, deciding, lastReading, modelName, sentence, shortWords } from './model';
	import type { StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
		/** A window on another monitor: what is there, with nothing to press. */
		compact?: boolean;
	}
	let { model, compact = false }: Props = $props();

	const m = $derived(model.model);
	const check = $derived(lastReading(m));
	const at = $derived(check ? deciding(check) : null);
	const ended = $derived(model.status?.state === 'finished');
	const forReason = $derived(m?.waiting === 'acknowledge' || m?.waiting === 'identify');
	/** Held for a person, not the routine check every run from a model waits for. */
	const forPerson = $derived(model.holding && forReason);
	/** The run went on with the model: one stopped at its check never did. */
	const used = $derived(!!m && !m.hold && m.checks.length > 0);
	const verdict = $derived(check ? VERDICT_WORDS[check.verdict] : null);
	const canStore = $derived(model.nothingToStore === null && model.host.isController);
</script>

{#if !compact}<ModelBeside {model} />{/if}
{#if m}
	<section class="held" class:waits={model.holding} class:person={forPerson} aria-label="Stored model" data-testid="model-run" data-held={m.held}>
		<h3>{forPerson ? 'Holding for a Person' : model.holding ? 'Holding for Its Check' : model.playing || m.playing ? 'Checking the Stored Model' : m.held ? (ended && !used ? 'Stored Model Not Used' : 'Stored Model Held') : 'Compared With a Stored Model'}</h3>
		{#if model.holding}<p role="status" data-testid="model-run-waits">{model.holdWhy}</p>{/if}
		<p>{modelName(m)}</p>
		{#if !compact && !model.holding && !model.playing}
			<p class="more">{m.held && ended && !used ? `The run ended before it used the model.${m.hold ? ' The hold stays open for the next run.' : ''}` : m.held ? `The run ${ended ? 'used' : 'uses'} the stored FRF, unchanged throughout.` : `The run ${ended ? 'used' : 'uses'} its own identification and nothing of the model.`}</p>
		{/if}
		<dl>
			<div><dt>Mode</dt><dd>{MODE_WORDS[m.mode_in_force].label}{m.mode_in_force !== m.mode ? `, asked for ${MODE_WORDS[m.mode].label}` : ''}</dd></div>
			<div><dt>Last check</dt><dd data-testid="model-run-verdict">{#if model.playing}Playing{:else if check && verdict}<ModelMark mark={verdict.mark} word={verdict.word} />{#if at}<span class="num">{shortWords(at)}</span>{/if}{:else}None yet{/if}</dd></div>
			{#each m.start_checks as x, i (i)}
				<div><dt>At {formatDb(x.level_db)}</dt><dd>{x.passed ? 'As predicted' : 'Not as predicted'}, {(x.lines_out * 100).toFixed(1)}% of lines out</dd></div>
			{/each}
		</dl>
		{#if m.mode_reason}<p class="more">{sentence(m.mode_reason)}</p>{/if}
		{#if !compact && model.page !== 'check'}<div><button class="btn sm" onclick={() => model.show('check')} data-testid="model-show-check">Show the Check</button></div>{/if}
	</section>
{/if}
{#if canStore && !compact && model.page !== 'store'}
	<div><button class="btn sm" onclick={() => model.show('store')} data-testid="model-show-store">{model.storedHere ? 'Stored as a Model' : 'Store as a Model'}</button></div>
{/if}

<style>
	.held {
		display: flex;
		flex-direction: column;
		gap: 4px;
		padding: var(--sp-2);
		font-size: var(--text-xs);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.held.waits {
		border: 2px solid var(--blue-2);
	}

	.held.waits.person {
		background: var(--amber-weak);
		border-color: var(--amber-2);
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
