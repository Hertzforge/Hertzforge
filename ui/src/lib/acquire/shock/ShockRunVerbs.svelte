<script lang="ts">
	/**
	 * The manual ladder's verbs, in the run bar: Fire, a level step down and up, Go to a level of the
	 * schedule, Train and Burst. Shown only on a manual run. SRS shock shows the same verbs, with no
	 * train and no burst.
	 */
	import LevelMoves from '../verbs/LevelMoves.svelte';
	import VerbButton from '../verbs/VerbButton.svelte';
	import VerbRow from '../verbs/VerbRow.svelte';
	import type { ShockVerbHost } from './shockVerbs';

	let { shock }: { shock: ShockVerbHost } = $props();

	const v = $derived(shock.verbs);
</script>

{#if Object.values(v).some((s) => s.visible)}
	<VerbRow label="Manual ladder" eyebrow="Manual" testid="shock-verbs">
		<VerbButton verb={v.fire} label="Fire" icon="play" primary testid="act-fire" busy={shock.busy === 'Fire'} run={() => shock.fire()} />
		<LevelMoves down={v.levelDown} up={v.levelUp} goto={v.rung} downLabel="Level down 1 dB" upLabel="Level up 1 dB" now={shock.now?.level_db ?? null} levels={shock.status?.levels_db ?? []} onstep={(by) => shock.level(by)} ongoto={(i) => shock.toRung(i)} />
		<VerbButton verb={v.train} label="Train" testid="act-train" run={() => shock.train()} />
		<VerbButton verb={v.burst} label="Burst" testid="act-burst" run={() => shock.burst()} />
	</VerbRow>
{/if}
