<script lang="ts">
	/**
	 * The foot of the rail: the version this is and, in the desktop app, whether a newer one is
	 * published, as the check at startup found. It only says so: there is nothing to press. Until
	 * the updater answers, and when it gives no answer (a closed network, a browser with no
	 * updater), only the version is shown: the app never says it is up to date without being told.
	 */
	import { onMount } from 'svelte';
	import { version } from '../../../package.json';
	import { publishedAtStartup, type Published } from './updates';

	let found = $state<Published>(null);
	onMount(() => void publishedAtStartup().then((answer) => (found = answer)));
</script>

<div class="foot">
	<span class="version" data-testid="app-version">v{version}</span>
	{#if found}
		<span class="status" class:newer={found === 'newer'} data-testid="app-update">{found === 'newer' ? 'New Version Available' : 'Up to Date'}</span>
	{/if}
</div>

<style>
	/* small, and close in the window's corner; the longer line has to fit the rail on one line */
	.foot {
		display: flex;
		flex: none;
		flex-direction: column;
		align-items: center;
		padding: 4px 2px 3px;
		border-top: 1px solid var(--line-1);
		font-size: 6.5px;
		line-height: 1.2;
	}

	.version {
		color: var(--text-3);
		font-variant-numeric: tabular-nums;
	}

	.status {
		padding: 1px 0;
		color: var(--version-current);
		font-weight: var(--weight-medium);
		white-space: nowrap;
	}

	.status.newer {
		color: var(--version-newer);
	}
</style>
