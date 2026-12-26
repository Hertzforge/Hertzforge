<script lang="ts">
	/**
	 * The level of a manual ladder: down, the level in force, up, and Go to a level of the
	 * schedule. How far down and up go is the test type's (1 dB, or to the next level), and the
	 * buttons say it.
	 */
	import type { ActionState } from '../actions';
	import { db } from '../words';
	import VerbButton from './VerbButton.svelte';

	interface Props {
		down: ActionState;
		up: ActionState;
		goto: ActionState;
		downLabel: string;
		upLabel: string;
		now: number | null;
		levels: number[];
		/** The place in `levels` the run is at, when it is at one of them: not offered. */
		at?: number | null;
		gotoHelp?: string;
		onstep: (by: 1 | -1) => unknown;
		ongoto: (place: number) => unknown;
	}
	let { down, up, goto, downLabel, upLabel, now, levels, at = null, gotoHelp = 'Go to a level of the schedule', onstep, ongoto }: Props = $props();
</script>

{#if down.visible}
	<div class="level" role="group" aria-label="Level">
		<VerbButton verb={down} label={downLabel} icon="minus" iconOnly testid="act-level-down" run={() => onstep(-1)} />
		<span class="now num" data-testid="act-level-now">{db(now)}</span>
		<VerbButton verb={up} label={upLabel} icon="plus" iconOnly testid="act-level-up" run={() => onstep(1)} />
		<select
			class="field num"
			aria-label="Go to a level of the schedule"
			data-testid="act-level-goto"
			value=""
			disabled={!goto.enabled}
			title={goto.reason ?? gotoHelp}
			onchange={(e) => {
				const i = e.currentTarget.value === '' ? -1 : Number(e.currentTarget.value);
				e.currentTarget.value = '';
				if (Number.isInteger(i) && i >= 0) void ongoto(i);
			}}
		>
			<option value="" disabled>Go to level</option>
			{#each levels as l, i (i)}<option value={i} disabled={i === at}>{db(l)}</option>{/each}
		</select>
	</div>
{/if}

<style>
	.level {
		display: flex;
		align-items: center;
		gap: 4px;
	}

	.now {
		/* The level never shrinks under its words ("-12.0 dB"): a min-width alone lets a flex item shrink to it. */
		flex: none;
		min-width: 7ch;
		white-space: nowrap;
		text-align: center;
		font-size: var(--text-sm);
	}
</style>
