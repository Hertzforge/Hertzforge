<script lang="ts">
	/**
	 * What the frame has to say over any workspace: that the analysis service is gone, and what became
	 * of the work when it returned; work kept from a session that ended without a save; a file act
	 * refused while the project's own pane is not on show; and who is at the station, asked once.
	 */
	import { projectName } from '$lib/project/names';
	import type { AppState } from '$lib/app/state.svelte';
	import { tick } from 'svelte';
	import { broughtSaid, broughtTogether } from '$lib/app/specifyStages';
	import Dismiss from './Dismiss.svelte';
	import { MENU_ICONS, PANES, panes } from './pane/panes.svelte';
	import Section from './pane/Section.svelte';
	import { keptAt, latestOfEach, sameWork } from './notices';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const p = $derived(app.project);
	const a = $derived(app.analysis);
	const down = $derived(!a.isOpen && a.status !== 'offline' && (a.opens > 0 || a.attempts > 2));
	/** The project pane says what was refused, where it is on show; folded, by hand or by itself, its strip has room for a mark alone. The box a file is asked for in says its own. */
	const unheard = $derived(!!p.error && !p.asking && !p.lost && (panes.folded('project') || app.logFills));
	/** Seconds of waiting after which the work a project is held up by is said not to end by itself. */
	const LONG = 20;
	/** What is being brought back, once the service says it waits; and where it says nothing at all, after a while. */
	const bringing = $derived(p.bringing && (p.bringing.title || p.bringing.waited >= 5) ? p.bringing : null);
	const long = (s: number) => (s < 90 ? `${s} s` : `${Math.round(s / 60)} min`);
	/** The package menu folded to its icons gives this much; nothing where it is folded already. */
	const menuGives = $derived(panes.shut('menu') ? 0 : PANES.menu.size - MENU_ICONS);
	/** A project nobody named is the project. */
	const called = (title: string, starts = true, file: string | null = null) => { const said = projectName(title, file); return said !== 'Project' ? said : starts ? 'The project' : 'the project'; };
	/** Each kept copy is a row over the workspace: a project's older ones, and those of more projects than `ROWS`, are in a section to open. */
	const ROWS = 2;
	const waiting = $derived(p.recovery.filter((r) => !p.putOff?.includes(r.id)));
	const latest = $derived(latestOfEach(waiting).slice(0, ROWS));
	const older = $derived(waiting.filter((r) => !latest.includes(r)));
	let olderOpen = $state(false);
	/** The project opened whose notice of an agent's save was put away. */
	let savedSeen = $state(-1);
	let typed = $state('');
	const asksWho = $derived(a.isOpen && (!app.person.asked || app.person.changing));
	$effect.pre(() => {
		if (app.person.changing) typed = app.person.name ?? '';
	});
	/** The question is gone once it is answered: the focus goes to the name in the bar over it. */
	function named(name: string) {
		void app.person.answer(name);
		void tick().then(() => document.querySelector<HTMLElement>('[data-testid="station-who"]')?.focus());
	}
	function focusWhenChanging(node: HTMLInputElement) {
		if (app.person.changing) node.focus();
	}
</script>

