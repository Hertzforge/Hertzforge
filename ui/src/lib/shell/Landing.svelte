<script lang="ts">
	/**
	 * What the window opens on while there is no project (`LandingState`): New Project, Open Project and
	 * the projects opened lately, the work a session that ended without a save left behind, and a smaller
	 * Start Without a Name. It says so while the analysis service is not ready, and works once it is.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import type { Recent } from '$lib/project/recent';
	import { folderOf, holdsWords, whenSaid } from '$lib/project/recent';
	import { refusal } from '$lib/project/FileBar.svelte';
	import HeldRuns from '$lib/project/HeldRuns.svelte';
	import KeptWork from '$lib/project/KeptWork.svelte';
	import ProjectForm from '$lib/project/ProjectForm.svelte';
	import { trapFocus } from './trapFocus';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const p = $derived(app.project);
	const ready = $derived(app.analysis.isOpen);
	const off = $derived(!ready || p.busy !== null);
	const naming = $derived(p.form === 'new');

	// what each file is now is asked once the service can say, and again when it comes back
	$effect(() => {
		if (ready) void app.landing.describe();
	});

	/** Off the list, and the keyboard on what takes its place there. */
	function forget(r: Recent, e: MouseEvent) {
		const row = (e.currentTarget as HTMLElement).closest('li');
		const next = (row?.nextElementSibling ?? row?.previousElementSibling)?.querySelector<HTMLElement>('button:not(:disabled)') ?? document.querySelector<HTMLElement>('[data-testid="landing-new"]');
		p.forget(r.path);
		next?.focus();
	}
</script>

<div class="landing" data-testid="landing">
	<div class="lead">
		<h1>Open a Project</h1>
		<div class="acts">
			<button class="btn" class:primary={!naming} data-testid="landing-new" onclick={() => p.showForm('new')}>New Project</button>
			<button class="btn" data-testid="landing-open" disabled={off} onclick={() => void p.fileAct('open', true)}>Open Project</button>
		</div>
		{#if !ready}
			<p class="waits" role="status" data-testid="landing-waits">
				{app.analysis.attempts > 2 ? `The analysis service at ${app.analysis.url} is not answering. This page keeps trying by itself. If it does not come, start Hertzforge again.` : 'The analysis service is not connected. Projects can be opened once it is back.'}
			</p>
		{:else if p.busy}
			<p class="waits" role="status" data-testid="landing-busy">{p.busy}.</p>
		{/if}
		{#if p.error && !p.asking}<p class="refused" role="alert" data-testid="landing-error"><strong>That did not go through.</strong> {refusal(p.error)}</p>{/if}

		{#if p.recent.length}
			<h2 id="landing-recent">Recent</h2>
			<ul class="recent" aria-labelledby="landing-recent" data-testid="landing-recent">
				{#each p.recent as r (r.path)}
					{@const now = app.landing.files[r.path]}
					<li class:gone={now?.problem}>
						<button type="button" class="pick" title={r.path} disabled={off || now?.exists === false} data-testid="landing-recent-open" onclick={() => void p.open(r.path)}>
							<svg class="mark" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><rect x="2.5" y="1.5" width="11" height="13" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M5 4.5h6M5 10.5l2-2 1.5 1.5L11 7.5" fill="none" stroke="currentColor" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round" /></svg>
							<span class="what">
								<span class="title">{now?.title && now.title !== 'Project' ? now.title : r.title}</span>
								<span class="where">{folderOf(r.path)}</span>
								{#if now?.problem}<span class="problem" data-testid="landing-problem">{now.problem}</span>{/if}
							</span>
							<span class="when">
								<span>{whenSaid(now?.changed_unix)}</span>
								<span class="holds">{holdsWords(now)}</span>
							</span>
						</button>
						{#if now?.problem}<button type="button" class="btn ghost sm" aria-label="Take {r.title} off the list" title="Take it off this list. No file is deleted." data-testid="landing-forget" onclick={(e) => forget(r, e)}>Take Off the List</button>{/if}
					</li>
				{/each}
			</ul>
		{/if}

		{#if ready}<KeptWork {app} card />{/if}
		<HeldRuns {app} landing />

		<div class="plain">
			<button class="btn ghost sm" data-testid="landing-unnamed" onclick={() => { p.closeForm(); app.landing.leave(); }}>Start Without a Name</button>
			<span>Asks for a name at the first save or after the first run.</span>
		</div>
	</div>
	{#if naming}
		<div class="card" data-testid="landing-form" use:trapFocus={{ close: () => p.closeForm(), loose: true }}><ProjectForm {app} kind="new" /></div>
	{/if}
</div>

<style>
	.landing {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-start;
		justify-content: center;
		gap: var(--sp-8) 64px;
		height: 100%;
		overflow-y: auto;
		padding: clamp(var(--sp-5), 7vh, 72px) var(--sp-5) var(--sp-8);
	}

	.lead {
		display: flex;
		flex: 1 1 380px;
		flex-direction: column;
		gap: var(--sp-4);
		min-width: 0;
		max-width: 620px;
	}

	.card {
		flex: 1 1 340px;
		min-width: 0;
		max-width: 520px;
		padding: var(--sp-5) var(--sp-6);
		background: var(--bg-1);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-lg);
	}

	h1 {
		font-size: var(--text-2xl);
		font-weight: var(--weight-strong);
	}

	h2 {
		margin-top: var(--sp-2);
		color: var(--text-3);
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
	}

	.acts,
	.plain {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
	}

	.plain {
		color: var(--text-3);
		font-size: var(--text-sm);
	}

	.waits,
	.refused {
		margin: 0;
		color: var(--text-2);
		font-size: var(--text-sm);
		overflow-wrap: anywhere;
	}

	.refused {
		padding: 6px 8px;
		border: 1px solid var(--amber-line);
		border-left-width: 3px;
		border-radius: var(--radius-sm);
	}

	.recent {
		margin: calc(-1 * var(--sp-2)) 0 0;
		padding: 0;
		overflow: hidden;
		list-style: none;
		background: var(--bg-1);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-lg);
	}

	.recent li {
		display: flex;
		align-items: center;
		padding-right: var(--sp-1);
	}

	.recent li + li {
		border-top: 1px solid var(--line-1);
	}

	.pick {
		display: flex;
		flex: 1;
		align-items: center;
		gap: var(--sp-3);
		min-width: 0;
		padding: 10px var(--sp-3) 10px var(--sp-4);
		color: var(--text-1);
		font-size: var(--text-sm);
		text-align: left;
		background: none;
		border: 0;
	}

	.pick:hover:not(:disabled) {
		background: var(--bg-3);
	}

	.pick:focus-visible {
		outline: 2px solid var(--focus);
		outline-offset: -2px;
	}

	.mark {
		flex: none;
		color: var(--amber-2);
	}

	.gone .mark {
		color: var(--text-4);
	}

	.what,
	.when {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}

	.what {
		flex: 1;
		min-width: 0;
	}

	.title {
		font-weight: var(--weight-strong);
		overflow-wrap: anywhere;
	}

	.gone .title {
		color: var(--text-2);
	}

	.where,
	.holds {
		color: var(--text-3);
		font-size: var(--text-xs);
	}

	.where {
		overflow-wrap: anywhere;
	}

	.problem {
		color: var(--amber-2);
		font-size: var(--text-xs);
	}

	.when {
		flex: none;
		align-items: flex-end;
		color: var(--text-2);
	}
</style>
