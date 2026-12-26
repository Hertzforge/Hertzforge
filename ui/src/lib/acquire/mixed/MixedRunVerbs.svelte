<script lang="ts">
	/**
	 * Mixed Mode's own verbs, in the Run card beside the shared ones: Hold, which stops parts time,
	 * every part's clock and window and the level clock with every part still under control, and
	 * Resume.
	 */
	import VerbButton from '../verbs/VerbButton.svelte';
	import VerbRow from '../verbs/VerbRow.svelte';
	import type { MixedStore } from './mixedStore.svelte';

	let { mixed }: { mixed: MixedStore } = $props();

	const v = $derived(mixed.verbs);
</script>

{#if v.hold.visible || v.resume.visible}
	<VerbRow label="Test progress" testid="mixed-verbs">
		<VerbButton verb={v.hold} label="Hold" icon="pause" testid="act-hold" busy={mixed.busy === 'Hold'} run={() => mixed.hold()} />
		<VerbButton verb={v.resume} label="Resume" icon="play" primary testid="act-resume" busy={mixed.busy === 'Resume'} run={() => mixed.resume()} />
	</VerbRow>
{/if}
