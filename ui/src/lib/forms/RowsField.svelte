<script lang="ts">
	/** A text of rows and columns, a field to each value: the person types no separator. */
	import { untrack } from 'svelte';
	import { readRows, writeRows, type Column } from './told';

	interface Props {
		id: string;
		testid: string;
		label: string;
		columns: Column[];
		value: string;
		disabled?: boolean;
		invalid?: boolean;
		describedby?: string;
		/** How the text is read as rows and written from them, where it is not values with semicolons between. */
		read?: (text: string) => string[][];
		write?: (rows: string[][]) => string;
		/** Names offered in every cell, beside what is typed. */
		offered?: { value: string; label: string }[];
		onchange: (value: string) => void;
		onleave?: () => void;
	}
	let { id, testid, label, columns, value, disabled = false, invalid = false, describedby, read = (text) => readRows(text, columns.length), write = writeRows, offered = [], onchange, onleave }: Props = $props();

	let written = untrack(() => value);
	let rows = $state(untrack(() => read(value)));
	// a value set from elsewhere (another step opened) is what the rows show
	$effect(() => {
		if (value === written) return;
		written = value;
		untrack(() => (rows = read(value)));
	});
	function changed() {
		// a semicolon parts two values: typed inside one, it would move all after it
		written = write(rows);
		onchange(written);
	}
</script>

<div class="rows" {id} role="group" aria-label={label} aria-describedby={describedby} data-testid={testid} onfocusout={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && onleave?.()}>
	{#if offered.length}<datalist id="{id}-offered">{#each offered as each (each.value)}<option value={each.value}>{each.label === each.value ? '' : each.label}</option>{/each}</datalist>{/if}
	{#each rows as row, k (k)}
		<fieldset data-testid="{testid}-row" {disabled}>
			<legend>Row {k + 1}</legend>
			{#each columns as column, c (c)}
				<label><span>{column.label}{column.unit ? `, ${column.unit}` : ''}{#if column.optional}{' '}<em>(may be blank)</em>{/if}</span>{#if column.choices}<select class="field" aria-label="{column.label}, row {k + 1}" aria-invalid={invalid && !row[c]?.trim()} value={row[c]} onchange={(e) => ((row[c] = e.currentTarget.value), changed())}><option value="">Choose one</option>{#each column.choices as word (word)}<option value={word}>{word}</option>{/each}</select>{:else}<input class="field" type="text" autocomplete="off" list={offered.length ? `${id}-offered` : undefined} aria-label="{column.label}, row {k + 1}" aria-invalid={invalid && !column.optional && !row[c]?.trim()} value={row[c]} oninput={(e) => ((row[c] = e.currentTarget.value.replaceAll(';', ',')), changed())} />{/if}</label>
			{/each}
			<button type="button" class="btn ghost sm" aria-label="Remove row {k + 1}" onclick={() => (rows.splice(k, 1), changed())}>Remove</button>
		</fieldset>
	{:else}
		<p class="none">None.</p>
	{/each}
	<button type="button" class="btn sm add" data-testid="{testid}-add" {disabled} onclick={() => rows.push(columns.map(() => ''))}>Add a row</button>
</div>

<style>
	.rows {
		display: flex;
		flex-direction: column;
		gap: 8px;
		min-width: 0;
	}
	fieldset {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(110px, 1fr));
		gap: 6px;
		align-items: end;
		min-width: 0;
		margin: 0;
		padding: 6px 8px 8px;
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}
	legend,
	label,
	.none {
		color: var(--text-2);
		font-size: var(--text-xs);
	}
	label {
		display: flex;
		flex-direction: column;
		gap: 3px;
		min-width: 0;
	}
	.none {
		margin: 0;
	}
	.add {
		align-self: flex-start;
	}
</style>
