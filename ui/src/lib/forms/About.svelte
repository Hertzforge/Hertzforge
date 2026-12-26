<script lang="ts">
	/** What an operation does, over its form: a long account as its first sentence, the rest unfolded on a press, so that the fields under it are in sight. */
	import { opened } from './told';

	interface Props {
		summary: string;
	}
	let { summary }: Props = $props();
	const parts = $derived(opened(summary));
</script>

<div class="about">
	<p>{parts[0]}</p>
	{#if parts[1]}<details><summary>More about this</summary>{parts[1]}</details>{/if}
</div>

<style>
	.about {
		margin-bottom: var(--sp-3);
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	p {
		margin: 0;
	}
	details {
		margin-top: 4px;
	}
	summary {
		cursor: pointer;
	}
</style>
