<script lang="ts">
	/** Beside a field that asks for a name and has none: one press puts in who is at the station. */
	import { getApp } from '$lib/app/state.svelte';

	interface Props {
		/** What the field holds. */
		value: string;
		disabled?: boolean;
		onuse: (name: string) => void;
	}
	let { value, disabled = false, onuse }: Props = $props();
	const app = getApp();
	const name = $derived(app.person.name);
</script>

{#if name && !value.trim()}
	<button type="button" class="btn link" data-testid="use-station-name" {disabled} onclick={() => onuse(name)}>Use {name}</button>
{/if}
