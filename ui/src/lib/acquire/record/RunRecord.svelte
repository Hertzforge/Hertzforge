<script lang="ts">
	/**
	 * The Run Record section, the last of every test type's setup: the test's title and who runs
	 * it, on what and to which document (`RunRecordEditor`), the run folder's name where the test
	 * lets it be chosen, and the words kept with the run. The service writes the run folder; none
	 * of this changes how the run drives.
	 */
	import type { Snippet } from 'svelte';
	import Findings from '../Findings.svelte';
	import type { RecordHost } from '../setup';
	import MetadataFields from './MetadataFields.svelte';
	import RunRecordEditor from './RunRecordEditor.svelte';

	interface Props {
		host: RecordHost;
		titleHint?: string;
		/** What the record keeps beside the time histories, in words. */
		kept?: string;
		/** Whether the module offers to leave the time histories out. */
		streams?: boolean;
		/** What the run folder holds, in words. */
		holds?: string;
		/** More of the folder's settings (the Recorder's free space). */
		more?: Snippet;
	}
	let { host, titleHint, kept, streams, holds, more }: Props = $props();

	const capture = $derived(host.setup.capture);
	const metadata = $derived(host.setup.metadata);
	const locked = $derived(host.locked);
	const errs = (key: string) => (host.fieldErrors[key] ?? []).map((message) => ({ level: 'error' as const, message }));
</script>

<div class="stack" data-testid="run-record">
	<RunRecordEditor acq={host} {titleHint} {kept} {streams} />
	{#if capture}
		<section class="aq-panel" aria-labelledby="record-folder" data-testid="run-folder">
			<div class="aq-head"><h2 id="record-folder">Run Folder</h2></div>
			{#if holds}<p class="aq-lead aq-small">{holds}</p>{/if}
			<div class="tf">
				<label for="rec-folder" class="lbl">Folder name</label>
				<input id="rec-folder" class="field mono" bind:value={capture.run_name} disabled={locked} autocomplete="off" data-testid="rec-folder" />
				<p class="help">A plain name, under the program's local data folder. A name already taken gets a number after it.</p>
				<Findings items={errs('capture.run_name')} />
			</div>
			{@render more?.()}
		</section>
	{/if}
	{#if metadata}
		<section class="aq-panel" aria-label="Fields kept with the run">
			<MetadataFields {metadata} {locked} />
			<Findings items={errs('metadata')} />
		</section>
	{/if}
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-4);
		max-width: 760px;
	}

	.tf {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.help {
		margin: 0;
		font-size: var(--text-2xs);
		color: var(--text-3);
	}
</style>
