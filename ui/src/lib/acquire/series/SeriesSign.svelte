<script lang="ts">
	/**
	 * One of the two signatures, each its own act: first the series with its policy and terms,
	 * before the article is measured; then the exact tailored revisions, by hash, before the first
	 * test. The panel shows what the control service made to be read (`toSign.sheet`) and sends its
	 * digest back, so what is signed is what was read. What cannot be shown cannot be signed, and a
	 * person may as well say that they do not sign.
	 */
	import type { SeriesStatus, SeriesToSign } from '$lib/protocol/series';
	import { fileName, saveFile } from '$lib/viz/saveFile';
	import type { SeriesStore } from './seriesStore.svelte';
	import ModelMark from '../model/ModelMark.svelte';
	import OperatorField from './OperatorField.svelte';
	import SeriesCurves from './SeriesCurves.svelte';
	import SeriesMark from './SeriesMark.svelte';
	import SeriesSheet from './SeriesSheet.svelte';
	import UntouchedField from './UntouchedField.svelte';
	import { declineMeans, list, nameWanting, NO_AGENT_SIGNS, obj, sameName, str, untouchedMeans } from './seriesWords';

	interface Props {
		series: SeriesStore;
		status: SeriesStatus;
		toSign: SeriesToSign;
	}
	let { series, status, toSign }: Props = $props();

	const first = $derived(toSign.phase === 'series');
	const revisions = $derived(first ? [] : list(toSign.shown.tests).map(obj));
	// What was read is this digest: another one to sign is read again, and the panel is made anew.
	// svelte-ignore state_referenced_locally
	const draft = series.draftFor(`${status.folder}/${toSign.digest}`);
	const signedFirst = $derived(first ? null : (status.signatures.findLast((s) => s.phase === 'series' && !s.void)?.by ?? null));
	const same = $derived(signedFirst !== null && series.operator.trim() !== '' && sameName(signedFirst, series.operator));
	const twoPeople = $derived(toSign.terms.find((t) => t.term === 'two_people')?.value !== 'not_required');
	const why = $derived(
		series.whyNo('sign') ??
			(toSign.sheet === null
				? toSign.not_shown === null
					? 'What is signed is still being read.'
					: `What cannot be shown cannot be signed. ${toSign.not_shown}`
				: toSign.would_stop.length
					? 'It would stop, as listed at the top. Put that right first.'
				: !draft.read
					? 'Say that you have read what is shown.'
					: (nameWanting(series.operator) ??
						(same && twoPeople
							? `This series needs a second person, and ${signedFirst} gave the first signature.`
							: draft.untouched !== null && !draft.untouched.trim()
								? 'Say how you know nobody has touched the setup, or turn that statement off.'
								: null)))
	);

	let declining = $state(false);
	/** What is not signed: a test's name, '' for all of it, null until the person says. */
	// svelte-ignore state_referenced_locally
	let not = $state<string | null>(first || revisions.length === 1 ? '' : null);
	let because = $state('');
	const declineWhy = $derived(series.whyNo('decline') ?? nameWanting(series.operator) ?? (not === null ? 'Say what you do not sign.' : null));

	async function sign() {
		if (why) return;
		await series.sign(toSign, first ? null : draft.untouched);
	}
	async function decline() {
		if (declineWhy) return;
		await series.decline(not || null, because);
	}

	let saved = $state<string | null>(null);
	async function save() {
		try {
			const said = await saveFile(fileName(`${status.name ?? 'series'} ${first ? 'first' : 'second'} signature`, 'json', 'series'), JSON.stringify(toSign.shown, null, 2), { name: 'JSON', extensions: ['json'] }, 'Save Everything That Is Signed');
			saved = said === 'cancelled' ? null : 'Saved.';
		} catch (e) {
			saved = `It could not be saved. ${e instanceof Error ? e.message : String(e)}`;
		}
	}
</script>

