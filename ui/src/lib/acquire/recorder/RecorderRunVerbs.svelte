<script lang="ts">
	/**
	 * The Recorder's own verbs in the run bar, beside the shared ones, as the trigger mode offers
	 * them: Arm and Disarm (manual and level), Record (manual) and Cut (from the start and manual).
	 */
	import VerbButton from '../verbs/VerbButton.svelte';
	import VerbRow from '../verbs/VerbRow.svelte';
	import type { RecorderStore } from './recorderStore.svelte';
	import { RECORDER_VERB_IDS } from './recorderVerbs';

	let { recorder }: { recorder: RecorderStore } = $props();

	const v = $derived(recorder.verbs);
</script>

{#if RECORDER_VERB_IDS.some((id) => v[id].visible)}
	<VerbRow label="Recording" testid="recorder-verbs">
		<VerbButton verb={v.arm} label="Arm" icon="arm" primary testid="act-rec-arm" run={() => recorder.armTrigger()} />
		<VerbButton verb={v.disarm} label="Disarm" testid="act-rec-disarm" run={() => recorder.disarm()} />
		<VerbButton verb={v.record} label="Record" icon="record" primary testid="act-rec-record" run={() => recorder.record()} />
		<VerbButton verb={v.cut} label="Cut" icon="cut" testid="act-rec-cut" run={() => recorder.cut()} />
	</VerbRow>
{/if}
