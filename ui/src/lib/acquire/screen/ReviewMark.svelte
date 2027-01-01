<script lang="ts">
	/**
	 * One mark of an identification review: a symbol, a word and a color of its own lightness, so it
	 * reads without the color. Dead and Abort are solid, the rest outlined.
	 */
	import type { ReviewMark } from '$lib/protocol/types';
	import { MARK_WORDS } from './identification';

	interface Props {
		mark: ReviewMark;
		word?: boolean;
	}
	let { mark, word = true }: Props = $props();
</script>

{#if mark !== 'plain'}
	<span class="mark {mark}" data-mark={mark}>
		<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true">
			{#if mark === 'ok'}
				<path d="M2.5 7.3l2.8 2.8 6-6.3" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" />
			{:else if mark === 'alarm'}
				<path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
				<path d="M7 5.4v3" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" />
				<circle cx="7" cy="10.1" r="0.85" fill="currentColor" />
			{:else if mark === 'abort'}
				<path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="none" stroke="currentColor" stroke-width="1.4" />
				<path d="M5 5l4 4M9 5l-4 4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" />
			{:else if mark === 'dead'}
				<circle cx="7" cy="7" r="5.4" fill="none" stroke="currentColor" stroke-width="1.5" />
				<path d="M3.2 10.8l7.6-7.6" stroke="currentColor" stroke-width="1.5" />
			{:else if mark === 'limiting'}
				<path d="M2 3h10" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" />
				<path d="M7 12V5.6M4.4 8L7 5.4 9.6 8" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
			{:else}
				<circle cx="7" cy="7" r="5.6" fill="none" stroke="currentColor" stroke-width="1.3" />
				<path d="M5.4 5.6a1.7 1.7 0 113 1.1c-.6.6-1.3.8-1.3 1.7" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" />
				<circle cx="7.1" cy="10.2" r="0.8" fill="currentColor" />
			{/if}
		</svg>
		{#if word}{MARK_WORDS[mark]}{:else}<span class="visually-hidden">{MARK_WORDS[mark]}</span>{/if}
	</span>
{/if}

<style>
	.mark {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		padding: 1px 6px 1px 4px;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		white-space: nowrap;
		border: 1px solid transparent;
		border-radius: 3px;
	}

	svg {
		flex: none;
	}

	.ok {
		color: var(--review-ok);
	}

	.alarm {
		color: var(--review-alarm);
		border-color: currentColor;
	}

	.check {
		color: var(--text-1);
		border-color: var(--line-3);
		border-style: dashed;
	}

	.limiting {
		color: var(--review-limiting);
		border-color: currentColor;
		border-style: dotted;
	}

	.abort,
	.dead {
		color: var(--review-stop-text);
		background: var(--review-stop);
	}
</style>
