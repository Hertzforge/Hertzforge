<script lang="ts">
	/**
	 * In a run's controls: the test of the project the run is in, and, once it has ended, that it was
	 * added or why it was not. It is read and never waited for: no verb here depends on it.
	 */
	import { runInProject } from './runInProject.svelte';

	interface Props {
		/** The test's store, as the run verbs are given it. */
		host: object;
	}
	let { host }: Props = $props();

	const project = runInProject();
	const test = $derived(project?.testLine(host) ?? null);
	const told = $derived(project?.runLine(host) ?? null);
</script>

{#if test}<p class="test" data-testid="run-test">{test}</p>{/if}
{#if test || told}
	<div class="told" role="status" data-testid="run-in-project" data-tone={told?.tone}>
		{#if told}
			<p>{#if told.tone === 'warn'}<strong>Not Added.</strong>{' '}{/if}{told.text}</p>
			{#if told.again}<button type="button" class="btn sm" data-testid="run-add-again" onclick={told.again.act}>{told.again.label}</button>{/if}
		{/if}
	</div>
{/if}

<style>
	.test,
	.told p {
		margin: 0;
		font-size: var(--text-xs);
	}

	.test {
		color: var(--text-1);
	}

	.told {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
		align-items: center;
		color: var(--text-2);
	}

	.told:empty {
		display: none;
	}
</style>
