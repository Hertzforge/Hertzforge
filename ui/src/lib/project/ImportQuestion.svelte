<script lang="ts">
	/**
	 * What an import asks before it reads a file (`project.import`'s `ask`): the service's question and
	 * one whole number, filled with the value that leaves the file as it is. The import button sends
	 * the import again with the number; Cancel skips the file. Where the service gives the answers
	 * there are, each is a button and there is no number to type.
	 */
	import { tick } from 'svelte';
	import type { ProjectState } from '$lib/app/state.svelte';
	import { refusal } from './FileBar.svelte';

	interface Props {
		project: ProjectState;
	}
	let { project }: Props = $props();

	const q = $derived(project.question);
	let typed = $state('');
	let shown: unknown = null;
	$effect.pre(() => {
		if (q && q !== shown) {
			shown = q;
			typed = String(q.typed ?? q.ask.value);
		}
	});
	const value = $derived(/^\s*\d+\s*$/.test(typed) ? Number(typed) : null);
	const words = $derived(q?.ask.kind === 'text');
	const usable = $derived(words || (value !== null && value > 0));

	function focusAndSelect(node: HTMLInputElement) {
		node.focus();
		node.select();
	}

	const choices = $derived(q?.ask.choices ?? []);
	/** One of the answers takes away what the project holds, so none is under the focus as it opens. */
	const focusOn = (node: HTMLElement) => node.focus();

	/** The question goes with its answer: the focus goes back to Import, where the file was named. */
	function answered(given: number | string | null) {
		project.answer(given);
		void tick().then(() => {
			if (!document.activeElement || document.activeElement === document.body) document.querySelector<HTMLElement>('[data-testid="project-import"]')?.focus();
		});
	}
	function submit(e: SubmitEvent) {
		e.preventDefault();
		if (choices.length) return;
		if (words) answered(typed.trim());
		else if (usable && value !== null) answered(value);
	}
</script>

{#if q}
	<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
	<form class="question" aria-labelledby="import-question-title" onsubmit={submit} onkeydown={(e) => e.key === 'Escape' && (e.stopPropagation(), answered(null))} data-testid="import-question">
		<h3 id="import-question-title" class="eyebrow">{q.ask.title}: {q.file}</h3>
		<p data-testid="import-question-text">{q.ask.question}</p>
		{#if choices.length}
			{#if q.ask.param === 'replaces'}<p><strong>Replacing cannot be undone.</strong></p>{/if}
			<div class="row">
				<button type="button" class="btn ghost sm" data-testid="import-question-cancel" use:focusOn onclick={() => answered(null)}>Cancel</button>
				{#each choices as each (each.value)}<button type="button" class="btn sm" data-testid="import-question-choice" onclick={() => answered(each.value)}>{each.label}</button>{/each}
			</div>
		{:else}
		<label>
			<span>{q.ask.label}</span>
			<input
				class="field mono"
				inputmode={words ? undefined : 'numeric'}
				placeholder={words && q.ask.value ? `${q.ask.value}, as before` : q.ask.example}
				data-testid="import-question-value"
				bind:value={typed}
				use:focusAndSelect
				aria-invalid={!usable || !!q.refused}
				aria-describedby={q.refused ? 'import-question-refused' : undefined}
			/>
		</label>
		{#if q.refused}<p class="why" role="alert" id="import-question-refused" data-testid="import-question-refused"><strong>Not imported.</strong> {refusal(q.refused)}</p>{/if}
		{#if !usable}<p class="why" data-testid="import-question-why">A node is a positive whole number.</p>{/if}
		<div class="row">
			<button type="button" class="btn ghost sm" data-testid="import-question-cancel" onclick={() => answered(null)}>Cancel</button>
			<button type="submit" class="btn primary sm" data-testid="import-question-answer" disabled={!usable}>{q.ask.answer}</button>
		</div>
		{/if}
	</form>
{/if}

<style>
	.question {
		margin: var(--sp-2) 0;
		padding: var(--sp-3);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}
	h3 {
		margin: 0 0 var(--sp-1);
	}
	p {
		margin: 0 0 var(--sp-2);
		color: var(--text-2);
		font-size: var(--text-sm);
	}
	label {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		font-size: var(--text-sm);
	}
	label .field {
		width: 8em;
	}
	.why {
		margin: var(--sp-1) 0 0;
		color: var(--amber-2);
		font-size: var(--text-xs);
	}
	.row {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: var(--sp-2);
		margin-top: var(--sp-2);
	}
</style>
