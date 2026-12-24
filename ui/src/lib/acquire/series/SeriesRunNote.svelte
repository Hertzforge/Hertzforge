<script lang="ts">
	/** Above a test's own screen while the test belongs to a series: where a person decides. */
	import type { AppState } from '$lib/app/state.svelte';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import { BELONGS } from './seriesWords';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const status = $derived(app.series.status);
	const stopped = $derived(status?.state === 'stopped');
</script>

<div class="note" class:stopped role="status" data-testid="series-run-note">
	<MimoModelMark mark={stopped ? 'warn' : 'compared'} word={stopped ? 'The Series Is Stopped' : 'Part of a Series'} />
	<span>{BELONGS} <strong>{status?.name}</strong>{app.series.step?.test ? `, ${app.series.step.test}` : ''}.</span>
	<button class="btn sm" class:primary={stopped} data-testid="series-run-note-go" onclick={() => app.tests.choose('series')}>Go to the Series Board</button>
</div>

<style>
	.note {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-1) var(--sp-3);
		padding: 6px var(--sp-5);
		font-size: var(--text-sm);
		background: var(--blue-weak);
		border-bottom: 1px solid var(--blue-line);
	}

	.note.stopped {
		background: var(--amber-weak);
		border-color: var(--amber-line);
	}

	span {
		flex: 1;
		min-width: 240px;
	}
</style>
