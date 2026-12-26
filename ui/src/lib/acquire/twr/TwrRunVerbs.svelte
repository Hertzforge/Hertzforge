<script lang="ts">
	/**
	 * TWR's own verbs, in the run bar: on the manual ladder Iterate, Play, a level step down and up
	 * and Go to a level of the schedule (the level verbs also at a level that failed its gate under
	 * the hold policy); and Freeze or Resume the law's corrections while the run runs.
	 */
	import LevelMoves from '../verbs/LevelMoves.svelte';
	import VerbButton from '../verbs/VerbButton.svelte';
	import VerbRow from '../verbs/VerbRow.svelte';
	import type { TwrStore } from './twrStore.svelte';

	let { twr }: { twr: TwrStore } = $props();

	const v = $derived(twr.verbs);
	const eyebrow = $derived(v.iterate.visible ? 'Manual' : v.play.visible || v.levelDown.visible ? 'Level' : null);
</script>

{#if Object.values(v).some((s) => s.visible)}
	<VerbRow label="TWR" {eyebrow} testid="twr-verbs">
		<VerbButton verb={v.iterate} label="Iterate" icon="play" primary testid="act-iterate" busy={twr.busy === 'Iterate'} does="Correct the drive and play it." run={() => twr.iterate()} />
		<VerbButton verb={v.play} label="Play" testid="act-play" busy={twr.busy === 'Play'} does="Begin playback at this level." run={() => twr.play()} />
		<LevelMoves down={v.levelDown} up={v.levelUp} goto={v.rung} downLabel="Level down 1 dB" upLabel="Level up 1 dB" now={twr.now?.level_db ?? null} levels={twr.status?.levels_db ?? []} onstep={(by) => twr.level(by)} ongoto={(i) => twr.toRung(i)} />
		<VerbButton verb={v.freeze} label="Freeze" testid="act-freeze" busy={twr.busy === 'Freeze'} does="Hold the law's corrections off: the drive in force plays again." run={() => twr.freeze(true)} />
		<VerbButton verb={v.unfreeze} label="Resume Corrections" testid="act-unfreeze" busy={twr.busy === 'Resume Corrections'} run={() => twr.freeze(false)} />
	</VerbRow>
{/if}
