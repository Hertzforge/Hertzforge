<script lang="ts">
	/** The fold arrow of every pane, card and row: it points where the thing goes, or down at what is open. */
	interface Props {
		to: 'left' | 'right' | 'down' | 'up';
		size?: number;
	}
	let { to, size = 11 }: Props = $props();

	const PATHS = { left: 'M7.5 2.5L4 6l3.5 3.5', right: 'M4.5 2.5L8 6l-3.5 3.5', down: 'M2.5 4.5L6 8l3.5-3.5', up: 'M2.5 7.5L6 4l3.5 3.5' };
</script>

<svg viewBox="0 0 12 12" width={size} height={size} aria-hidden="true"><path d={PATHS[to]} fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
