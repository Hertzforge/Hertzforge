<script lang="ts">
	/**
	 * The runs and the applied setups that are not in the project open now, each with why. Those of
	 * another project stand together under its name, with Open and Add to This Project, or the button that
	 * puts them into their own tests where the project open now may be theirs; one that was
	 * refused, that another window is to add, or that waits for the service has its reason. A run that is
	 * live says where it goes. A few are listed, and the rest folded.
	 */
	import type { Snippet } from 'svelte';
	import { keyOfHome, moduleTitle, type WaitingRun, type WaitingSetup } from '$lib/app/projectTests.svelte';
	import type { AppState } from '$lib/app/state.svelte';
	import Dismiss from '$lib/shell/Dismiss.svelte';
	import Section from '$lib/shell/pane/Section.svelte';
	import { baseName } from './files';

	interface Props {
		app: AppState;
		/** On the landing page no project is open to add one to. */
		landing?: boolean;
	}
	let { app, landing = false }: Props = $props();

	/** As many of a kind are listed; the rest are folded. */
	const FEW = 3;
	let opened = $state.raw<string[]>([]);

	const p = $derived(app.project);
	const tests = $derived(app.projectTests);
	const off = $derived(!app.analysis.isOpen || p.busy !== null);
	const held = $derived(tests.held);
	const alone = $derived(held.filter((r) => !tests.isAway(r)));
	const loose = $derived(tests.heldSetups.filter((s) => !tests.isAway(s)));
	/** What belongs to other projects, together by the project it waits for. */
	const groups = $derived.by(() => {
		const by = new Map<string, { of: WaitingRun | WaitingSetup; runs: WaitingRun[]; setups: WaitingSetup[] }>();
		const group = (of: WaitingRun | WaitingSetup) => {
			const key = keyOfHome(of.home!);
			const g = by.get(key) ?? { of, runs: [], setups: [] };
			by.set(key, g);
			return g;
		};
		for (const s of tests.heldSetups) if (tests.isAway(s)) group(s).setups.push(s);
		for (const r of held) if (tests.isAway(r)) group(r).runs.push(r);
		return [...by].map(([key, { of, runs, setups }]) => ({ key, runs, setups, name: tests.homeSaid(of), file: of.home!.file, opens: tests.mayOpen(of), why: tests.whyAway(of), ended: runs.filter((r) => r.state !== 'live' || tests.isUnseen(r)), live: runs.some((r) => r.state === 'live' && !tests.isUnseen(r)) }));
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

{#snippet few(all: string[], more: string, line: Snippet<[string]>, key: string)}
	{#each all.slice(0, FEW) as each (each)}{@render line(each)}{/each}
	{#if all.length > FEW}
		<Section summary="{all.length - FEW} More {more}{all.length - FEW === 1 || more === 'Waiting' ? '' : 's'}" bind:open={() => opened.includes(key), (on) => (opened = on ? [...opened, key] : opened.filter((k) => k !== key))} testid="held-more">
			{#if opened.includes(key)}{#each all.slice(FEW) as each (each)}{@render line(each)}{/each}{/if}
		</Section>
	{/if}
{/snippet}
{#snippet setupLine(id: string)}{@const s = tests.setups.find((each) => each.id === id)}{#if s}<p class="cdesc">{called(s)}</p>{/if}{/snippet}
{#snippet runLine(folder: string)}<p class="cdesc mono" title={folder}>{baseName(folder)}</p>{/snippet}

{#snippet group({ key, runs, setups, name, file, opens, why, ended, live }: (typeof groups)[number])}
	<div class="offer" role="group" aria-label="Waiting for {name}" data-testid="run-held">
		{#if setups.length}<p>{setups.length} {setups.length === 1 ? 'setup' : 'setups'} applied in {name} {setups.length === 1 ? 'waits' : 'wait'} for it.</p>{/if}
		{@render few(setups.map((s) => s.id), 'Setup', setupLine, `setups ${key}`)}
		{#if ended.length}<p>{ended.length} {ended.length === 1 ? 'run' : 'runs'} made in {name} {ended.length === 1 ? 'waits' : 'wait'} for it.</p>{/if}
		{#if live}<p>The run that is live was started in {name}. It is added there once it has ended.</p>{/if}
		{@render few(runs.map((r) => r.folder), 'Run', runLine, `runs ${key}`)}
		{#if why}<p>{why}</p>{/if}
		{#if !file}<p class="cdesc">It has no file. Restore its unsaved work, or add {runs.length + setups.length === 1 ? 'this' : 'these'} to another project.</p>{/if}
		<div class="starts">
			{#if opens}<button type="button" class="btn sm" data-testid="run-held-open" title={file} disabled={off} onclick={() => void p.open(file!, !landing)}>Open {name}</button>{/if}
			{#if (ended.length || setups.length) && !landing}<button type="button" class="btn sm" data-testid="run-held-add" disabled={off} onclick={() => void addAll(setups, ended)}>{tests.addSaid(setups, ended)}</button>{/if}
			{#if ended.length || setups.length}<button type="button" class="btn ghost sm" data-testid="run-held-leave" title={leftOut(setups.length, ended.length)} onclick={() => leave(setups, ended)}>Leave Out</button>{/if}
		</div>
	</div>
{/snippet}
{#snippet setupCard(s: WaitingSetup)}
	<div class="offer" data-testid="setup-held">
		<p>{called(s)}: {tests.setupSaid(s)}</p>
		<div class="starts">
			{#if (!s.home || tests.clashOf(s)) && app.analysis.isOpen && !landing}<button type="button" class="btn sm" data-testid="setup-held-add" disabled={off} onclick={() => void tests.saveHere(s.id)}>{tests.addSaid([s], [])}</button>{/if}
			<button type="button" class="btn ghost sm" data-testid="setup-held-leave" title={leftOut(1, 0)} onclick={() => tests.letSetupGo(s.id)}>Leave Out</button>
		</div>
	</div>
{/snippet}
{#snippet runCard(run: WaitingRun)}
	<div class="offer" data-testid="run-held">
		<p>A {app.tests.type(run.screen)?.title ?? 'test'} run is not in {landing ? 'a' : 'the'} project. {tests.runSaid(run)}</p>
		<p class="cdesc mono" title={run.folder}>{baseName(run.folder)}</p>
		<div class="starts">
			{#if app.analysis.isOpen && !landing && tests.mayAdd(run)}<button type="button" class="btn sm" data-testid="run-held-add" disabled={off} onclick={() => void tests.again(run.folder)}>{tests.againSaid(run)}</button>{/if}
			<button type="button" class="btn ghost sm" data-testid="run-held-leave" title={leftOut(0, 1)} onclick={() => tests.letGo(run.folder)}>Leave Out</button>
		</div>
	</div>
{/snippet}
{#snippet card(key: string)}
	{@const g = groups.find((each) => `for ${each.key}` === key)}
	{@const s = loose.find((each) => `setup ${each.id}` === key)}
	{@const r = alone.find((each) => `run ${each.folder}` === key)}
	{#if g}{@render group(g)}{:else if s}{@render setupCard(s)}{:else if r}{@render runCard(r)}{/if}
{/snippet}

{#if tests.trouble}
	<div class="offer" data-testid="held-trouble">
		<p>{tests.trouble.text}</p>
		{#if tests.trouble.heard}<Dismiss onclick={tests.trouble.heard} />{/if}
	</div>
{/if}
{@render few([...groups.map((g) => `for ${g.key}`), ...loose.map((s) => `setup ${s.id}`), ...alone.map((r) => `run ${r.folder}`)], 'Waiting', card, 'all')}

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
