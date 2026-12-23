<script lang="ts">
	/** A verdict or a comparison as a shape and its word. Each has a shape of its own; color only follows. */
	import type { Mark } from './mimoModel';

	interface Props {
		mark: Mark;
		word: string;
	}
	let { mark, word }: Props = $props();
</script>

<span class="mk {mark}" data-mark={mark}>
	<svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true">
		{#if mark === 'pass'}
			<circle cx="7" cy="7" r="6" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M4.2 7.2l1.9 1.9 3.8-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
		{:else if mark === 'warn'}
			<path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" /><path d="M7 5.4v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /><circle cx="7" cy="10.1" r="0.85" fill="currentColor" />
		{:else if mark === 'fail'}
			<path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--status-fail-text)" stroke-width="1.6" stroke-linecap="round" />
		{:else if mark === 'compared'}
			<circle cx="5" cy="7" r="3.8" fill="none" stroke="currentColor" stroke-width="1.3" /><circle cx="9" cy="7" r="3.8" fill="none" stroke="currentColor" stroke-width="1.3" />
		{:else}
			<circle cx="7" cy="7" r="5.8" fill="none" stroke="currentColor" stroke-width="1.3" stroke-dasharray="2.4 1.8" /><path d="M4.6 7h4.8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
		{/if}
	</svg>
	<span>{word}</span>
</span>

<style>
	.mk {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		font-weight: var(--weight-strong);
		color: var(--text-1);
		white-space: nowrap;
	}

	.mk svg {
		flex: none;
	}

	.pass svg {
		color: var(--blue-2);
	}

	.warn svg,
	.fail svg {
		color: var(--amber-1);
	}
</style>
