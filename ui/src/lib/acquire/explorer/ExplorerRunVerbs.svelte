<script lang="ts">
	/**
	 * Explorer's own verbs in the run bar, beside the shared ones: Hold, which ends a sweep and
	 * leaves the tone where it is, and Clear Survey, which empties the survey line so it fills again
	 * from where the tone goes next. The steering itself is the steering panel's.
	 */
	import VerbButton from '../verbs/VerbButton.svelte';
	import VerbRow from '../verbs/VerbRow.svelte';
	import type { ExplorerStore } from './explorerStore.svelte';

	let { explorer }: { explorer: ExplorerStore } = $props();

	const v = $derived(explorer.verbs);
</script>

{#if v.hold.visible || v.clearSurvey.visible}
	<VerbRow label="Tone" testid="explorer-verbs">
		<VerbButton verb={v.hold} label="Hold" icon="pause" testid="act-hold" busy={explorer.busy === 'Hold'} run={() => explorer.hold()} />
		<VerbButton verb={v.clearSurvey} label="Clear Survey" testid="act-clear-survey" run={() => explorer.clearSurvey()} />
	</VerbRow>
{/if}
