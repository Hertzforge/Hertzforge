<script lang="ts">
	/** What is said of the files brought in, opened or saved, until it is put away or another project is opened. */
	import type { ProjectState } from '$lib/app/state.svelte';
	import { foldedNotes } from './importNotes';

	let { project }: { project: ProjectState } = $props();
</script>

{#if project.importNotes.length}
	<div class="notes" role="status" data-testid="import-notes">
		<strong>About the files read</strong>
		<ul>
			{#each foldedNotes(project.importNotes) as note, i (i)}<li>{note}</li>{/each}
		</ul>
		<button class="btn ghost sm" type="button" data-testid="import-notes-close" onclick={() => (project.importNotes = [])}>Put away</button>
	</div>
{/if}

<style>
	.notes {
		margin-bottom: var(--sp-2);
		padding: 6px 8px;
		font-size: var(--text-xs);
		color: var(--text-1);
		background: var(--bg-2);
		border-left: 2px solid var(--line-3);
		border-radius: var(--radius-sm);
		overflow-wrap: anywhere;
	}
	ul {
		max-height: 24em;
		margin: 4px 0;
		padding-left: 16px;
		overflow-y: auto;
	}
</style>
