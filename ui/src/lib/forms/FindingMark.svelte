<script lang="ts">
	/** The mark beside a finding: an octagon for an error, a triangle for a warning, a circle for a note. */
	interface Props {
		level: 'error' | 'warning' | 'note';
		size?: number;
	}
	let { level, size = 11 }: Props = $props();
</script>

<svg viewBox="0 0 14 14" width={size} height={size} aria-hidden="true" data-mark={level}>
	{#if level === 'error'}
		<path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--status-fail-text)" stroke-width="1.7" stroke-linecap="round" />
	{:else if level === 'warning'}
		<path d="M7 1.6l5.6 10H1.4z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round" />
	{:else}
		<circle cx="7" cy="7" r="6" fill="none" stroke="currentColor" stroke-width="1.3" /><path d="M7 6.2v4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /><circle cx="7" cy="4.1" r="0.9" fill="currentColor" />
	{/if}
</svg>

<style>
	svg {
		flex: none;
	}
</style>
