<script lang="ts">
	/**
	 * What is on the station: the design, the unit, the fixture, how it is mounted and the
	 * amplifier settings. The same statement goes with a stored model and with the test one is
	 * loaded for; the service compares the two. The channels, the sensitivities and the devices are
	 * the service's own and are not asked for.
	 */
	import type { StoredModel } from './storedModel.svelte';
	import type { IdentityDraft } from './model';

	interface Props {
		model: StoredModel;
		disabled: boolean;
		idPrefix: string;
	}
	let { model, disabled, idPrefix }: Props = $props();

	const d = $derived(model.draft.identity);
	const drives = $derived(model.host.drives);
	/** Without it the service cannot say this is the model's own unit. */
	const noSerial = $derived(!d.serial.trim());
	type Key = Exclude<keyof IdentityDraft, 'gains'>;
	const MAIN: { key: Key; label: string }[] = [
		{ key: 'design', label: 'Design' },
		{ key: 'part_number', label: 'Part number' },
		{ key: 'revision', label: 'Revision' },
		{ key: 'serial', label: 'Serial number' }
	];
	const MORE: { key: Key; label: string }[] = [
		{ key: 'fixture', label: 'Fixture' },
		{ key: 'fixture_part', label: 'Fixture part number' },
		{ key: 'fixture_serial', label: 'Fixture serial number' },
		{ key: 'fasteners', label: 'Fasteners' },
		{ key: 'torque', label: 'Torque' },
		{ key: 'orientation', label: 'Orientation' },
		{ key: 'notes', label: 'Mounting notes' }
	];
</script>

{#snippet texts(fields: { key: Key; label: string }[])}
	{#each fields as f (f.key)}
		<div class="tf">
			<label class="lbl" for="{idPrefix}-{f.key}">{f.label}</label>
			<input id="{idPrefix}-{f.key}" class="field" class:ask={f.key === 'serial' && noSerial} bind:value={d[f.key]} placeholder={f.key === 'design' ? model.host.article || undefined : undefined} {disabled} autocomplete="off" data-testid="{idPrefix}-{f.key}" />
		</div>
	{/each}
{/snippet}

<div class="identity" data-testid="{idPrefix}-identity">
	<div class="aq-fields">{@render texts(MAIN)}</div>
	<p class="help">The article on the station now. Left blank, the design is the test article {model.host.places.article}. A blank field is not stated, and only what is stated can be compared.</p>
	{#if noSerial}<p class="help ask-why" data-testid="{idPrefix}-no-serial">Without a serial number nothing can say later that it is the same unit: a check then gives no verdict of its own, and Start at Level is not offered.</p>{/if}
	<details>
		<summary>Fixture, Mounting and Amplifier Settings</summary>
		<div class="aq-fields">
			{@render texts(MORE)}
			{#each drives as r (r.index)}
				<div class="tf">
					<label class="lbl" for="{idPrefix}-gain-{r.index}">Amplifier setting, {r.description || `channel ${r.index}`}</label>
					<input id="{idPrefix}-gain-{r.index}" class="field" value={d.gains[String(r.index)] ?? ''} oninput={(e) => (d.gains[String(r.index)] = e.currentTarget.value)} {disabled} autocomplete="off" data-testid="{idPrefix}-gain-{r.index}" />
				</div>
			{/each}
		</div>
		<p class="help">In your own words, the same way each time: the service compares the words as they are typed.</p>
	</details>
</div>

<style>
	.tf {
		display: flex;
		flex-direction: column;
		gap: 4px;
		min-width: 0;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.ask {
		border-color: var(--amber-2);
	}

	.help.ask-why {
		color: var(--text-1);
	}

	.help {
		margin: 4px 0 0;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	details {
		margin-top: var(--sp-2);
	}

	summary {
		margin-bottom: var(--sp-2);
		font-size: var(--text-sm);
		color: var(--text-2);
		cursor: pointer;
	}
</style>
