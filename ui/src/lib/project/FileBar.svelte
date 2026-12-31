<script module lang="ts">
	/** Why a file was refused, as a sentence: a file named first keeps its name as it is written. */
	export const refusal = (words: string) => `${words.replace(/^[a-z](?=[a-z'-]*(\s|$))/, (c) => c.toUpperCase())}${/[.!?]$/.test(words) ? '' : '.'}`;
</script>

<script lang="ts">
	/**
	 * New, Open, Import and Save in the top bar, where there is no File menu. In a browser they ask for a
	 * path here, since a browser never gives the shell a file's path (files.ts). Open lists the projects
	 * opened lately; Import takes several files, a path to a line or chosen from this computer, whose
	 * contents are sent. A refusal is said in the box, which stays open with what was typed.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import { trapFocus } from '$lib/shell/trapFocus';
	import { folderOf } from './recent';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const p = $derived(app.project);
	const TITLES = { open: 'Open a Project', import: 'Choose Files to Import', save: 'Save the Project' } as const;
	const PROMPTS = { open: 'Path of the project file', import: 'Paths of the files, one to a line', save: 'Path to save the project at' } as const;
	const VERBS = { open: 'Open', import: 'Import', save: 'Save' } as const;
	const AFTER = { open: 'Check the path: a project file ends in .hforge.', import: '', save: 'Check that the folder is there and can be written to.' } as const;
	let typed = $state('');
	let chooser = $state<HTMLInputElement | null>(null);
	let tried = $state(false);

	// each box opens empty, with nothing said in it yet; Save starts from the file the project has
	let last: string | null = null;
	$effect.pre(() => {
		if (p.asking === last) return;
		last = p.asking;
		tried = false;
		typed = p.asking === 'save' ? (p.summary?.file ?? '') : '';
	});

	const lines = $derived(typed.split('\n').map((l) => l.trim()).filter(Boolean));

	function close() {
		// what was refused was said here, and is not said again once the box is put away
		if (tried && p.asking) p.error = null;
		p.asking = null;
	}

	async function openPath(path: string) {
		tried = true;
		if (await p.open(path)) close();
	}

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		if (!lines.length || !p.asking) return;
		tried = true;
		if (p.asking === 'open') return openPath(lines[0]);
		if (p.asking === 'save') {
			if (await p.save(lines[0]) || p.changedFile) close();
			return;
		}
		// what is in already is not sent again: the box keeps those refused
		const refused = await p.importPaths(lines);
		if (refused.length) {
			typed = refused.join('\n');
			return;
		}
		close();
	}

	async function sendChosen() {
		const files = [...(chooser?.files ?? [])];
		if (!files.length) return;
		tried = true;
		if (await p.importFiles(files)) close();
	}

	/** Enter sends the paths; Shift+Enter goes to the next line. */
	function pathKey(e: KeyboardEvent) {
		if (e.key !== 'Enter' || e.shiftKey) return;
		e.preventDefault();
		(e.currentTarget as HTMLElement).closest('form')?.requestSubmit();
	}
</script>

