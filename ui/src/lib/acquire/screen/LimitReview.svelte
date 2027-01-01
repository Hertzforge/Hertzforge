<script lang="ts">
	/**
	 * Whether each limited channel's limit will hold the drive down, as the service predicts it once
	 * the structure is identified: its mark (a symbol and a word) and its sentence. Nothing is drawn
	 * for a test without limits.
	 */
	import type { LimitRow } from '$lib/protocol/types';
	import ReviewMark from './ReviewMark.svelte';

	interface Props {
		limits: LimitRow[] | null | undefined;
		testid?: string;
	}
	let { limits, testid = 'limit-review' }: Props = $props();

	const name = (r: LimitRow) => (r.channel === null ? r.description : `Channel ${r.channel}${r.description && r.description !== `Channel ${r.channel}` ? `, ${r.description}` : ''}`);
</script>

{#if limits?.length}
	<ul aria-label="Limits" data-testid={testid}>
		{#each limits as r, i (i)}
			<li class="aq-small" data-channel={r.channel} data-mark={r.mark}><strong>{name(r)}</strong> <ReviewMark mark={r.mark} /> {r.words}.</li>
		{/each}
	</ul>
{/if}

<style>
	ul {
		margin: 0;
		padding: 0;
		list-style: none;
		display: grid;
		gap: 4px;
	}
</style>
