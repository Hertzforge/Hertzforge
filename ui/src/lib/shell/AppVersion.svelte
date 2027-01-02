<script lang="ts">
	/**
	 * The foot of the rail: the version this is, with a mark beside it once the updater has
	 * answered, a check when this is the version published and an up arrow when a newer one is.
	 * The app asks at launch only when the person has turned that on, in the menu the version
	 * opens; otherwise the mark comes only from Check for Updates. Until the updater
	 * answers, and when it gives no answer (a closed network, a browser), the version stands alone:
	 * the app never says it is up to date without being told.
	 *
	 * The menu also holds the switch that shows the Specify workspace, so the version opens it in a
	 * browser too, without the updater's part.
	 */
	import { onMount } from 'svelte';
	import { version } from '../../../package.json';
	import { agentsShown, isAgentsClick } from '$lib/agent/shown.svelte';
	import Icon from './Icon.svelte';
	import { checkForUpdates, checksOnLaunch, hasUpdater, onPublished, publishedAtLaunch, setChecksOnLaunch, type Published } from './updates';

	interface Props {
		specify: boolean;
		onspecify: (on: boolean) => void;
	}
	let { specify, onspecify }: Props = $props();

	const desktop = hasUpdater();
	let found = $state<Published>(null);
	let onLaunch = $state(checksOnLaunch());
	let open = $state(false);
	let foot: HTMLDivElement;
	/** What the click that turns agent controls on or off did, for a moment. */
	let said = $state<string | null>(null);
	let saidTimer: ReturnType<typeof setTimeout> | undefined;

	onMount(() => {
		const stop = onPublished((answer) => (found = answer));
		void publishedAtLaunch();
		return () => {
			stop();
			clearTimeout(saidTimer);
		};
	});

	function clicked(e: MouseEvent) {
		if (!isAgentsClick(e)) {
			open = !open;
			return;
		}
		open = false;
		agentsShown.set(!agentsShown.on);
		said = agentsShown.on ? 'Agent controls on' : 'Agent controls off';
		clearTimeout(saidTimer);
		saidTimer = setTimeout(() => (said = null), 2500);
	}

	const mark = $derived(
		found === 'newer'
			? { icon: 'update' as const, words: 'A newer version is published: Check for Updates installs it' }
			: found === 'current'
				? { icon: 'check' as const, words: 'Up to date: this is the version published' }
				: null
	);

	function setOnLaunch(on: boolean) {
		onLaunch = on;
		void setChecksOnLaunch(on);
	}
</script>

<svelte:window
	onclick={(e) => open && !foot.contains(e.target as Node) && (open = false)}
	onkeydown={(e) => open && e.key === 'Escape' && (open = false)}
/>

<div class="foot" bind:this={foot}>
	<button
		class="version"
		data-testid="app-version"
		aria-expanded={open}
		title={mark ? `v${version}. ${mark.words}.` : `v${version}. Click for ${desktop ? 'updates and options' : 'options'}.`}
		onclick={clicked}
	>
		v{version}
		{#if mark}
			<span class="mark {found}" data-testid="app-update" data-found={found} aria-label={mark.words}><Icon name={mark.icon} size={9} /></span>
		{/if}
	</button>
	{#if said}<div class="menu" role="status" data-testid="agents-said">{said}</div>{/if}
	{#if open}
		<div class="menu" data-testid="app-update-menu">
			<label title="Service lives, and the specifications derived from them step by step. Untick to take it out of the list.">
				<input type="checkbox" data-testid="show-specify" checked={specify} onchange={(e) => onspecify(e.currentTarget.checked)} />
				Show the Specify workspace
			</label>
			{#if desktop}
				<label>
					<input type="checkbox" data-testid="app-update-on-launch" checked={onLaunch} onchange={(e) => setOnLaunch(e.currentTarget.checked)} />
					Check for updates on launch
				</label>
				<button class="btn" onclick={() => ((open = false), void checkForUpdates())}>Check for Updates Now</button>
			{/if}
		</div>
	{/if}
</div>

<style>
	/* small, and close in the window's corner */
	.foot {
		position: relative;
		display: flex;
		flex: none;
		justify-content: center;
		padding: 4px 1px 3px;
		border-top: 1px solid var(--line-1);
		font-size: 9px;
		line-height: 1.2;
	}

	.version {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		padding: 1px 3px;
		color: var(--text-3);
		background: none;
		border: none;
		border-radius: 3px;
		font: inherit;
		font-variant-numeric: tabular-nums;
	}

	button.version {
		cursor: pointer;
	}

	button.version:hover {
		color: var(--text-2);
		background: var(--bg-2);
	}

	.mark {
		display: inline-flex;
		stroke-width: 2;
	}

	.mark.current {
		color: var(--version-current);
	}

	.mark.newer {
		color: var(--version-newer);
	}

	.menu {
		position: absolute;
		left: 4px;
		bottom: calc(100% + 4px);
		z-index: 20;
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		width: max-content;
		padding: var(--sp-2) var(--sp-3);
		color: var(--text-1);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: 6px;
		box-shadow: var(--shadow-pop);
		font-size: var(--text-sm);
	}

	.menu label {
		display: flex;
		align-items: center;
		gap: 6px;
		white-space: nowrap;
	}
</style>
