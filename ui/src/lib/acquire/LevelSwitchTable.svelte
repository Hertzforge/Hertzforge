<script lang="ts">
	/** Each level's alarms and aborts, for a schedule whose levels are typed as a list. */
	import LevelsOffNote from './LevelsOffNote.svelte';
	import LevelSwitchCells from './LevelSwitchCells.svelte';
	import type { LevelOff } from './levelsOff';
	import { db } from './words';

	interface Props {
		levels: readonly number[];
		/** One for each level. */
		rows: LevelOff[];
		disabled: boolean;
		testid: string;
		alarms?: boolean;
		/** What the aborts are, where they are not the band around the target. */
		aborts?: string;
	}
	let { levels, rows, disabled, testid, alarms = true, aborts = 'Aborts' }: Props = $props();
</script>

<table class="aq-table" data-testid="{testid}-switches">
	<thead><tr><th>Level</th>{#if alarms}<th>Alarms</th>{/if}<th>{aborts}</th></tr></thead>
	<tbody>
		{#each levels as l, i (i)}
			{#if rows[i]}
				<tr>
					<td class="num">{Number.isFinite(l) ? db(l) : '-'}{i === levels.length - 1 ? ', full level' : ''}</td>
					<LevelSwitchCells row={rows[i]} name="Level {i + 1}" {disabled} testid="{testid}-{i}" {alarms} />
				</tr>
			{/if}
		{/each}
	</tbody>
</table>
<LevelsOffNote {levels} {rows} />
