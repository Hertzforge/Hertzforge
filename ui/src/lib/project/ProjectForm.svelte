<script lang="ts">
	/**
	 * The project's form: a new project (`new`), what this one says of its article, its operator and its
	 * units (`details`), or the name and the file the first save of a project nobody named asks for
	 * (`name`). Everything but the name may be left empty. The landing page has it as its card, and the
	 * File menu in a box (`ProjectFormBox`).
	 */
	import { tick, untrack } from 'svelte';
	import type { AppState } from '$lib/app/state.svelte';
	import { unitsLong, unitsSaid } from '$lib/app/unitNames';
	import { projectName } from './names';
	import { folderOf } from './recent';

	interface Props {
		app: AppState;
		kind: 'new' | 'details' | 'name';
		/** The id of the form's heading, for the box it is in. */
		heading?: string;
	}
	let { app, kind, heading = 'project-form-title' }: Props = $props();

	const p = $derived(app.project);
	const TITLES = { new: 'New Project', details: 'Project Details', name: 'Name the Project' } as const;
	const DOES = { new: 'Create Project', details: 'Update Details', name: 'Save Project' } as const;

	// the form starts from what is known as it opens, and is the person's from then on
	const from = untrack(() => {
		const now = kind === 'details' ? app.project.summary : null;
		const title = projectName(app.project.summary?.title, app.project.summary?.file);
		return {
			title: now && title !== 'Project' ? title : '',
			folder: kind !== 'details' && app.project.recent[0] && !app.config.mock ? folderOf(app.project.recent[0].path) : '',
			units: now?.units ?? app.units.name ?? '',
			article: now?.details?.article ?? '',
			part_number: now?.details?.part_number ?? '',
			serial_number: now?.details?.serial_number ?? '',
			operator: now ? (now.details?.operator ?? '') : (app.person.name ?? ''),
			notes: now?.details?.notes ?? ''
		};
	});
	let title = $state(from.title);
	let folder = $state(from.folder);
	let units = $state(from.units);
	let article = $state(from.article);
	let part_number = $state(from.part_number);
	let serial_number = $state(from.serial_number);
	let operator = $state(from.operator);
	let notes = $state(from.notes);
	let tried = $state(false);
	let nameField = $state<HTMLInputElement | null>(null);

	// the service says its units once it is connected, which may be after the page has opened
	$effect(() => {
		if (!untrack(() => units) && app.units.name) units = app.units.name;
	});

	/** Why the name will not do, or null. A project that has none keeps none until it is given one. */
	const nameWrong = $derived.by(() => {
		if (!title.trim()) return kind === 'details' && p.unnamed ? null : 'Give the project a name.';
		return title.trim() === 'Project' ? 'Give it a name of its own: every project nobody named is called Project.' : null;
	});
	const refused = $derived(p.formRefused);
	const waits = $derived(!app.analysis.isOpen ? 'The analysis service is not ready yet. It is what makes the project.' : null);
	const file = $derived(`${title.trim() || 'the project'}.hforge`);

	async function submit(e: SubmitEvent) {
		e.preventDefault();
		tried = true;
		if (nameWrong) {
			nameField?.focus();
			return;
		}
		if (waits || p.busy !== null) return;
		const given = { title, folder, units: units || null, details: { article, part_number, serial_number, operator, notes } };
		const done = kind === 'new' ? await p.create(given) : kind === 'details' ? await p.setDetails(given) : await p.nameAndSave(title, folder);
		if (done) return;
		await tick();
		if (p.formRefused?.taken) nameField?.focus();
	}

	async function browse() {
		const picked = await p.chooseFolder(folder);
		if (picked) folder = picked;
	}
</script>