{#snippet kept(r: (typeof waiting)[number])}
	<div class="notice" role="alert" data-testid="notice-recovery">
		<strong>{#if r.agent}The agent {r.agent} changed {called(r.title, false, r.file)} and did not save it.{:else}Work on {called(r.title, false, r.file)} was not saved.{/if}</strong>
		<span>A copy was kept {keptAt(r.at)}{r.file ? (r.saved_since ? '' : `, newer than ${r.file}`) : ', of a project that was never saved'}.{r.by ? ` By ${r.by}.` : ''}{r.last_step ? ` The last step in it: ${r.last_step}.` : ''}{r.saved_since ? ` The file was saved after this copy was kept, ${keptAt(r.saved_since)}: restoring the copy leaves out what was saved since.` : ''}</span>
		<span class="acts">
			<button class="btn sm primary" disabled={!a.isOpen || p.busy !== null} onclick={() => void p.restore(r.id)}>Restore {r.agent ? "the Agent's Changes" : 'the Work'} From {keptAt(r.at, true)}</button>
			<button class="btn sm" disabled={!a.isOpen || p.busy !== null} onclick={() => void p.discardRecovery(r.id)}>Discard It</button>
			<button class="btn ghost sm" title="The copy is kept, and asked about again when this page is next opened" data-testid="recovery-later" onclick={() => (p.putOff = [...p.putOff, ...sameWork(p.recovery, r).map((each) => each.id)])}>Not Now</button>
		</span>
	</div>
{/snippet}

<div class="notices">
	{#if down}
		<div class="notice" role="alert" data-testid="notice-down">
			<strong>The analysis service is not answering.</strong>
			<span>
				{#if a.opens > 0}
					{p.summary ? `${called(p.summary.title, true, p.summary.file)} is still on this screen, but nothing can be computed or saved until the service is back.` : 'Nothing can be opened or computed until it is back.'}
				{:else}
					Nothing can be opened or computed without it.
				{/if}
				This page keeps trying by itself{a.retryInMs > 0 ? `, next in ${Math.ceil(a.retryInMs / 1000)} s` : ''}. If it does not come back, start Hertzforge again and leave this page open.
			</span>
			<span class="acts"><button class="btn sm" onclick={() => a.retryNow()}>Try Now</button></span>
		</div>
	{/if}
	{#if bringing}
		{@const b = bringing}
		<div class="notice" role="status" data-testid="notice-bringing">
			{#if b.title}
				<strong>{called(b.title)} is being brought back.</strong>
				<span>{b.doing ? `${b.doing} is` : 'Work is'} still running on it, and it opens here once that is done. Nothing else can be opened until then.{#if b.waited >= LONG}{' '}It has taken {long(b.waited)} so far, and may not end. You can go on without it: {b.unsaved ? 'the work that was not saved before this step is kept, and is offered to you to restore.' : 'nothing in it was unsaved before this step.'}{/if}</span>
				{#if b.waited >= LONG}<span class="acts"><button class="btn sm" data-testid="go-on-without" onclick={() => void p.goOn()}>Go On Without It</button></span>{/if}
			{:else}
				<strong>Looking for the project of this page.</strong>
				<span>The analysis service has not answered yet. Nothing can be opened until it does.</span>
			{/if}
		</div>
	{/if}
	{#if p.lost}
		{@const lost = p.lost}
		<div class="notice" role="alert" data-testid="notice-lost">
			<strong>The analysis service was restarted and no longer holds {called(lost.title, false, lost.file)}.</strong>
			<span>
				{#if p.recovery.some((r) => !r.agent)}What was done is kept, and can be restored below.
				{:else if lost.file}{lost.unsaved ? 'What was not saved is gone. The project is as it was last saved, in its file.' : 'Nothing was unsaved: its file holds all of it.'}
				{:else}It was never saved to a file, so it is gone.{/if}
			</span>
			<span class="acts">
				{#if lost.file}<button class="btn sm" disabled={!a.isOpen || p.busy !== null} onclick={() => void p.open(lost.file!)}>Open It Again</button>{/if}
				<Dismiss onclick={() => { p.lost = null; p.error = null; }} />
			</span>
		</div>
	{/if}
	{#if p.kept}
		<div class="notice" role="status" data-testid="notice-kept">
			<span>The analysis service is back, and {called(p.kept, false)} is as it was.</span>
			<span class="acts"><Dismiss onclick={() => (p.kept = null)} /></span>
		</div>
	{/if}
	{#if p.fromAgent && p.summary?.modified}
		<div class="notice" role="status" data-testid="notice-from-agent">
			<strong>The agent {p.fromAgent} made changes here that are not saved.</strong>
			<span>You restored them. Saving the project keeps them, with whatever you change since.</span>
			<span class="acts"><Dismiss onclick={() => (p.fromAgent = null)} /></span>
		</div>
	{/if}
	{#if p.summary?.saved_by?.agent && savedSeen !== p.replaced}
		{@const by = p.summary.saved_by}
		<div class="notice" role="status" data-testid="notice-saved-by-agent">
			<strong>The agent {by.agent} saved this project {keptAt(by.at)}.</strong>
			<span>{[by.steps ? `Its own: ${by.steps}.` : '', ...broughtTogether(p.summary.objects ?? []).map((each) => `${broughtSaid(each)} Confirm Import is in Specify, under Check and issue.`)].filter(Boolean).join(' ')}</span>
			<span class="acts"><Dismiss onclick={() => (savedSeen = p.replaced)} /></span>
		</div>
	{/if}
	{#each latest as r (r.id)}{@render kept(r)}{/each}
	{#if older.length}
		<div class="older">
			<Section summary="{older.length} Older {older.length === 1 ? 'Copy' : 'Copies'}" bind:open={olderOpen} testid="recovery-older">
				{#if olderOpen}{#each older as r (r.id)}{@render kept(r)}{/each}{/if}
			</Section>
		</div>
	{/if}
	{#if p.changedFile}
		{@const c = p.changedFile}
		<div class="notice" role="alert" data-testid="notice-changed-file">
			<strong>Not saved.</strong>
			<span>{c.words}</span>
			<span class="acts">
				<button class="btn sm" onclick={() => { p.changedFile = null; void p.fileAct('save-as'); }}>Save As</button>
				{#if c.without}
					<button class="btn sm" onclick={() => void p.save(c.path, false, true)}>Save Without It</button>
				{:else}
					<button class="btn sm" onclick={() => { p.changedFile = null; void p.open(c.path); }}>Open Again</button>
					<button class="btn sm" onclick={() => void p.save(undefined, true)}>Save Over It</button>
				{/if}
				<button class="btn ghost sm" onclick={() => (p.changedFile = null)}>Cancel</button>
			</span>
		</div>
	{/if}
	{#if panes.noRoom}
		{@const { id, short } = panes.noRoom}
		<div class="notice" role="status" data-testid="notice-no-room">
			<strong>There is no room to open {PANES[id].title}.</strong>
			<span>{menuGives >= short ? 'Fold the package menu, or make' : 'Make'} the window at least {short} px wider. What is under way here keeps its room.</span>
			<span class="acts"><Dismiss onclick={() => (panes.noRoom = null)} /></span>
		</div>
	{/if}
	{#if unheard}
		<div class="notice" role="alert" data-testid="notice-file-error">
			<strong>That did not go through.</strong>
			<span>{p.error}</span>
			<span class="acts"><Dismiss onclick={() => (p.error = null)} /></span>
		</div>
	{/if}
	{#if asksWho}
		<form class="notice" data-testid="notice-who" onsubmit={(e) => { e.preventDefault(); if (typed.trim()) named(typed); }}>
			<label for="station-person"><strong>Who is at the station?</strong> The name goes on the choices made here and into the reports.</label>
			<input id="station-person" class="field" bind:value={typed} use:focusWhenChanging autocomplete="name" data-testid="station-person" />
			<span class="acts">
				<button class="btn sm" type="submit" disabled={!typed.trim()}>Use This Name</button>
				<button class="btn ghost sm" type="button" data-testid="station-unnamed" onclick={() => named('')}>Leave Unnamed</button>
			</span>
		</form>
	{/if}
</div>

<style>
	.notices {
		min-width: 0;
	}

	.notice {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px var(--sp-3);
		padding: 6px var(--sp-4);
		color: var(--text-1);
		font-size: var(--text-sm);
		background: var(--bg-2);
		border-bottom: 1px solid var(--line-2);
	}

	.notice > span:not(.acts) {
		flex: 1 1 320px;
		min-width: 0;
		overflow-wrap: anywhere;
	}

	label {
		flex: 0 1 auto;
	}

	.field {
		width: 220px;
	}

	.older {
		padding: 2px var(--sp-4);
		border-bottom: 1px solid var(--line-2);
	}

	.acts {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
</style>
