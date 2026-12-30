<script lang="ts">
	/**
	 * The project pane, the shell's own and the same beside every package: what is under way and the
	 * objects the connection's project holds. Files are the File
	 * menu's, or the top bar's where there is none (FileBar); an empty panel offers them too.
	 */
	import { tick } from 'svelte';
	import { counted } from '$lib/viz/format';
	import type { AppState } from '$lib/app/state.svelte';
	import MenuItem from '$lib/acquire/screen/MenuItem.svelte';
	import Popover from '$lib/acquire/screen/Popover.svelte';
	import { TEST_GROUPS, typesIn } from '$lib/acquire/testTypes.svelte';
	import { moduleOf } from '$lib/app/projectTests.svelte';
	import Icon from '$lib/shell/Icon.svelte';
	import Pane from '$lib/shell/pane/Pane.svelte';
	import ProjectTree from './ProjectTree.svelte';
	import ImportNotes from './ImportNotes.svelte';
	import ImportQuestion from './ImportQuestion.svelte';
	import TestLinks from './TestLinks.svelte';
	import RunFolderActions from '$lib/acquire/RunFolderActions.svelte';
	import { runRecordFolder } from './files';
	import { canDragOut } from './files';
	import { projectName } from './names';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const p = $derived(app.project);
	// one run record picked whose run folder is there: its folder's actions
	const runFolder = $derived(runRecordFolder(p.summary?.objects ?? [], p.selection.objects));
	/** The specification work the project holds, in words, or null. */
	const specifyWork = $derived.by(() => {
		const held = p.summary?.objects ?? [];
		return held.some((o) => o.derives) ? 'a specification being derived' : held.some((o) => o.kind === 'environment') ? 'an environment for a specification' : null;
	});
	/** The one object picked, where the project holds specifications an environment issued: the tests it is for. */
	const picked = $derived(p.selection.objects.length === 1 && (p.summary?.objects ?? []).some((o) => o.events?.some((e) => e.issued.length)) ? p.selection.objects[0] : null);
	/** What waits to be read here while the pane is folded. */
	const mark = $derived(p.error && !p.asking ? { text: '!', words: 'something was refused' } : p.importNotes.length ? { text: String(p.importNotes.length), words: `${counted(p.importNotes.length, 'note')} on what was imported` } : null);
	/** The runs that ended and are not in the project, each with why. */
	const held = $derived(p.summary ? app.projectTests.held : []);
	/** What the menu of test types hangs from, while it is open. */
	let picking = $state<HTMLElement | null>(null);
	const fraction = $derived(p.progress && p.progress.total > 0 ? p.progress.done / p.progress.total : null);

	// The project row dragged a few pixels starts the system's drag of a copy of the project, to
	// drop in a folder and save it there (Brandon, 2026-11-11). In the desktop app only.
	let pressed: { x: number; y: number } | null = null;
	let holding = false;
	function projectDown(e: PointerEvent) {
		if (e.button !== 0 || !canDragOut()) return;
		pressed = { x: e.clientX, y: e.clientY };
		holding = true;
		(e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
	}
	function projectMove(e: PointerEvent) {
		if (!pressed || Math.hypot(e.clientX - pressed.x, e.clientY - pressed.y) < 6) return;
		pressed = null;
		void p.dragOut({ project: true }, () => holding).finally(() => (holding = false));
	}
	function projectUp() {
		pressed = null;
		holding = false;
	}

	/** Delete on the project row takes the project out of the tree: a new, empty one in its place, after asking when this one has unsaved changes. The row takes the focus on a click itself: the macOS app's web view does not focus a button that is clicked, and the key would go nowhere. */
	function projectKey(e: KeyboardEvent) {
		if (e.key === 'F2') return startTitle();
		if ((e.key !== 'Delete' && e.key !== 'Backspace') || p.busy !== null) return;
		e.preventDefault();
		void p.newProject();
	}

	// the project's name typed over on its row: a double-click, or F2 on it (Brandon, 2026-11-17)
	let titling = $state(false);
	let newTitle = $state('');
	function startTitle() {
		if (!p.summary || p.busy !== null) return;
		newTitle = projectName(p.summary.title, p.summary.file);
		titling = true;
	}
	async function commitTitle() {
		if (!titling) return;
		titling = false;
		const to = newTitle.trim();
		if (to && to !== projectName(p.summary?.title, p.summary?.file)) await p.retitle(to);
	}
	function focusAndSelect(node: HTMLInputElement) {
		node.focus();
		node.select();
	}
</script>

<!-- what Save writes to, said as that: the path alone read as where the project came from (Brandon, 2026-11-17). An older project file is read and not written back to, so it says so. -->
{#snippet fileLine(file: string | null | undefined)}
	{#if !file}
		<span class="cdesc">Not saved yet</span>
	{:else}
		{@const old = file.endsWith('.vdyn')}
		<span class="cline" title={old ? `Opened from ${file}. Save asks for a new file: this one is not written back to.` : `Save writes to ${file}`} data-testid="project-file">
			<span class="clead">{old ? 'Opened from' : 'Saves to'}</span>
			<span class="cdesc mono"><bdi dir="ltr">{file}</bdi></span>
		</span>
	{/if}
{/snippet}


{#snippet menu(close: () => void)}
	{#each [['new', 'New Project'], ['open', 'Open'], ['import', 'Import'], ['save', 'Save'], ['save-as', 'Save As']] as const as [act, label] (act)}
		<MenuItem {label} disabled={p.fileOff !== null || (act.startsWith('save') && !p.summary)} reason={p.fileOff ?? 'No project is open.'} testid="project-menu-{act}" onclick={() => (close(), void p.fileAct(act))} />
	{/each}
	<MenuItem label="Project Details" disabled={p.fileOff !== null || !p.summary} reason={p.fileOff ?? 'No project is open.'} testid="project-menu-details" onclick={() => (close(), p.showForm('details'))} />
{/snippet}

{#snippet tools()}
	{#if p.summary}
		<span class="counts">{counted(p.summary.objects.length, 'object')}</span>
	{:else}
		<button class="btn ghost sm" data-testid="panel-open" onclick={() => p.fileAct('open')} disabled={p.fileOff !== null}>Open</button>
		<button class="btn ghost sm" data-testid="panel-import" onclick={() => p.fileAct('import')} disabled={p.fileOff !== null}>Import</button>
	{/if}
{/snippet}

<Pane id="project" testid="project-panel" {menu} {tools} {mark}>
<div class="project">
	{#if p.busy}
		<div class="busy" role="status" data-testid="project-busy">
			<span>{p.busy}</span>
			{#if fraction !== null}
				<span class="bar" aria-hidden="true"><span style="width: {(fraction * 100).toFixed(1)}%"></span></span>
				<span class="num">{Math.round(fraction * 100)}%</span>
			{/if}
		</div>
	{/if}
	{#if p.error && !p.asking}<p class="error" role="alert" data-testid="project-error">{p.error}</p>{/if}
	<ImportQuestion project={p} />
	<ImportNotes project={p} />

	{#if p.summary}
		<!-- the project itself, picked: nothing in the tree, and the action table offers the project's acts (Save, Open, Import) -->
		{#if titling}
			<div class="choice on titling">
				<input
					class="field rename"
					aria-label="New name for the project"
					data-testid="project-title-field"
					bind:value={newTitle}
					use:focusAndSelect
					onkeydown={(e) => {
						if (e.key === 'Enter') void commitTitle();
						else if (e.key === 'Escape') titling = false;
						else return;
						// the button the field stood in for takes the focus back
						void tick().then(() => document.querySelector<HTMLElement>('[data-testid="project-select"]')?.focus());
					}}
					onblur={() => void commitTitle()}
				/>
				{@render fileLine(p.summary.file)}
			</div>
		{:else}
			<button type="button" class="choice" class:on={!p.selection.objects.length} aria-pressed={!p.selection.objects.length} data-testid="project-select" title={canDragOut() ? 'The project: Save, Open, Import and the acts that take no object. Double-click to rename it. Drag it to a folder to save a copy there. Delete starts a new, empty project.' : 'The project: Save, Open, Import and the acts that take no object. Double-click to rename it. Delete starts a new, empty project.'} onclick={(e) => { p.clearSelection(); e.currentTarget.focus(); }} ondblclick={startTitle} onkeydown={projectKey} onpointerdown={projectDown} onpointermove={projectMove} onpointerup={projectUp} onpointercancel={projectUp}>
				<span class="ctitle">
					<span class="cname">{projectName(p.summary.title, p.summary.file)}</span>
					{#if p.summary.modified}<span class="unsaved" data-testid="project-unsaved">Unsaved</span>{/if}
				</span>
				{@render fileLine(p.summary.file)}
			</button>
		{/if}
		<div class="starts">
			{#if app.config.control}
				<button type="button" class="btn sm" data-testid="new-test" aria-haspopup="menu" aria-expanded={!!picking} aria-disabled={!!app.projectTests.newBlocked} title={app.projectTests.newBlocked ?? 'Start a test in this project'} onclick={(e) => { if (!app.projectTests.newBlocked) picking = picking ? null : e.currentTarget; }}>New Test</button>
			{/if}
			<button type="button" class="btn ghost sm" data-testid="tree-import" disabled={!app.analysis.isOpen || p.busy !== null} onclick={() => p.fileAct('import')}>Import</button>
		</div>
		{#each held as run (run.folder)}
			<div class="offer" data-testid="run-held">
				<p>A {app.tests.type(run.screen)?.title ?? 'test'} run is not in the project. {app.projectTests.whyWaits(run)}</p>
				<p class="cdesc mono">{run.folder}</p>
				<div class="starts">
					<button type="button" class="btn sm" data-testid="run-held-add" disabled={!app.analysis.isOpen || p.busy !== null} onclick={() => void app.projectTests.again(run.folder)}>{run.state === 'refused' ? 'Try Again' : 'Add to This Project'}</button>
					<button type="button" class="btn ghost sm" data-testid="run-held-leave" title="Take it off this list. The run stays in its folder." onclick={() => app.projectTests.letGo(run.folder)}>Leave Out</button>
				</div>
			</div>
		{/each}
		{#if specifyWork && !app.specifyShown}
			<div class="offer" data-testid="specify-offer">
				<p>This project holds {specifyWork}. The Specify workspace, where it is worked on, is turned off.</p>
				<button class="btn sm" data-testid="specify-turn-on" onclick={() => { app.showSpecify(true); app.go('specify'); }}>Turn On Specify</button>
			</div>
		{/if}
		{#if p.summary.objects.length || p.summary.tests?.length || p.summary.unresolved?.length}
			{#if p.summary.objects.length || p.summary.tests?.length}
				<ProjectTree {app} />
			{/if}
			{#if picked && app.config.control}<TestLinks {app} name={picked} />{/if}
			{#if runFolder}
				<div class="runfolder" data-testid="project-run-folder">
					<p class="cdesc mono" title={runFolder}>{runFolder}</p>
					<RunFolderActions folder={runFolder} files={app.runFiles} deletable />
				</div>
			{/if}
			{#if p.summary.unresolved?.length}
				<ul class="objects" aria-label="Unresolved references" data-testid="project-unresolved">
					{#each p.summary.unresolved as u (u.name)}
						<li class="unresolved" data-testid="unresolved-{u.name}" title="Held in {u.path}">
							<span class="oname">{u.name}</span>
							<span class="badge">{u.reason}</span>
							<span class="okind">{u.path.split(/[\\/]/).pop()}</span>
							<span class="row-actions">
								<button class="icon" data-testid="remove-{u.name}" title="Drop the reference to {u.name}" aria-label="Drop the reference to {u.name}" onclick={() => void p.remove([u.name])} disabled={p.busy !== null}>
									<Icon name="trash" size={12} />
								</button>
							</span>
						</li>
					{/each}
				</ul>
			{/if}
			{#if p.summary.unresolved?.length}
				<p class="hint" data-testid="unresolved-hint">
					Held in files that were not found or have changed. Saving keeps them; put the file back, or beside the project, and open it again.
				</p>
			{/if}
		{:else}
			<p class="muted">Empty. Import a file, or drop one on the window.</p>
		{/if}
	{:else if p.awaited}
		<p class="muted" role="status" data-testid="project-awaited">{app.analysis.isOpen ? 'Looking for the project that was open here. This can take a while when work on it is still in progress.' : 'The analysis service is not connected. The project comes back once it is.'}</p>
	{:else if !p.asking && !p.busy}
		<p class="muted">Open a project or import your own files. In the desktop app, drop them on the window.</p>
	{/if}
	{#if !app.catalog}
		<p class="muted waits">
			{#if app.catalogError}{app.catalogError}{:else if app.analysis.isOpen}Loading the catalog.{:else}Waiting for the analysis service at <span class="mono">{app.analysis.url}</span>.{/if}
		</p>
	{/if}
	<!-- at the pane's foot, its room always kept: a line that came and went between the two clicks of a double-click moved another row under the second -->
	<div class="told" class:said={!!p.notOpened} role="status"><p data-testid={p.notOpened ? 'tree-said' : undefined}>{p.notOpened ?? ''}</p></div>
</div>
</Pane>

{#if picking}
	<Popover anchor={picking} label="Test types" menu testid="new-test-menu" onclose={() => (picking = null)}>
		{#each TEST_GROUPS as g (g.id)}
			<p class="group" role="presentation">{g.title}</p>
			{#each typesIn(g.id, app.tests.types) as t (t.id)}
				<MenuItem label={t.title} disabled={!t.ready} reason="Coming" testid="new-test-{t.id}" onclick={() => ((picking = null), void app.projectTests.start(moduleOf(t.id)))} />
			{/each}
		{/each}
	</Popover>
{/if}

<style>
	.project {
		padding: 0 var(--sp-3);
	}

	.told {
		position: sticky;
		bottom: 0;
		display: flex;
		align-items: flex-end;
		min-height: 72px;
		margin: 0 calc(-1 * var(--sp-3));
		pointer-events: none;
	}

	.told p {
		flex: 1;
		margin: 0;
		padding: 0 var(--sp-3);
		color: var(--text-2);
		font-size: var(--text-xs);
	}

	.told.said p {
		padding-block: var(--sp-2);
		background: var(--bg-1);
	}


	.starts {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		margin: var(--sp-2) 0;
	}

	.starts [aria-disabled='true'] {
		opacity: 0.45;
	}

	.group {
		margin: 6px 10px 2px;
		color: var(--text-3);
		font-size: var(--text-2xs);
	}

	.waits {
		margin-top: var(--sp-3);
		overflow-wrap: anywhere;
	}

	.runfolder {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		margin: var(--sp-2) 0;
	}

	.runfolder .cdesc {
		flex-basis: 100%;
		font-size: var(--text-2xs);
		color: var(--text-3);
		word-break: break-all;
		user-select: text;
	}

	.hint {
		font-size: var(--text-xs);
		color: var(--text-4);
	}

	.busy {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		margin-bottom: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.bar {
		flex: 1;
		height: 4px;
		background: var(--bg-3);
		border-radius: 2px;
		overflow: hidden;
	}

	.bar span {
		display: block;
		height: 100%;
		background: var(--accent);
	}

	.error {
		margin-bottom: var(--sp-2);
		padding: 6px 8px;
		font-size: var(--text-xs);
		color: var(--amber-2);
		background: var(--amber-weak);
		border-left: 2px solid var(--amber-2);
		border-radius: var(--radius-sm);
	}

	.muted {
		color: var(--text-3);
		font-size: var(--text-sm);
	}

	.titling .rename {
		width: 100%;
		font-weight: 600;
	}

	.choice {
		display: flex;
		flex-direction: column;
		gap: 2px;
		width: 100%;
		padding: 8px 10px;
		text-align: left;
		background: transparent;
		border: 1px solid transparent;
		border-radius: var(--radius-md);
		color: inherit;
		font: inherit;
		cursor: pointer;
	}

	.choice:hover {
		background: var(--bg-3);
	}

	.choice.on {
		background: var(--blue-weak);
		border-color: var(--blue-line);
	}

	.ctitle {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: var(--text-sm);
		font-weight: var(--weight-medium);
		color: var(--text-1);
	}

	.cname {
		min-width: 0;
		overflow-wrap: anywhere;
	}

	.cline {
		display: flex;
		align-items: baseline;
		gap: 4px;
		min-width: 0;
	}

	.clead {
		flex: none;
		font-size: var(--text-xs);
		color: var(--text-4);
		white-space: nowrap;
	}

	.cline .cdesc {
		min-width: 0;
	}

	.cdesc {
		overflow: hidden;
		font-size: var(--text-xs);
		color: var(--text-3);
		text-overflow: ellipsis;
		white-space: nowrap;
		direction: rtl;
		text-align: left;
	}

	.unsaved {
		flex: none;
		padding: 0 5px;
		color: var(--text-2);
		font-size: var(--text-2xs);
		font-weight: var(--weight-regular);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm);
	}

	.offer {
		margin: var(--sp-2) 0;
		padding: 8px 10px;
		font-size: var(--text-xs);
		color: var(--text-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm);
	}

	.offer button {
		margin-top: 6px;
	}






	.objects {
		margin-top: var(--sp-2);
		padding-left: 10px;
		list-style: none;
		font-size: var(--text-xs);
	}

	.objects li {
		display: flex;
		align-items: baseline;
		gap: 6px;
		padding: 2px 0;
	}

	.oname {
		color: var(--text-1);
	}

	.okind {
		margin-left: auto;
		color: var(--text-4);
		white-space: nowrap;
	}

	.unresolved .oname {
		color: var(--text-3);
	}

	.row-actions {
		display: flex;
		gap: 6px;
		align-items: center;
		opacity: 0;
	}

	.objects li:hover .row-actions,
	.objects li:focus-within .row-actions {
		opacity: 1;
	}

	.row-actions .icon {
		padding: 0;
		font-size: 10px;
		color: var(--text-3);
		background: none;
		border: none;
		cursor: pointer;
	}

	.row-actions .icon:hover {
		color: var(--text-1);
	}

	.badge {
		cursor: pointer;
		background: none;
		padding: 0 4px;
		font-size: 10px;
		color: var(--amber-2);
		border: 1px solid var(--amber-line);
		border-radius: var(--radius-sm);
	}
	.counts {
		color: var(--text-3);
		font-size: var(--text-xs);
	}

</style>
