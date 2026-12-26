<script lang="ts">
	/**
	 * MIMO Mixed Mode's own verbs, beside the shared ones: Hold, which stops every part's clock with
	 * every part still under control, and Resume; and, while the run holds on a failed gate or a
	 * prediction over a ceiling, Override With Your Words (it names the hold).
	 */
	import VerbButton from '../verbs/VerbButton.svelte';
	import VerbRow from '../verbs/VerbRow.svelte';
	import type { MimoMixedStore } from './mmixStore.svelte';

	let { mm }: { mm: MimoMixedStore } = $props();

	const v = $derived(mm.verbs);
</script>

{#if v.hold.visible || v.resume.visible || v.override.visible}
	<VerbRow label="Test progress" testid="mmix-verbs">
		<VerbButton verb={v.override} label="Override With Your Words" primary testid="act-override-words" run={() => mm.override()} />
		<VerbButton verb={v.hold} label="Hold" icon="pause" testid="act-hold" busy={mm.busy === 'Hold'} run={() => mm.hold()} />
		<VerbButton verb={v.resume} label="Resume" icon="play" primary testid="act-resume" busy={mm.busy === 'Resume'} run={() => mm.resume()} />
	</VerbRow>
{/if}
