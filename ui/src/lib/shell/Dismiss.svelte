<script lang="ts">
	/** Puts a notice away for good: the X, last in the notice. It discards what was said; it never folds a thing that can be opened again. */
	import Icon from './Icon.svelte';

	interface Props {
		onclick: () => void;
		testid?: string;
	}
	let { onclick, testid }: Props = $props();
</script>

<button type="button" class="btn ghost icon sm" {onclick} data-testid={testid} aria-label="Dismiss" title="Dismiss"><Icon name="close" size={14} /></button>
