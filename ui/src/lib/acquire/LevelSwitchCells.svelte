<script lang="ts">
	/** A level's two cells in a schedule table: its alarms and its aborts, each on or off. */
	import type { LevelOff } from './levelsOff';

	interface Props {
		/** The level's row: the switches are kept on it. */
		row: LevelOff;
		/** "Level 2", for a screen reader. */
		name: string;
		disabled: boolean;
		testid: string;
		/** A test type without alarms on the control has the aborts alone. */
		alarms?: boolean;
	}
	let { row, name, disabled, testid, alarms = true }: Props = $props();

	const cells = $derived([...(alarms ? [{ key: 'alarms_off' as const, word: 'alarms' }] : []), { key: 'aborts_off' as const, word: 'aborts' }]);
</script>

{#each cells as c (c.key)}
	<td class="sw">
		<label class="aq-switch">
			<input
				type="checkbox"
				role="switch"
				aria-label="{name} {c.word}"
				aria-checked={!row[c.key]}
				checked={!row[c.key]}
				{disabled}
				onchange={(e) => (row[c.key] = !e.currentTarget.checked)}
				data-testid="{testid}-{c.word}"
			/>
			<span class="track" aria-hidden="true"><span class="thumb"></span></span>
			<span class="word" class:off={row[c.key]}>{row[c.key] ? 'Off' : 'On'}</span>
		</label>
	</td>
{/each}

<style>
	.sw {
		width: 1%;
		white-space: nowrap;
	}

	.word {
		display: inline-block;
		min-width: 2.2em;
	}

	.off {
		font-weight: var(--weight-strong);
	}
</style>
