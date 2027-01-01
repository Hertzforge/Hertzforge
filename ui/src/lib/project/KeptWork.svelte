<script lang="ts">
	/**
	 * The work kept from sessions that ended without a save, each with what may be done with it: on the
	 * landing page as a card, and over the packages as a notice. Each project's latest copy is a row; its
	 * older ones, and those of more projects than `ROWS`, are in a section to open.
	 */
	import type { AppState } from '$lib/app/state.svelte';
	import { keptAt, latestOfEach, sameWork } from '$lib/shell/notices';
	import Section from '$lib/shell/pane/Section.svelte';
	import { projectName } from './names';

	interface Props {
		app: AppState;
		/** Drawn as the landing page's card. */
		card?: boolean;
	}
	let { app, card = false }: Props = $props();

	const ROWS = 2;
	const p = $derived(app.project);
	const waiting = $derived(p.recovery.filter((r) => !p.putOff?.includes(r.id)));
	const latest = $derived(latestOfEach(waiting).slice(0, ROWS));
	const older = $derived(waiting.filter((r) => !latest.includes(r)));
	let olderOpen = $state(false);
	/** A project nobody named is the project. */
	const called = (title: string, file: string | null) => {
		const said = projectName(title, file);
		return said === 'Project' ? 'the project' : said;
	};
</script>

{#snippet kept(r: (typeof waiting)[number])}
	<div class="kept" class:card role="alert" data-testid="notice-recovery">
		<strong>{#if r.agent}The agent {r.agent} changed {called(r.title, r.file)} and did not save it.{:else}Work on {called(r.title, r.file)} was not saved.{/if}</strong>
		<span>A copy was kept {keptAt(r.at)}{r.file ? (r.saved_since ? '' : `, newer than ${r.file}`) : ', of a project that was never saved'}.{r.by ? ` By ${r.by}.` : ''}{r.last_step ? ` The last step in it: ${r.last_step}.` : ''}{r.saved_since ? ` The file was saved after this copy was kept, ${keptAt(r.saved_since)}: restoring the copy leaves out what was saved since.` : ''}</span>
		<span class="acts">
			<button class="btn sm" class:primary={!card} disabled={!app.analysis.isOpen || p.busy !== null} data-testid="recovery-restore" onclick={() => void p.restore(r.id)}>Restore {r.agent ? "the Agent's Changes" : 'the Work'} From {keptAt(r.at, true)}</button>
			<button class="btn sm" class:ghost={card} disabled={!app.analysis.isOpen || p.busy !== null} onclick={() => void p.discardRecovery(r.id)}>Discard It</button>
			<button class="btn ghost sm" title="The copy is kept, and asked about again when this page is next opened" data-testid="recovery-later" onclick={() => (p.putOff = [...p.putOff, ...sameWork(p.recovery, r).map((each) => each.id)])}>Not Now</button>
		</span>
	</div>
{/snippet}

{#each latest as r (r.id)}{@render kept(r)}{/each}
{#if older.length}
	<div class="older" class:card>
		<Section summary="{older.length} Older {older.length === 1 ? 'Copy' : 'Copies'}" bind:open={olderOpen} testid="recovery-older">
			{#if olderOpen}{#each older as r (r.id)}{@render kept(r)}{/each}{/if}
		</Section>
	</div>
{/if}

<style>
	.kept {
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

	.kept.card {
		flex-direction: column;
		align-items: flex-start;
		padding: var(--sp-3) var(--sp-4);
		background: none;
		border: 1px solid var(--amber-line);
		border-left: 3px solid var(--amber-2);
		border-radius: var(--radius-lg);
	}

	.kept > span:not(.acts) {
		flex: 1 1 320px;
		min-width: 0;
		overflow-wrap: anywhere;
	}

	.kept.card > span:not(.acts) {
		flex: none;
		max-width: 100%;
		color: var(--text-2);
	}

	.acts {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}

	.older {
		padding: 2px var(--sp-4);
		border-bottom: 1px solid var(--line-2);
	}

	.older.card {
		padding: 0;
		border: 0;
	}
</style>
