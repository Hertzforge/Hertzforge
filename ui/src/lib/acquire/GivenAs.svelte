<script lang="ts">
	/** Whether an abort's lines out are a percent of those judged or a count: every test type that
	 * offers the choice offers it here. */
	interface Props {
		id: string;
		label: string;
		value: 'percent' | 'count';
		disabled: boolean;
		/** The start of the two buttons' test ids. */
		testid: string;
	}
	let { id, label, value = $bindable(), disabled, testid }: Props = $props();
</script>

<div class="as">
	<span class="lbl" {id}>{label}</span>
	<div class="aq-seg" role="radiogroup" aria-labelledby={id}>
		<button type="button" role="radio" aria-checked={value === 'percent'} {disabled} onclick={() => (value = 'percent')} data-testid="{testid}-percent">Percent</button>
		<button type="button" role="radio" aria-checked={value === 'count'} {disabled} onclick={() => (value = 'count')} data-testid="{testid}-count">Count</button>
	</div>
</div>

<style>
	.as {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}
</style>
