<script lang="ts">
	/** The level of one motion of a table: from the data, zero, or one a person enters. */
	import { levelHow, NO_LEVEL } from './told';

	interface Props {
		id: string;
		testid: string;
		label: string;
		value: string;
		disabled?: boolean;
		invalid?: boolean;
		describedby?: string;
		onchange: (value: string) => void;
	}
	let { id, testid, label, value, disabled = false, invalid = false, describedby, onchange }: Props = $props();
	const how = $derived(levelHow(value));
</script>

<div class="level">
	<select {id} data-testid={testid} class="field" aria-describedby={describedby} value={how} {disabled} onchange={(e) => onchange({ data: '', zero: 'zero', level: NO_LEVEL }[e.currentTarget.value] ?? '')}>
		<option value="data">From the data</option>
		<option value="zero">Zero</option>
		<option value="level">Level</option>
	</select>
	{#if how === 'level'}<input class="field" type="text" autocomplete="off" aria-label="{label}, the level" aria-invalid={invalid} data-testid="{testid}-level" value={value.trim()} {disabled} oninput={(e) => onchange(e.currentTarget.value.trim() ? e.currentTarget.value : NO_LEVEL)} />{/if}
</div>

<style>
	.level {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
		gap: 6px;
	}
</style>
