<script lang="ts">
	/**
	 * One of the two signatures, each its own act: first the series with its policy and terms,
	 * before the article is measured; then the exact tailored revisions, by hash, before the first
	 * test. The panel shows what the control service says is being signed and sends that digest
	 * back, so what is signed is what was read.
	 */
	import type { SeriesToSign } from '$lib/protocol/series';
	import type { SeriesStore } from './seriesStore.svelte';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import OperatorField from './OperatorField.svelte';
	import SeriesCurves from './SeriesCurves.svelte';
	import SeriesMark from './SeriesMark.svelte';
	import SeriesPolicy from './SeriesPolicy.svelte';
	import SeriesTerms from './SeriesTerms.svelte';
	import UntouchedField from './UntouchedField.svelte';
	import { changeWords, list, modelFromWords, moduleWords, NO_AGENT_SIGNS, obj, signedTests, str, termValue } from './seriesWords';

	interface Props {
		series: SeriesStore;
		toSign: SeriesToSign;
	}
	let { series, toSign }: Props = $props();

	const first = $derived(toSign.phase === 'series');
	const shown = $derived(toSign.shown);
	let read = $state(false);
	let untouched = $state<string | null>(null);
	// What was read is this digest: another one to sign is read again.
	$effect.pre(() => {
		void toSign.digest;
		read = false;
	});
	const why = $derived(series.whyNot ?? (!read ? 'Say that you have read what is shown.' : !series.operator.trim() ? 'Give your name: the signature is kept in it.' : untouched !== null && !untouched.trim() ? 'Say how you know nobody has touched the setup, or turn that statement off.' : null));

	async function sign() {
		if (why) return;
		if (await series.sign(toSign, untouched)) untouched = null;
	}
</script>