{#snippet revision(name: string)}
	{@const t = revisions.find((r) => r.test === name)}
	{#if t}
		{@const outside = list(t.outside).map(str)}
		<div data-testid="sign-revision-{name}">
			{#if outside.length}
				<ul class="outside" data-testid="sign-outside">{#each outside as o, i (i)}<li><ModelMark mark="warn" word="Outside the Policy" /> <span>{o}</span></li>{/each}</ul>
				<p class="aq-small">{t.accepted_by ? `Accepted by ${str(t.accepted_by)}.` : 'Not accepted by a person.'}</p>
			{:else}
				<p class="aq-small" data-testid="sign-outside"><ModelMark mark="pass" word="Nothing Is Outside the Policy" /></p>
			{/if}
			<SeriesCurves {series} test={name} revision={str(t.revision)} />
			<details>
				<summary>Hashes</summary>
				<dl class="hashes">
					<dt>Specification</dt><dd>{str(t.specification_sha256)}</dd>
					<dt>Derivation</dt><dd>{str(t.derivation_sha256)}</dd>
					<dt>Setup</dt><dd>{str(t.setup)}</dd>
					<dt>Model</dt><dd>{str(t.model)}, its {Number(t.level) + 1}{['st', 'nd', 'rd'][Number(t.level)] ?? 'th'} level</dd>
				</dl>
			</details>
		</div>
	{/if}
{/snippet}

<section class="aq-panel sign" aria-labelledby="sg-title" data-testid="series-sign" data-phase={toSign.phase}>
	<div class="aq-head">
		<SeriesMark mark="sign" />
		<h2 id="sg-title">{first ? 'First Signature: the Series and Its Policy' : 'Second Signature: the Tailored Tests'}</h2>
		<span class="aq-sub">{first ? '1 of 2, before the article is measured' : '2 of 2, before the first test'}</span>
	</div>
	<p class="lead" data-testid="sign-for">
		{#if first}It says that these tests, at these levels, are the ones this article is to have, and that they may be tailored inside this policy. The person who answers for the test gives it. No test runs until a person has also signed the tailored tests.
		{:else}It says that these exact tests may be driven, as tailored to the article as measured. {twoPeople ? `Somebody other than ${signedFirst} gives it.` : 'The person who gave the first signature may give it too.'} Each test is read again before it runs, and one that is not as signed here stops the series.{/if}
	</p>

	{#if status.signatures.some((s) => s.void)}
		<p class="lead" role="status" data-testid="sign-void"><ModelMark mark="warn" word="Signed Before" /> The channel table was changed after it was signed, so the earlier signatures no longer stand. The record says what changed.</p>
	{/if}
	{#if toSign.sheet && toSign.would_stop.length}
		<div class="ahead" role="status" data-testid="sign-would-stop">
			<p><ModelMark mark="warn" word="This Series Would Stop" /> The service knows this now, with nothing measured, so it cannot be signed yet.</p>
			<ul>{#each toSign.would_stop as w, i (i)}<li><strong>{w.test ?? 'The whole series'}:</strong> {w.message}</li>{/each}</ul>
			<p class="aq-small">To change a test's setup, put this series down at the end of the page, then build it again and load it. The channel table is judged again as soon as it is changed, and an earlier hold as soon as it is answered.</p>
		</div>
	{/if}
	{#if toSign.sheet}
		<SeriesSheet sheet={toSign.sheet} terms={toSign.terms} under={first ? undefined : revision} />
	{:else if toSign.not_shown === null}
		<p class="lead" role="status" data-testid="sign-reading">What is signed is being read from the channel table and the model.</p>
	{:else}
		<p class="lead" role="status" data-testid="sign-not-shown"><ModelMark mark="warn" word="Not Shown" /> {toSign.not_shown}</p>
	{/if}

	<div class="aq-actions raw">
		<button class="btn sm" data-testid="sign-save" onclick={save}>Save Everything as a File</button>
		<span class="aq-small" aria-live="polite">{saved ?? 'The raw data behind this page, for a record or another program.'}</span>
	</div>

	<div class="act">
		{#if !first}<UntouchedField bind:value={draft.untouched} id="sign" means={untouchedMeans(toSign.terms)} />{/if}
		<label class="read"><input type="checkbox" bind:checked={draft.read} data-testid="sign-read" /> I have read {first ? 'what each test drives, the policy and the terms' : 'what each tailored test drives and what was changed'}</label>
		<OperatorField {series} id="sign" />
		{#if same && !twoPeople}<p class="same" data-testid="sign-same"><ModelMark mark="warn" word="Same Person" /> Both signatures will be by the same person. The record and the report say so.</p>{/if}
		<div class="aq-actions">
			<button class="btn primary" class:off={!!why} aria-disabled={!!why} aria-describedby="sg-why" data-testid="sign-act" onclick={sign}>{first ? 'Sign the Series' : 'Sign These Tests'}</button>
			<button class="btn" aria-expanded={declining} data-testid="sign-not" onclick={() => (declining = !declining)}>Do Not Sign</button>
			<span id="sg-why" class="aq-small" data-testid="sign-why" aria-live="polite">{why ?? `Signs as ${series.operator.trim()}. The station's name for this screen is kept beside it.`}</span>
		</div>
		{#if declining}
			<div class="decline" data-testid="sign-decline">
				{#if !first && revisions.length > 1}
					<fieldset>
						<legend>What you do not sign</legend>
						{#each revisions as t (str(t.test))}<label><input type="radio" name="not-signed" value={str(t.test)} bind:group={not} data-testid="decline-{str(t.test)}" /> {str(t.test)} only</label>{/each}
						<label><input type="radio" name="not-signed" value="" bind:group={not} data-testid="decline-all" /> All of it</label>
					</fieldset>
				{/if}
				<label class="aq-small" for="decline-reason">Reason, if you want one kept</label>
				<input id="decline-reason" class="field" bind:value={because} autocomplete="off" data-testid="decline-reason" />
				<p class="aq-small">{first ? 'The series ends here. Nothing is driven, and your no is recorded.' : declineMeans(not)}</p>
				<div class="aq-actions">
					<button class="btn" class:off={!!declineWhy} aria-disabled={!!declineWhy} aria-describedby="decline-why" data-testid="decline-act" onclick={decline}>Record That I Do Not Sign</button>
					<span id="decline-why" class="aq-small" data-testid="decline-why" aria-live="polite">{declineWhy ?? `Kept as ${series.operator.trim()}.`}</span>
				</div>
			</div>
		{/if}
		<p class="aq-small agent" data-testid="sign-no-agent">{NO_AGENT_SIGNS}</p>
		<details>
			<summary>Digest of What Is Signed</summary>
			<p class="hash" data-testid="sign-digest">{toSign.digest}</p>
		</details>
	</div>
</section>

<style>
	.sign {
		border-color: var(--blue-line);
	}

	.lead {
		font-size: var(--text-sm);
		color: var(--text-2);
		max-width: 90ch;
	}

	.hashes {
		display: grid;
		grid-template-columns: 88px minmax(0, 1fr);
		gap: 3px var(--sp-2);
		margin: var(--sp-2) 0 0;
		font-size: var(--text-xs);
	}

	dt {
		color: var(--text-2);
	}

	dd {
		margin: 0;
	}

	dd,
	.hash {
		font-family: var(--font-mono);
		font-size: var(--text-2xs);
		color: var(--text-2);
		overflow-wrap: anywhere;
	}

	.ahead {
		margin: var(--sp-3) 0;
		padding: var(--sp-3);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
		font-size: var(--text-sm);
	}

	ul.outside {
		margin: var(--sp-2) 0 0;
		padding: 0;
		list-style: none;
		font-size: var(--text-sm);
	}

	ul.outside li {
		display: flex;
		align-items: baseline;
		gap: var(--sp-2);
	}

	details {
		margin-top: var(--sp-2);
	}

	summary {
		cursor: pointer;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.raw {
		margin-top: var(--sp-4);
	}

	.act {
		margin-top: var(--sp-3);
		padding-top: var(--sp-3);
		border-top: 1px solid var(--line-2);
	}

	.read {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		margin: var(--sp-3) 0;
		font-size: var(--text-sm);
	}

	.same {
		font-size: var(--text-sm);
	}

	.decline {
		display: grid;
		gap: var(--sp-2);
		margin-top: var(--sp-3);
		padding: var(--sp-3);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	fieldset {
		display: grid;
		gap: 4px;
		margin: 0;
		padding: 0;
		border: 0;
		font-size: var(--text-sm);
	}

	legend {
		padding: 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.agent {
		margin-top: var(--sp-2);
		color: var(--text-2);
	}
</style>
