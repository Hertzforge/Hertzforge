<script lang="ts">
	/** Names and values, a row each, for a param the service takes as such; with `by`, who chose each beside it. */
	import { untrack } from 'svelte';
	import type { ParamDescriptor } from '$lib/protocol/types';
	import { readPairs, writePairs, type Pair } from './pairs';

	interface Props {
		id: string;
		testid: string;
		label: string;
		structure: NonNullable<ParamDescriptor['structured']>;
		value: string;
		/** Who chose each value, as `name: default`; undefined where the form does not ask. */
		by?: string;
		disabled?: boolean;
		invalid?: boolean;
		describedby?: string;
		onchange: (value: string, by: string) => void;
		onleave?: () => void;
	}
	let { id, testid, label, structure, value, by, disabled = false, invalid = false, describedby, onchange, onleave }: Props = $props();

	const read = (): Pair[] => {
		const chose = new Map(readPairs(by ?? '', 'json_object').map((r) => [r.name, r.value]));
		const rows = readPairs(value, structure).map((r) => ({ ...r, by: chose.get(r.name) ?? 'person' }));
		return rows.length ? rows : [{ name: '', value: '', by: 'person' }];
	};
	let written = untrack(() => value);
	let rows = $state(untrack(read));
	// a value set from elsewhere (a suggestion, another step opened) is what the rows show
	$effect(() => {
		if (value === written) return;
		written = value;
		untrack(() => (rows = read()));
	});

	function changed() {
		written = writePairs(rows, structure);
		const chose = rows.filter((r) => r.name.trim() && r.by !== 'person').map((r) => ({ name: r.name, value: r.by }));
		onchange(written, writePairs(chose, 'json_object'));
	}
</script>

<div class="pairs" class:who={by !== undefined} {id} role="group" aria-label={label} aria-describedby={describedby} data-testid={testid} onfocusout={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && onleave?.()}>
	<div class="row heads" aria-hidden="true"><span>Name</span><span>Value</span></div>
	{#each rows as row, k (k)}
		<div class="row" data-testid="{testid}-row">
			<input class="field" type="text" autocomplete="off" aria-label="Name {k + 1}" aria-invalid={invalid} value={row.name} {disabled} oninput={(e) => ((row.name = e.currentTarget.value), changed())} />
			<input class="field" type="text" autocomplete="off" aria-label="Value {k + 1}" aria-invalid={invalid} value={row.value} {disabled} oninput={(e) => ((row.value = e.currentTarget.value), changed())} />
			{#if by !== undefined}
				<label class="chose">Chosen by
					<select class="field" aria-label="Who chose value {k + 1}" value={row.by} {disabled} onchange={(e) => ((row.by = e.currentTarget.value), changed())}>
						<option value="person">You</option>
						<option value="default">A default</option>
					</select>
				</label>
			{/if}
			<button type="button" class="btn ghost sm" aria-label="Remove row {k + 1}" title="Remove this row" disabled={disabled || rows.length < 2} onclick={() => (rows.splice(k, 1), changed())}>Remove</button>
		</div>
	{/each}
	<button type="button" class="btn sm add" data-testid="{testid}-add" {disabled} onclick={() => rows.push({ name: '', value: '', by: 'person' })}>Add a row</button>
</div>

<style>
	.pairs {
		display: flex;
		flex-direction: column;
		gap: 5px;
		min-width: 0;
	}
	.row {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto;
		gap: 5px;
		align-items: center;
	}
	.chose {
		display: flex;
		grid-column: 1;
		gap: 6px;
		align-items: center;
		color: var(--text-3);
		font-size: var(--text-xs);
		white-space: nowrap;
	}
	/* who chose it goes under the name and the value: a form is narrow */
	.who .row {
		grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
	}
	.who .row:not(.heads) + .row {
		padding-top: 5px;
		border-top: 1px solid var(--line-1);
	}
	.heads {
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.add {
		align-self: flex-start;
	}
</style>
