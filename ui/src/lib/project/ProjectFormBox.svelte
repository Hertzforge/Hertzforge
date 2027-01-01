<script lang="ts">
	/** The project's form over the packages: File > New Project, Project Details, and the name a first save asks for. Never over a live run (`ProjectState.showForm`). */
	import type { AppState } from '$lib/app/state.svelte';
	import { trapFocus } from '$lib/shell/trapFocus';
	import ProjectForm from './ProjectForm.svelte';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();
	const kind = $derived(app.project.form);
</script>

{#if kind}
	{#key kind}
		<div class="scrim"></div>
		<div class="box" role="dialog" aria-modal="true" aria-labelledby="project-box-title" data-testid="project-form-box" use:trapFocus={{ close: () => app.project.closeForm() }}>
			<ProjectForm {app} {kind} heading="project-box-title" />
		</div>
	{/key}
{/if}

<style>
	.scrim {
		position: fixed;
		inset: 0;
		z-index: 40;
		background: var(--scrim);
	}

	.box {
		position: fixed;
		z-index: 41;
		top: 8vh;
		left: 50%;
		width: min(520px, calc(100vw - 32px));
		max-height: 84vh;
		overflow-y: auto;
		transform: translateX(-50%);
		padding: var(--sp-5);
		background: var(--bg-1);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-lg);
		box-shadow: var(--shadow-pop);
	}
</style>
