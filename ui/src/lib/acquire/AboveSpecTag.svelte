<script lang="ts">
	/** "Above Test Spec" on its stripes: the one mark of a level over the test spec, wherever a level is shown. */
	interface Props {
		testid?: string;
	}
	let { testid = 'above-spec' }: Props = $props();
</script>

<span class="tag" data-testid={testid}>
	<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M2 10.5h8M6 8V1.8M3.4 4.3L6 1.7l2.6 2.6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" /></svg>
	Above Test Spec
</span>

<style>
	.tag {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		padding: 1px 6px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		color: var(--text-1);
		white-space: nowrap;
		background: var(--above-stripes);
		border: 1px solid var(--above-1);
		border-radius: 3px;
	}
</style>
