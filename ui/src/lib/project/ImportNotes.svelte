<script lang="ts">
	/** What is said of the files brought in, opened or saved, until it is put away or another project is opened. */
	import type { ProjectState } from '$lib/app/state.svelte';
	import Dismiss from '$lib/shell/Dismiss.svelte';
	import { foldedNotes, saidOf } from './importNotes';

	let { project }: { project: ProjectState } = $props();

	/** The ones in sight; the service gives what has to be looked at first, and the last file read leads. */
	const FEW = 2;
	const notes = $derived(foldedNotes(saidOf(project)));
	// one line folded away takes the room it would have
	const shown = $derived(notes.length > FEW + 1 ? FEW : notes.length);
</script>

{#if notes.length}
	<div class="notes" role="status" data-testid="import-notes">
		<strong>About the files read</strong>
		<ul>
			{#each notes.slice(0, shown) as note, i (i)}<li>{note}</li>{/each}
		</ul>
		{#if notes.length > shown}
			<details data-testid="import-notes-more">
				<summary>{notes.length - shown} more notes</summary>
				<ul>
					{#each notes.slice(shown) as note, i (i)}<li>{note}</li>{/each}
				</ul>
			</details>
		{/if}
		<div class="end"><Dismiss testid="import-notes-close" onclick={() => ((project.importNotes = []), (project.exportNote = null))} /></div>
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
	.end {
		display: flex;
		justify-content: flex-end;
	}
	ul {
		margin: 4px 0;
		padding-left: 16px;
	}
	/* the ones in sight are whole; those opened scroll */
	details ul {
		max-height: 14em;
		overflow-y: auto;
	}
	summary {
		padding: 2px 0;
		color: var(--text-2);
		cursor: pointer;
	}
</style>
