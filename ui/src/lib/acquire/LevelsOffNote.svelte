<script lang="ts">
	/** Under a schedule with a level switched off: which, and what stays on. Nothing while every level has both. */
	import Findings from './Findings.svelte';
	import { formatNumber } from '$lib/viz/format';
	import { STILL_ON } from './levelsOff';
	import type { LevelOff } from './levelsOff';

	interface Props {
		levels: readonly number[];
		rows: readonly (LevelOff | undefined)[] | undefined;
		testid?: string;
	}
	let { levels, rows, testid = 'levels-off-note' }: Props = $props();

	/** "Aborts off at -12 and -9 dB." */
	const said = (word: string, key: keyof LevelOff) => {
		const at = levels.filter((_, i) => rows?.[i]?.[key]).map((l) => (Number.isFinite(l) ? formatNumber(l, 4) : '-'));
		return at.length ? [`${word} off at ${[at.slice(0, -1).join(', '), at.at(-1)].filter(Boolean).join(' and ')} dB.`] : [];
	};
	const off = $derived([...said('Alarms', 'alarms_off'), ...said('Aborts', 'aborts_off')]);
	const fullOff = $derived(!!rows?.[levels.length - 1]?.aborts_off);
</script>

{#if off.length}
	<div class="note" data-testid={testid}>
		{#if fullOff}<Findings items={[{ level: 'warning' as const, message: 'The aborts on the control are off at full level.' }]} />{/if}
		<p class="aq-small">{off.join(' ')} <span class="aq-muted">{STILL_ON}</span></p>
	</div>
{/if}

<style>
	.note {
		margin-top: var(--sp-2);
	}
</style>