<section class="aq-panel sign" aria-labelledby="sg-title" data-testid="series-sign" data-phase={toSign.phase}>
	<div class="aq-head">
		<SeriesMark mark="sign" />
		<h2 id="sg-title">{first ? 'First Signature: the Series and Its Policy' : 'Second Signature: the Tailored Revisions'}</h2>
		<span class="aq-sub">{first ? '1 of 2, before the article is measured' : '2 of 2, before the first test'}</span>
	</div>

	{#if first}
		<p class="lead">Signing lets the series take its article model and tailor each test inside this policy. No test runs until a person has also signed the exact tailored revisions.</p>
		<dl class="facts">
			<div><dt>Series</dt><dd>{str(shown.name)}</dd></div>
			<div><dt>Article</dt><dd>{str(shown.design)}, serial {str(shown.unit)}</dd></div>
			<div><dt>Article model</dt><dd class="wrap">{modelFromWords(shown)}</dd></div>
		</dl>
		<h3>Tests, in Order</h3>
		<div class="aq-scroll">
			<table class="aq-table" data-testid="sign-tests">
				<thead><tr><th>Test</th><th>Issued Specification</th><th>Levels</th><th>Passes If</th><th>Starts</th></tr></thead>
				<tbody>
					{#each signedTests(shown) as t (t.name)}
						<tr><td><strong>{t.name}</strong><div class="aq-small">{t.module}{t.environment ? `, ${t.environment}` : ''}</div></td><td>{t.specification}<div class="hash">{t.specificationHash}</div></td><td>{t.levels}</td><td>{t.pass}</td><td>{t.start}</td></tr>
					{/each}
				</tbody>
			</table>
		</div>
		<h3>Policy: What Tailoring May Change</h3>
		<SeriesPolicy policy={obj(shown.policy)} />
		<h3>Terms</h3>
		<SeriesTerms terms={toSign.terms} />
	{:else}
		<p class="lead">Signing lets these setups run, and no others. Each is read again before its test, and one that is not as signed here stops the series.</p>
		{#each list(shown.tests).map(obj) as t (str(t.test))}
			{@const outside = list(t.outside).map(str)}
			{@const start = toSign.terms.find((x) => x.term === 'start_mode' && x.test === t.test)}
			<article data-testid="sign-revision-{str(t.test)}">
				<h3>{str(t.test)}: revision {str(t.revision)}</h3>
				<div class="cols">
					<div>
						<h4>Changed From the Issued Specification</h4>
						<ul data-testid="sign-changes">{#each list(t.changes) as c, i (i)}<li>{changeWords(c)}</li>{:else}<li>Nothing is changed.</li>{/each}</ul>
						<h4>Outside the Policy</h4>
						{#if outside.length}
							<ul class="outside" data-testid="sign-outside">{#each outside as o, i (i)}<li><MimoModelMark mark="warn" word="Outside" /> <span>{o}</span></li>{/each}</ul>
							<p class="aq-small">{t.accepted_by ? `Accepted by ${str(t.accepted_by)}.` : 'Not accepted by a person.'}</p>
						{:else}
							<p class="aq-small" data-testid="sign-outside"><MimoModelMark mark="pass" word="Nothing" /></p>
						{/if}
					</div>
					<dl class="facts">
						<div><dt>Controls</dt><dd>{list(t.controls).join(', ')}; {str(t.control_law)}</dd></div>
						<div><dt>Starts</dt><dd>{start ? termValue(start) : str(t.start_mode)}, {moduleWords(t.module)}</dd></div>
						<div><dt>Specification</dt><dd class="hash">{str(t.specification_sha256)}</dd></div>
						<div><dt>Derivation</dt><dd class="hash">{str(t.derivation_sha256)}</dd></div>
						<div><dt>Setup</dt><dd class="hash">{str(t.setup)}</dd></div>
						<div><dt>Model</dt><dd class="hash">{str(t.model)}, level {str(t.level)}</dd></div>
					</dl>
				</div>
				<SeriesCurves {series} test={str(t.test)} revision={str(t.revision)} />
			</article>
		{/each}
		<details>
			<summary>The Terms Signed First</summary>
			<SeriesTerms terms={toSign.terms} />
		</details>
	{/if}

	<details>
		<summary>Everything This Signature Covers</summary>
		<pre data-testid="sign-everything">{JSON.stringify(shown, null, 2)}</pre>
	</details>

	<div class="act">
		<p class="digest">What is signed, by its digest <span class="hash" data-testid="sign-digest">{toSign.digest}</span></p>
		<UntouchedField bind:value={untouched} id="sign" />
		<label class="read"><input type="checkbox" bind:checked={read} data-testid="sign-read" /> I have read {first ? 'the series, its policy and its terms' : 'each tailored revision and what it changes'}</label>
		<OperatorField {series} id="sign" />
		<div class="aq-actions">
			<button class="btn primary" class:off={!!why} aria-disabled={!!why} aria-describedby="sg-why" data-testid="sign-act" onclick={sign}>{first ? 'Sign the Series' : 'Sign These Revisions'}</button>
			<span id="sg-why" class="aq-small" data-testid="sign-why" aria-live="polite">{why ?? `Signs as ${series.operator.trim()}. The station's name for this screen is kept beside it.`}</span>
		</div>
		<p class="aq-small agent" data-testid="sign-no-agent">{NO_AGENT_SIGNS}</p>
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

	h3 {
		margin: var(--sp-4) 0 var(--sp-2);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	h4 {
		margin: var(--sp-2) 0 2px;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		color: var(--text-2);
	}

	.facts {
		display: grid;
		gap: 3px;
		margin: var(--sp-2) 0 0;
		font-size: var(--text-xs);
	}

	.facts div {
		display: grid;
		grid-template-columns: 88px minmax(0, 1fr);
		gap: var(--sp-2);
	}

	dt {
		color: var(--text-3);
	}

	dd {
		margin: 0;
	}

	.wrap,
	.hash {
		overflow-wrap: anywhere;
	}

	.hash {
		font-family: var(--font-mono);
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: var(--sp-2) var(--sp-5);
	}

	article + article {
		border-top: 1px solid var(--line-1);
	}

	ul {
		margin: 0;
		padding-left: var(--sp-4);
		font-size: var(--text-sm);
	}

	ul.outside {
		padding: 0;
		list-style: none;
	}

	ul.outside li {
		display: flex;
		align-items: baseline;
		gap: var(--sp-2);
	}

	td {
		vertical-align: top;
		padding-block: 6px;
	}

	details {
		margin-top: var(--sp-3);
	}

	summary {
		cursor: pointer;
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	pre {
		max-height: 320px;
		overflow: auto;
		padding: var(--sp-3);
		font-family: var(--font-mono);
		font-size: var(--text-2xs);
		background: var(--bg-2);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}

	.act {
		margin-top: var(--sp-4);
		padding-top: var(--sp-3);
		border-top: 1px solid var(--line-2);
	}

	.digest {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.read {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		margin: var(--sp-3) 0;
		font-size: var(--text-sm);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.agent {
		margin-top: var(--sp-2);
		color: var(--text-2);
	}

	@media (max-width: 1100px) {
		.cols {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
