<script lang="ts">
	/** A state of the series or of one step, as a shape. Its word is always beside it; color only follows. */
	import type { StateMark, StepMark } from './seriesWords';

	interface Props {
		mark: StateMark | StepMark;
		/** A waiting step's number, inside its circle. */
		n?: number;
		size?: number;
	}
	let { mark, n, size = 20 }: Props = $props();
</script>

<svg class={mark} data-mark={mark} viewBox="0 0 20 20" width={size} height={size} aria-hidden="true">
	{#if mark === 'pending' || mark === 'none'}
		<circle cx="10" cy="10" r="8.3" fill="none" stroke="currentColor" stroke-width="1.3" stroke-dasharray={mark === 'none' ? '3 2.6' : undefined} />
		{#if n !== undefined}<text x="10" y="13.4" text-anchor="middle" font-size="9.5" font-weight="600" fill="currentColor">{n}</text>{/if}
	{:else if mark === 'running'}
		<circle cx="10" cy="10" r="8.3" fill="none" stroke="currentColor" stroke-width="1.6" /><path d="M7.6 6l6.2 4-6.2 4z" fill="currentColor" />
	{:else if mark === 'ready'}
		<circle cx="10" cy="10" r="8.3" fill="none" stroke="currentColor" stroke-width="1.6" /><path d="M7.6 6l6.2 4-6.2 4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
	{:else if mark === 'stopping'}
		<path d="M3 5h14l-7 11z" fill="currentColor" />
	{:else if mark === 'done'}
		<circle cx="10" cy="10" r="9" fill="currentColor" /><path d="M5.8 10.3l2.8 2.8 5.6-5.9" fill="none" stroke="var(--bg-1)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" />
	{:else if mark === 'stopped'}
		<path d="M6.3 1.2h7.4l5.1 5.1v7.4l-5.1 5.1H6.3l-5.1-5.1V6.3z" fill="currentColor" /><rect x="6.4" y="5.8" width="2.5" height="8.4" rx="0.7" fill="var(--bg-1)" /><rect x="11.1" y="5.8" width="2.5" height="8.4" rx="0.7" fill="var(--bg-1)" />
	{:else if mark === 'sign'}
		<rect x="1.8" y="1.8" width="16.4" height="16.4" rx="3" fill="none" stroke="currentColor" stroke-width="1.5" /><path d="M5.4 14.4l.7-2.8 6.3-6.3 2.1 2.1-6.3 6.3zM11 15h4" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linejoin="round" stroke-linecap="round" />
	{:else if mark === 'left_out'}
		<circle cx="10" cy="10" r="8.3" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M4.3 15.7L15.7 4.3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
	{:else}
		<rect x="3" y="3" width="14" height="14" rx="2" fill="currentColor" />
	{/if}
</svg>

<style>
	svg {
		flex: none;
		color: var(--text-3);
	}

	.running,
	.ready,
	.done,
	.sign {
		color: var(--blue-2);
	}

	.stopped,
	.stopping {
		color: var(--amber-1);
	}

	.running path {
		animation: pulse 1.2s ease-in-out infinite;
	}

	@keyframes pulse {
		50% {
			opacity: 0.35;
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.running path {
			animation: none;
		}
	}
</style>
