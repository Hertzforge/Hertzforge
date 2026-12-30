<script lang="ts">
	/**
	 * The runs that are not in the project open now, each with why. Those another project's window
	 * started stand together under that project's name, with Open and Add to This Project; one that was
	 * refused, or whose folder is not finished, has its reason. A run that is live says where it goes.
	 */
	import type { WaitingRun } from '$lib/app/projectTests.svelte';
	import type { AppState } from '$lib/app/state.svelte';
	import { baseName } from './files';

	interface Props {
		app: AppState;
		/** On the landing page no project is open to add one to. */
		landing?: boolean;
	}
	let { app, landing = false }: Props = $props();

	const p = $derived(app.project);
	const tests = $derived(app.projectTests);
	const off = $derived(!app.analysis.isOpen || p.busy !== null);
	const held = $derived(tests.held);
	const alone = $derived(landing ? [] : held.filter((r) => !tests.isAway(r)));
	/** The runs of other projects, together by the project they wait for. */
	const groups = $derived.by(() => {
		const by = new Map<string, WaitingRun[]>();
		for (const r of held) if (tests.isAway(r)) by.set(r.home!.file ?? r.home!.opened, [...(by.get(r.home!.file ?? r.home!.opened) ?? []), r]);
		return [...by].map(([key, runs]) => ({ key, runs, name: tests.homeSaid(runs[0]), file: runs[0].home!.file, ended: runs.filter((r) => r.state !== 'live' || tests.isUnseen(r)), live: runs.some((r) => r.state === 'live' && !tests.isUnseen(r)) }));
	});
	async function addAll(runs: WaitingRun[]) {
		for (const run of runs) await tests.again(run.folder);
	}
	const leave = (runs: WaitingRun[]) => runs.forEach((r) => tests.letGo(r.folder));
</script>

{#each groups as { key, runs, name, file, ended, live } (key)}
	<div class="offer" role="group" aria-label="Runs made in {name}" data-testid="run-held">
		{#if ended.length}<p>{ended.length} {ended.length === 1 ? 'run' : 'runs'} made in {name} {ended.length === 1 ? 'waits' : 'wait'} for it.</p>{/if}
		{#if live}<p>The run that is live was started in {name}. It is added there once it has ended.</p>{/if}
		{#each runs as run (run.folder)}<p class="cdesc mono" title={run.folder}>{baseName(run.folder)}</p>{/each}
		{#if !file}<p class="cdesc">It has no file. Restore its unsaved work, or add {runs.length === 1 ? 'the run' : 'the runs'} to another project.</p>{/if}
		<div class="starts">
			{#if file}<button type="button" class="btn sm" data-testid="run-held-open" title={file} disabled={off} onclick={() => void p.open(file, !landing)}>Open {name}</button>{/if}
			{#if ended.length && !landing}<button type="button" class="btn sm" data-testid="run-held-add" disabled={off} onclick={() => void addAll(ended)}>Add to This Project</button>{/if}
			{#if ended.length}<button type="button" class="btn ghost sm" data-testid="run-held-leave" title="Take {ended.length === 1 ? 'it' : 'them'} off this list. Every run stays in its folder." onclick={() => leave(ended)}>Leave Out</button>{/if}
		</div>
	</div>
{/each}
{#each alone as run (run.folder)}
	<div class="offer" data-testid="run-held">
		<p>A {app.tests.type(run.screen)?.title ?? 'test'} run is not {run.early ? 'complete in' : 'in'} the project. {tests.whyWaits(run)}</p>
		<p class="cdesc mono" title={run.folder}>{baseName(run.folder)}</p>
		<div class="starts">
			{#if !run.early && app.analysis.isOpen}<button type="button" class="btn sm" data-testid="run-held-add" disabled={off} onclick={() => void tests.again(run.folder)}>{tests.againSaid(run)}</button>{/if}
			<button type="button" class="btn ghost sm" data-testid="run-held-leave" title="Take it off this list. The run stays in its folder{run.early ? ', and in the project as it is' : ''}." onclick={() => tests.letGo(run.folder)}>{run.early ? 'Leave As It Is' : 'Leave Out'}</button>
		</div>
	</div>
{/each}

<style>
	.offer {
		display: flex;
		flex-direction: column;
		gap: 6px;
		margin: var(--sp-2) 0;
		padding: 8px 10px;
		font-size: var(--text-xs);
		color: var(--text-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm);
	}

	.offer p {
		margin: 0;
		overflow-wrap: anywhere;
	}

	.cdesc {
		color: var(--text-3);
	}

	.starts {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
</style>