<div class="files">
	<button class="btn ghost sm" data-testid="project-new" title={app.analysis.isOpen ? undefined : 'The analysis service is not connected.'} onclick={() => p.fileAct('new')} disabled={!app.analysis.isOpen || p.busy !== null}>New</button>
	<button class="btn ghost sm" data-testid="project-open" title={app.analysis.isOpen ? undefined : 'The analysis service is not connected.'} onclick={() => p.fileAct('open')} disabled={!app.analysis.isOpen || p.busy !== null}>Open</button>
	<button class="btn ghost sm" data-testid="project-import" title={app.analysis.isOpen ? undefined : 'The analysis service is not connected.'} onclick={() => p.busy === null && p.fileAct('import')} disabled={!app.analysis.isOpen || !!p.bringing} aria-disabled={p.busy !== null}>Import</button>
	{#if p.summary}<button class="btn ghost sm" data-testid="project-save" onclick={() => p.busy === null && p.fileAct('save')} disabled={!app.analysis.isOpen} aria-disabled={p.busy !== null} title={app.analysis.isOpen ? undefined : 'The analysis service is not connected, and it is what writes the file'}>Save</button>{/if}
	{#if p.asking}
		<div class="ask" role="dialog" aria-modal="true" aria-label={TITLES[p.asking]} use:trapFocus={{ close }}>
		<form onsubmit={submit} data-testid="project-path-form">
			<h2>{TITLES[p.asking]}</h2>
			{#if p.asking === 'open' && p.recent.length}
				<ul class="recent" aria-label="Recent projects" data-testid="project-recent">
					{#each p.recent as r (r.path)}
						<li>
							<button type="button" class="pick" title={r.path} disabled={p.busy !== null} onclick={() => void openPath(r.path)}>
								<span class="rtitle">{r.title}</span>
								<span class="rpath">{r.path.split(/[\\/]/).pop()} in {folderOf(r.path)}</span>
							</button>
							<button type="button" class="btn ghost sm" aria-label="Take {r.title} off this list" title="Take it off this list. The file stays." onclick={() => p.forget(r.path)}>Forget</button>
						</li>
					{/each}
				</ul>
			{/if}
			<label for="project-path">{PROMPTS[p.asking]}</label>
			<div class="row">
				{#if p.asking === 'import'}
					<textarea id="project-path" data-first bind:value={typed} class="field mono" rows="3" data-testid="project-path" placeholder="/path/to/file" spellcheck="false" autocomplete="off" onkeydown={pathKey}></textarea>
				{:else}
					<input id="project-path" data-first bind:value={typed} class="field mono" data-testid="project-path" placeholder={p.asking === 'save' ? '/path/to/project.hforge' : '/path/to/file'} spellcheck="false" autocomplete="off" />
				{/if}
				<button class="btn primary sm" type="submit" disabled={!lines.length || p.busy !== null}>{lines.length > 1 && p.asking === 'import' ? `Import ${lines.length}` : VERBS[p.asking]}</button>
				<button class="btn ghost sm" type="button" onclick={close}>Cancel</button>
			</div>
			{#if p.asking === 'import'}
				<div class="more">
					<input type="file" multiple class="visually-hidden" tabindex="-1" aria-hidden="true" bind:this={chooser} onchange={() => void sendChosen()} data-testid="project-chooser" />
					<button type="button" class="btn sm" disabled={p.busy !== null} onclick={() => { if (chooser) chooser.value = ''; chooser?.click(); }}>Choose Files on This Computer</button>
					<span>or drop them anywhere on the window</span>
				</div>
			{:else if p.asking === 'open' && p.canBrowse}
				<div class="more"><button type="button" class="btn sm" disabled={p.busy !== null} onclick={() => { close(); void p.fileAct('open', true); }}>Browse</button></div>
			{/if}
			{#if p.busy}<p class="said" role="status">{p.busy}</p>{/if}
			{#if tried && p.error}<p class="said bad" role="alert" data-testid="project-path-error"><strong>Not {p.asking === 'open' ? 'opened' : p.asking === 'import' ? 'imported' : 'saved'}.</strong> {refusal(p.error)} {AFTER[p.asking]}</p>{/if}
		</form>
		</div>
	{/if}
</div>

<style>
	.files {
		position: relative;
		display: flex;
		gap: 2px;
	}
	.ask {
		/* centered in the window, so no part of it is past an edge however the bar is laid out */
		position: fixed;
		top: 54px;
		left: 50%;
		transform: translateX(-50%);
		z-index: 20;
		width: min(480px, calc(100vw - 24px));
		max-height: calc(100vh - 66px);
		overflow-y: auto;
		padding: var(--sp-3);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
		box-shadow: var(--shadow-pop);
	}
	h2 {
		margin-bottom: var(--sp-2);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}
	.recent {
		max-height: 260px;
		margin: 0 0 var(--sp-3);
		padding: 0;
		overflow-y: auto;
		list-style: none;
	}
	.recent li {
		display: flex;
		align-items: center;
		gap: 4px;
	}
	.pick {
		display: flex;
		flex: 1;
		flex-direction: column;
		min-width: 0;
		padding: 5px 8px;
		color: var(--text-1);
		font-size: var(--text-sm);
		text-align: left;
		background: none;
		border: 0;
		border-radius: var(--radius-sm);
	}
	.pick:hover {
		background: var(--bg-3);
	}
	.rpath {
		overflow-wrap: anywhere;
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	label {
		display: block;
		margin-bottom: var(--sp-1);
		color: var(--text-2);
		font-size: var(--text-xs);
	}
	.row {
		display: flex;
		align-items: flex-start;
		gap: var(--sp-2);
	}
	.row .field {
		flex: 1;
	}
	textarea.field {
		height: auto;
		padding: 6px 8px;
		resize: vertical;
	}
	.more {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		margin-top: var(--sp-2);
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.said {
		/* several refused files, one to a line */
		white-space: pre-line;
		margin-top: var(--sp-2);
		color: var(--text-2);
		font-size: var(--text-xs);
	}
	.bad {
		padding: 6px 8px;
		color: var(--text-1);
		border: 1px solid var(--line-3);
		border-left-width: 3px;
		border-radius: var(--radius-sm);
	}
</style>
