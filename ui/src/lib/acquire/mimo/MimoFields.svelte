<script lang="ts" module>
	/** A numeric setting of the setup's `estimation`, `identification` or `control` part. */
	export interface FieldSpec {
		section: 'estimation' | 'identification' | 'control';
		key: string;
		label: string;
		unit?: string;
		integer?: boolean;
		step?: number;
		min?: number;
		max?: number;
		help: string;
	}
</script>

<script lang="ts">
	/** Numeric settings side by side, each with its unit, what it does and the service's usual value. */
	import NumberField from '../NumberField.svelte';
	import { defaultMimoSetup, type MimoDraft } from './mimoSetup';
	import type { MimoState } from './mimoStore.svelte';

	interface Props {
		mimo: MimoState;
		specs: FieldSpec[];
	}
	let { mimo, specs }: Props = $props();

	const usual = defaultMimoSetup();
	const part = (d: MimoDraft, s: FieldSpec) => d[s.section] as unknown as Record<string, number>;
</script>

<div class="aq-fields">
	{#each specs as s (s.key)}
		<NumberField id="mc-{s.key}" label={s.label} unit={s.unit} integer={s.integer} step={s.step} min={s.min} max={s.max} value={part(mimo.setup, s)[s.key]} onchange={(v) => (part(mimo.setup, s)[s.key] = v ?? NaN)} errors={mimo.fieldErrors[`${s.section}.${s.key}`] ?? []} warnings={mimo.fieldWarnings[`${s.section}.${s.key}`] ?? []} help="{s.help} Usual: {part(usual, s)[s.key]}{s.unit && !s.unit.startsWith('of') ? ` ${s.unit}` : ''}." disabled={mimo.locked} testid="mimo-{s.key}" />
	{/each}
</div>
