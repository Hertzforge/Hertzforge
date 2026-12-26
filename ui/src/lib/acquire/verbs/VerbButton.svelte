<script lang="ts">
	/**
	 * One verb of a `VerbRow`. Not drawn when it does not apply; when it applies and cannot run it
	 * stays in reach of the pointer and the keyboard, and the row says why. With `iconOnly` the
	 * label is read out and shown on hover, and the icon alone is drawn.
	 */
	import type { ActionState } from '../actions';
	import { verbHint } from './verbHint.svelte';

	interface Props {
		verb: ActionState;
		label: string;
		run: () => unknown;
		testid: string;
		icon?: 'play' | 'pause' | 'reverse' | 'minus' | 'plus' | 'record' | 'cut' | 'arm' | null;
		iconOnly?: boolean;
		/** The step the run is waiting for. */
		primary?: boolean;
		/** Its request is on its way. */
		busy?: boolean;
		/** What it does, on hover while it can run. */
		does?: string;
		type?: 'button' | 'submit';
	}
	let { verb, label, run, testid, icon = null, iconOnly = false, primary = false, busy = false, does, type = 'button' }: Props = $props();

	const hint = verbHint();
	const read = () => verb;
	$effect(() => () => hint.leave(read));

	function go() {
		if (!verb.enabled) hint.show(read);
		else void run();
	}
</script>

{#if verb.visible}
	<button
		{type}
		class="btn"
		class:icon={iconOnly}
		class:primary
		class:off={!verb.enabled}
		data-testid={testid}
		aria-disabled={!verb.enabled}
		aria-label={iconOnly ? label : undefined}
		title={verb.enabled ? (does ?? (iconOnly ? label : undefined)) : undefined}
		onclick={go}
		onfocus={() => hint.show(read)}
		onmouseenter={() => hint.show(read)}
		onblur={() => hint.leave(read)}
		onmouseleave={() => hint.leave(read)}
	>
		{#if busy}
			<svg class="spin" viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M6 1.5a4.5 4.5 0 104.5 4.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>
		{:else if icon}
			<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true">
				{#if icon === 'play'}<path d="M4 2.5l7.5 4.5L4 11.5z" fill="currentColor" />
				{:else if icon === 'pause'}<rect x="3.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" /><rect x="8.2" y="2.5" width="2.6" height="9" rx="0.8" fill="currentColor" />
				{:else if icon === 'reverse'}<path d="M4 2v10M1.5 4.5L4 2l2.5 2.5M10 12V2M7.5 9.5L10 12l2.5-2.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" />
				{:else if icon === 'minus'}<path d="M2.5 7h9" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
				{:else if icon === 'plus'}<path d="M2.5 7h9M7 2.5v9" stroke="currentColor" stroke-width="2" stroke-linecap="round" />
				{:else if icon === 'record'}<circle cx="7" cy="7" r="5" fill="currentColor" />
				{:else if icon === 'cut'}<rect x="3" y="3" width="8" height="8" rx="1" fill="currentColor" />
				{:else if icon === 'arm'}<circle cx="7" cy="7" r="5" fill="none" stroke="currentColor" stroke-width="1.5" /><path d="M7 2a5 5 0 010 10z" fill="currentColor" />{/if}
			</svg>
		{/if}
		{#if !iconOnly}{label}{/if}
	</button>
{/if}

<style>
	.btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.spin {
		animation: spin 0.9s linear infinite;
	}

	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}
</style>
