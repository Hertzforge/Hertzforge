<script lang="ts">
	/**
	 * The runs and the applied setups that are not in the project open now, each with why. Those of
	 * another project stand together under its name, with Open and Add to This Project; one that was
	 * refused, whose folder is not finished, or that waits for the service has its reason. A run that is
	 * live says where it goes.
	 */
	import { moduleTitle, type WaitingRun, type WaitingSetup } from '$lib/app/projectTests.svelte';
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
	const loose = $derived(landing ? [] : tests.heldSetups.filter((s) => !tests.isAway(s)));
	/** What belongs to other projects, together by the project it waits for. */
	const groups = $derived.by(() => {
		const by = new Map<string, { of: WaitingRun | WaitingSetup; runs: WaitingRun[]; setups: WaitingSetup[] }>();
		const group = (of: WaitingRun | WaitingSetup) => {
			const { id, idNew, file, opened } = of.home!;
			const key = (idNew ? null : id) ?? file ?? opened;
			const g = by.get(key) ?? { of, runs: [], setups: [] };
			by.set(key, g);
			return g;
		};
		for (const s of tests.heldSetups) if (tests.isAway(s)) group(s).setups.push(s);
		for (const r of held) if (tests.isAway(r)) group(r).runs.push(r);
		return [...by].map(([key, { of, runs, setups }]) => ({ key, runs, setups, name: tests.homeSaid(of), file: of.home!.file, why: tests.isOpenFile(of.home!) ? tests.whyAway(of) : null, ended: runs.filter((r) => r.state !== 'live' || tests.isUnseen(r)), live: runs.some((r) => r.state === 'live' && !tests.isUnseen(r)) }));
	});
	const called = (s: WaitingSetup) => (s.series === undefined ? `${moduleTitle(s.module)} setup` : `Test series ${s.series}`);
	async function addAll(setups: WaitingSetup[], runs: WaitingRun[]) {
		for (const s of setups) await tests.saveHere(s.id);
		for (const run of runs) await tests.again(run.folder);
	}
	function leave(setups: WaitingSetup[], runs: WaitingRun[]) {
		setups.forEach((s) => tests.letSetupGo(s.id));
		runs.forEach((r) => tests.letGo(r.folder));
	}
	const leftOut = (setups: number, runs: number) =>
		`Take ${setups + runs === 1 ? 'it' : 'them'} off this list.${setups ? ' A setup is then in no project.' : ''}${runs ? ' Every run stays in its folder.' : ''}`;
</script>

{#each groups as { key, runs, setups, name, file, why, ended, live } (key)}
	<div class="offer" role="group" aria-label="Waiting for {name}" data-testid="run-held">
		{#if setups.length}<p>{setups.length} {setups.length === 1 ? 'setup' : 'setups'} applied in {name} {setups.length === 1 ? 'waits' : 'wait'} for it.</p>{/if}
		{#each setups as s (s.id)}<p class="cdesc">{called(s)}</p>{/each}
		{#if ended.length}<p>{ended.length} {ended.length === 1 ? 'run' : 'runs'} made in {name} {ended.length === 1 ? 'waits' : 'wait'} for it.</p>{/if}
		{#if live}<p>The run that is live was started in {name}. It is added there once it has ended.</p>{/if}
		{#each runs as run (run.folder)}<p class="cdesc mono" title={run.folder}>{baseName(run.folder)}</p>{/each}
		{#if why}<p>{why}</p>{/if}
		{#if !file}<p class="cdesc">It has no file. Restore its unsaved work, or add {runs.length + setups.length === 1 ? 'this' : 'these'} to another project.</p>{/if}
		<div class="starts">
			{#if file && !why}<button type="button" class="btn sm" data-testid="run-held-open" title={file} disabled={off} onclick={() => void p.open(file, !landing)}>Open {name}</button>{/if}
			{#if (ended.length || setups.length) && !landing}<button type="button" class="btn sm" data-testid="run-held-add" disabled={off} onclick={() => void addAll(setups, ended)}>Add to This Project</button>{/if}
			{#if ended.length || setups.length}<button type="button" class="btn ghost sm" data-testid="run-held-leave" title={leftOut(setups.length, ended.length)} onclick={() => leave(setups, ended)}>Leave Out</button>{/if}
		</div>
	</div>
{/each}
{#each loose as s (s.id)}
	<div class="offer" data-testid="setup-held">
		<p>{called(s)}: {tests.whySetupWaits(s)}</p>
		<div class="starts">
			{#if !s.home && app.analysis.isOpen}<button type="button" class="btn sm" data-testid="setup-held-add" disabled={off} onclick={() => void tests.saveHere(s.id)}>Add to This Project</button>{/if}
			<button type="button" class="btn ghost sm" data-testid="setup-held-leave" title={leftOut(1, 0)} onclick={() => tests.letSetupGo(s.id)}>Leave Out</button>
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
