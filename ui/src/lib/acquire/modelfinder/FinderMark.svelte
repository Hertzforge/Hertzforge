<script lang="ts">
	/** The Model Finder's marks: the shared ones, and an arrow that turns back to its line for an article still on its way back. */
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import type { Mark } from './finderWords';

	interface Props {
		mark: Mark;
		word: string;
	}
	let { mark, word }: Props = $props();
</script>

{#if mark === 'returning'}
	<span class="mk" data-mark={mark}>
		<svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true">
			<path d="M1.5 12.6h11" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" /><path d="M2.5 2.2h4a3 3 0 0 1 3 3v4.2M7.2 7.4l2.3 2.3 2.3-2.3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" />
		</svg>
		<span>{word}</span>
	</span>
{:else}<MimoModelMark {mark} {word} />{/if}

<style>
	.mk {
		display: inline-flex;
		align-items: center;
		gap: 5px;
		font-weight: var(--weight-strong);
		color: var(--text-1);
		white-space: nowrap;
	}

	svg {
		flex: none;
		color: var(--blue-2);
	}
</style>
