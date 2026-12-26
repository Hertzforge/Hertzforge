<script lang="ts">
	/** The workspace rail, the app's version at its foot. Alt plus 1 to 9 jumps to the first nine; arrow keys move between items. */
	import type { WorkspaceInfo } from '$lib/app/workspaces';
	import type { Workspace } from '$lib/protocol/types';
	import AppVersion from './AppVersion.svelte';
	import Icon from './Icon.svelte';

	interface Props {
		/** The workspaces this shell offers (`AppState.workspaces`). */
		workspaces: WorkspaceInfo[];
		current: Workspace;
		onselect: (ws: Workspace) => void;
		/** Whether Specify is shown, for the menu at the foot, and what turns it on or off. */
		specify: boolean;
		onspecify: (on: boolean) => void;
	}

	let { workspaces, current, onselect, specify, onspecify }: Props = $props();
	let nav: HTMLElement;

	function onKey(e: KeyboardEvent) {
		if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
		const buttons = [...nav.querySelectorAll<HTMLButtonElement>('button')];
		const i = buttons.indexOf(document.activeElement as HTMLButtonElement);
		if (i < 0) return;
		e.preventDefault();
		buttons[(i + (e.key === 'ArrowDown' ? 1 : buttons.length - 1)) % buttons.length].focus();
	}
</script>

<div class="rail">
	<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
	<nav class="items" aria-label="Workspaces" bind:this={nav} onkeydown={onKey}>
		{#each workspaces as w, i (w.id)}
			<button
				class="item"
				data-testid="rail-{w.id}"
				class:active={w.id === current}
				aria-current={w.id === current ? 'page' : undefined}
				title="{w.title}{i < 9 ? ` (Alt+${i + 1})` : ''}: {w.summary}"
				onclick={() => onselect(w.id)}
			>
				<span class="ico"><Icon name={w.icon ?? w.id} size={20} /></span>
				<span class="lbl">{w.rail}</span>
			</button>
		{/each}
	</nav>
	<AppVersion {specify} {onspecify} />
</div>

<style>
	.rail {
		display: flex;
		flex-direction: column;
		width: var(--rail-width);
		min-height: 0;
		background: var(--bg-1);
		border-right: 1px solid var(--line-1);
	}

	/* a short window scrolls the workspaces and keeps the version in sight */
	.items {
		display: flex;
		flex: 1;
		flex-direction: column;
		gap: 2px;
		min-height: 0;
		padding: var(--sp-2) 6px;
		overflow-y: auto;
	}

	.item {
		position: relative;
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 4px;
		padding: 9px 2px 8px;
		color: var(--text-3);
		background: transparent;
		border: 0;
		border-radius: var(--radius-md);
		transition:
			color var(--dur-fast) var(--ease),
			background var(--dur-fast) var(--ease);
	}

	.item:hover {
		color: var(--text-1);
		background: var(--bg-3);
	}

	.item.active {
		color: var(--text-1);
		background: var(--bg-3);
	}

	.item.active::before {
		content: '';
		position: absolute;
		left: -6px;
		top: 10px;
		bottom: 10px;
		width: 3px;
		background: var(--blue-2);
		border-radius: 0 2px 2px 0;
	}

	.item.active .ico {
		color: var(--blue-2);
	}

	.ico {
		display: inline-flex;
	}

	.lbl {
		max-width: 72px;
		font-size: 10.5px;
		font-weight: var(--weight-medium);
		line-height: 1.2;
		text-align: center;
	}
</style>
