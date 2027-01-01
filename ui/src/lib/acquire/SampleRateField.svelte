<script lang="ts" generics="V extends number | null">
	/**
	 * The rate asked of the station, chosen from the rates the selected station is offered at. A
	 * rate the setup already holds stays on the list, so opening a saved setup changes nothing. A
	 * service that names no rates gets the plain number field.
	 */
	import type { ComponentProps } from 'svelte';
	import FindingMark from '$lib/forms/FindingMark.svelte';
	import { formatNumber } from '$lib/viz/format';
	import NumberField from './NumberField.svelte';
	import { ratesNow } from './stationNow.svelte';

	let { value = $bindable(), ...rest }: ComponentProps<typeof NumberField<V>> = $props();

	const rates = $derived(ratesNow());
	const held = $derived(typeof value === 'number' && Number.isFinite(value) ? value : null);
	const words = (hz: number) => `${formatNumber(hz, 7)} Hz`;
	const errors = $derived(rest.errors ?? []);
	const warnings = $derived(rest.warnings ?? []);
	const describedBy = $derived([errors.length || warnings.length ? `${rest.id}-msg` : null, rest.help ? `${rest.id}-help` : null].filter(Boolean).join(' ') || undefined);

	function choose(text: string) {
		value = (text === '' ? null : Number(text)) as V;
		rest.onchange?.(value);
	}
</script>

{#if rates}
	<div class="rate">
		<label for={rest.id} class="lbl">{rest.label}</label>
		<select id={rest.id} class="field num" value={held === null ? '' : String(held)} disabled={rest.disabled} aria-invalid={errors.length > 0} aria-describedby={describedBy} data-testid={rest.testid} onchange={(e) => choose(e.currentTarget.value)}>
			{#if rest.nullable !== undefined}
				<option value="">{rest.nullable}</option>
			{:else if held === null}
				<option value="" disabled>Choose a rate</option>
			{/if}
			{#if held !== null && !rates.includes(held)}<option value={String(held)}>{words(held)}, as set up</option>{/if}
			{#each rates as hz (hz)}<option value={String(hz)}>{words(hz)}</option>{/each}
		</select>
		{#if errors.length || warnings.length}
			<ul class="msg" id="{rest.id}-msg" aria-live="polite">
				{#each errors as m, i (i)}<li class="err"><FindingMark level="error" /><span class="visually-hidden">Error:</span>{m}</li>{/each}
				{#each warnings as m, i (i)}<li class="warn"><FindingMark level="warning" /><span class="visually-hidden">Warning:</span>{m}</li>{/each}
			</ul>
		{/if}
		{#if rest.help}<p class="help" id="{rest.id}-help">{rest.help}</p>{/if}
	</div>
{:else}
	<NumberField bind:value {...rest} />
{/if}

<style>
	.rate {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}

	.lbl {
		display: flex;
		align-items: center;
		min-height: 18px;
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.msg {
		margin: 0;
		padding: 0;
		list-style: none;
		font-size: var(--text-xs);
	}

	.msg li {
		display: flex;
		align-items: baseline;
		gap: 5px;
		line-height: 1.35;
	}

	.msg :global(svg) {
		flex: none;
		transform: translateY(1px);
	}

	.err {
		color: var(--amber-1);
	}

	.warn {
		color: var(--text-2);
	}

	.warn :global(svg) {
		color: var(--amber-2);
	}

	.help {
		font-size: var(--text-2xs);
		line-height: 1.4;
		color: var(--text-3);
	}
</style>
