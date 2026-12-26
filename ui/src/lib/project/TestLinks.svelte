<script lang="ts">
	/**
	 * An issued specification picked in the tree, and the tests it is for: a button for each test
	 * screen its seed fits, which opens the screen on its setup with the seed ready to be taken, and
	 * why the other screens do not take it. The analysis service says which fit.
	 */
	import { onDestroy, tick, untrack } from 'svelte';
	import type { AppState } from '$lib/app/state.svelte';
	import { issuedWords } from './issued';
	import { heldFor } from './testLinks';
	import type { Place } from '$lib/acquire/setupFiles/testFrom.svelte';

	interface Props {
		app: AppState;
		/** The one object picked. */
		name: string;
	}
	let { app, name }: Props = $props();

	// nobody reads the rest of the answer once another object is picked; a cleanup reads no prop
	const looking = untrack(() => app.testFrom);
	onDestroy(() => looking.stopLooking());

	let asked = $state.raw<{ name: string; places: Place[]; done: boolean } | null>(null);
	/** What it was issued as, in words; null for what is not issued. */
	const words = $derived(issuedWords(app.project.summary?.objects.find((o) => o.name === name)));
	let problem = $state<string | null>(null);
	/** The asking was stopped before every screen had answered. */
	let stopped = $state(false);
	let look = $state(0);
	let again = $state<HTMLElement | null>(null);
	async function stop() {
		app.testFrom.stopLooking();
		stopped = true;
		await tick();
		again?.focus();
	}
	const now = $derived(asked?.name === name ? asked : null);
	const places = $derived(now?.places ?? []);
	const fits = $derived(places.filter((p) => !p.refused));
	const not = $derived(places.filter((p) => p.refused));

	$effect(() => {
		const of = name;
		void look;
		if (!words) return;
		problem = null;
		const told = (done: boolean) => (places: Place[]) => {
			if (of === name) asked = { name: of, places, done };
		};
		stopped = false;
		app.testFrom.places(of, told(false)).then(
			(found) => found && told(true)(found),
			(err) => {
				if (of === name) problem = err instanceof Error ? err.message : String(err);
			}
		);
	});
</script>

{#if words}
<section class="tests" aria-label="Tests for {name}" data-testid="test-links">
	<p><strong>Issued: {words}</strong></p>
	{#if problem}
		<p role="alert">The tests it is for could not be read: {problem}</p>
	{:else}
		{#if stopped}
			<p role="status">Stopped before every test was asked.</p>
			<button class="btn sm" data-testid="test-links-again" bind:this={again} onclick={() => look++}>Look Again</button>
		{:else if !now?.done}
			<p role="status">Reading which tests it is for{#if app.testFrom.looking}: {app.testFrom.looking.title} ({app.testFrom.looking.at} of {app.testFrom.looking.of}){/if}</p>
			<button class="btn sm" data-testid="test-links-stop" onclick={stop}>Cancel</button>
		{/if}
		{#if now?.done && !fits.length}<p>No test screen can take it as it stands.</p>{/if}
		{#each now?.done ? fits : [] as p (p.module)}
			{@const why = heldFor(!!now?.done, stopped, app.testFrom.whyNot(p.module))}
			<button class="btn sm" data-testid="test-from-{p.module}" aria-disabled={!!why} title={why ?? `Open ${p.title} on its setup, with this specification ready to take`} onclick={() => app.testFrom.open(name, p.module)}>Open {p.title} With This</button>
			{#if why}<p class="why">{why}</p>{/if}
		{/each}
		{#if now?.done && not.length}
			<details open={!fits.length}>
				<summary>Not for {not.map((p) => p.title).join(', ')}</summary>
				{#each not as p (p.module)}<p><strong>{p.title}</strong>: {p.refused}</p>{/each}
			</details>
		{/if}
	{/if}
</section>
{/if}

<style>
	/* in sight under a long tree, where the specification was picked */
	.tests {
		position: sticky;
		bottom: 0;
		z-index: 1;
		max-height: 45vh;
		overflow-y: auto;
		background: var(--bg-1);
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 6px;
		margin: var(--sp-2) 0;
		padding: 8px 10px;
		font-size: var(--text-xs);
		color: var(--text-2);
		overflow-wrap: anywhere;
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm);
	}

	.btn {
		max-width: 100%;
		height: auto;
		white-space: normal;
		text-align: left;
	}

	.why {
		color: var(--text-3);
	}

	summary {
		cursor: pointer;
	}
</style>