<form class="pform" onsubmit={submit} aria-labelledby={heading} novalidate data-testid="project-form" data-kind={kind}>
	<h2 id={heading}>{TITLES[kind]}</h2>
	<label class="fld">
		<span>Name</span>
		<input class="field" data-first bind:value={title} bind:this={nameField} required aria-invalid={tried && !!nameWrong} aria-describedby={tried && nameWrong ? `${heading}-name` : undefined} autocomplete="off" spellcheck="false" data-testid="project-form-name" />
	</label>
	{#if tried && nameWrong}<p class="wrong" id="{heading}-name" role="alert" data-testid="project-form-name-wrong">{nameWrong}</p>{/if}

	{#if kind !== 'details'}
		<div class="fld">
			<label for="{heading}-folder">Save In</label>
			<div class="with">
				<input id="{heading}-folder" class="field" bind:value={folder} aria-describedby="{heading}-where" placeholder="A folder on this computer" autocomplete="off" spellcheck="false" data-testid="project-form-folder" />
				{#if p.canBrowse}<button type="button" class="btn sm" disabled={!app.analysis.isOpen} data-testid="project-form-browse" onclick={() => void browse()}>Browse</button>{/if}
			</div>
			<p class="hint" id="{heading}-where" data-testid="project-form-where">
				{#if folder.trim()}Creates {file} now, so your work is on disk from the start.
				{:else if kind === 'new'}Left empty, no file is made yet, and the first save asks where it goes.
				{:else}Left empty, where it goes is asked for next.{/if}
			</p>
		</div>
	{/if}

	{#if kind !== 'name'}
		{#if app.units.systems.length}
			<label class="fld">
				<span>Display Units</span>
				<select class="field" bind:value={units} data-testid="project-form-units">
					{#each app.units.systems as name (name)}<option value={name} title={unitsLong(name)}>{unitsSaid(name)}</option>{/each}
				</select>
			</label>
		{/if}
		<fieldset>
			<legend>Test Article <span>optional</span></legend>
			<label class="fld"><span>Article</span><input class="field" bind:value={article} autocomplete="off" data-testid="project-form-article" /></label>
			<div class="two">
				<label class="fld"><span>Part Number</span><input class="field" bind:value={part_number} autocomplete="off" spellcheck="false" data-testid="project-form-part" /></label>
				<label class="fld"><span>Serial Number</span><input class="field" bind:value={serial_number} autocomplete="off" spellcheck="false" data-testid="project-form-serial" /></label>
			</div>
		</fieldset>
		<fieldset>
			<legend>Station <span>optional</span></legend>
			<label class="fld"><span>Operator</span><input class="field" bind:value={operator} autocomplete="name" data-testid="project-form-operator" /></label>
			<label class="fld"><span>Notes</span><textarea class="field" rows="2" bind:value={notes} data-testid="project-form-notes"></textarea></label>
			<p class="hint">The article and the operator fill the run record of a new test where it says nothing. Runs already made keep what they say.</p>
		</fieldset>
	{/if}

	{#if refused}
		<div class="wrong box" role="alert" data-testid="project-form-refused">
			<p>{refused.words}</p>
			{#if refused.taken}{@const taken = refused.taken}<button type="button" class="btn sm" data-testid="project-form-open-taken" onclick={() => { p.closeForm(); void p.open(taken); }}>Open That File</button>{/if}
		</div>
	{/if}
	{#if waits}<p class="hint" role="status" data-testid="project-form-waits">{waits}</p>{/if}
	<div class="acts">
		<button type="button" class="btn ghost" data-testid="project-form-cancel" onclick={() => p.closeForm()}>Cancel</button>
		<button type="submit" class="btn primary" disabled={!!waits || p.busy !== null} data-testid="project-form-submit">{DOES[kind]}</button>
	</div>
</form>

<style>
	.pform {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	h2 {
		font-size: var(--text-lg);
		font-weight: var(--weight-strong);
	}

	.fld {
		display: flex;
		flex-direction: column;
		gap: var(--sp-1);
		min-width: 0;
		color: var(--text-2);
		font-size: var(--text-xs);
	}

	.with {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
	}

	.two {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr));
		gap: var(--sp-3);
	}

	textarea.field {
		height: auto;
		padding: 6px 8px;
		resize: vertical;
	}

	fieldset {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
		margin: 0;
		padding: 0;
		border: 0;
	}

	legend {
		margin-bottom: var(--sp-2);
		padding: 0;
		color: var(--text-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
	}

	legend span {
		color: var(--text-3);
		font-weight: var(--weight-regular);
	}

	.hint {
		margin: 0;
		color: var(--text-3);
		font-size: var(--text-xs);
		overflow-wrap: anywhere;
	}

	.wrong {
		margin: 0;
		color: var(--amber-2);
		font-size: var(--text-xs);
	}

	.wrong.box {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: var(--sp-2);
		padding: 6px 8px;
		color: var(--text-1);
		border: 1px solid var(--amber-line);
		border-left-width: 3px;
		border-radius: var(--radius-sm);
		overflow-wrap: anywhere;
	}

	.acts {
		display: flex;
		justify-content: flex-end;
		gap: var(--sp-2);
	}
</style>
