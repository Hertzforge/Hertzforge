<script lang="ts">
	/** The end of a run: how it ended, the closing survey's verdict with every survey taken again since, the stored model with its hash and the way to its page, and the run's folder. */
	import { getApp } from '$lib/app/state.svelte';
	import RunOpenActions from '../RunOpenActions.svelte';
	import RunRecordLine from '../RunRecordLine.svelte';
	import type { FinderReading } from '$lib/protocol/modelFinder';
	import type { RunOpen } from '../runOpen.svelte';
	import FinderMark from './FinderMark.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { finderIsLive, NAME_FIRST } from './finderVerbs';
	import { againWords, closingHelp, closingMark, dateWords, dependsWords, endWords, leftOutFacts, levelsWords, lostWords, NOT_CERTIFIED, typedCeilingWords, limitsPassed, openHoldWords, releasedMeans, releasedWords, SET_ASIDE_HELP, setAsideWords, stoppedWords } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
		/** Opens the run's folder in the analysis side. */
		opener: RunOpen;
		/** Opens the stored model on its page. */
		modelOpener: RunOpen;
		/** The run's folder was deleted, and the stored model with it. */
		gone?: boolean;
	}
	let { finder, opener, modelOpener, gone = false }: Props = $props();

	/** The run that ended: its card stays while its article is surveyed again. */
	const s = $derived(finder.now?.end ? finder.now : null);
	const surveying = $derived(finderIsLive(s));
	const closing = $derived(s?.closing ?? null);
	/** What the run ended with: a later survey that matches moves the reading and leaves this. */
	const first = $derived(closing?.original ?? closing);
	const m = $derived(s?.model ?? null);
	/** The article: the stored model's own, or the run's when none was stored. */
	const article = $derived(m ?? s?.identity ?? null);
	/** The person at the station, until another name is typed. */
	let typedName = $state<string | null>(null);
	const name = $derived(typedName ?? getApp().person.name ?? '');
	const againWait = $derived(finder.again.reason ?? (name.trim() ? null : NAME_FIRST));
	async function surveyAgain() {
		if (againWait === null && (await finder.surveyAgain(name))) typedName = null;
	}
	const said = $derived(s?.end ? endWords(s.end, s.released, s.progress, s.closing, s.surveys) : null);
	const open = $derived(s?.end?.hold ? openHoldWords(s.end.hold) : null);
	const passed = $derived(limitsPassed(s?.bursts ?? []));
	const depends = $derived(s ? [dependsWords(s.resonances, s.closing), lostWords(s.resonances, s.bursts, s.end?.reason)].filter(Boolean).join(' ') : '');
	const label = (channel: number) => { const g = s?.plan.gauges.find((x) => x.channel === channel)?.label; return g ? `${channel}, ${g}` : `Channel ${channel}`; };
	const opening = $derived(m ? modelOpener.at(m.folder) : 'idle');
	/** The folder went away during the run: there is nothing to open, show or delete. */
	const lost = $derived(s?.end?.reason === 'record_incomplete' && /\bis gone\b/.test(s.end.message));
	let copied = $state<string | null>(null);
	async function copy(text: string) {
		try {
			await navigator.clipboard.writeText(text);
			copied = 'Copied.';
		} catch {
			copied = 'Could not copy. Select the hash and copy it.';
		}
	}
</script>

{#snippet who()}
	{#if article}
		<div><dt>Design</dt><dd>{[article.design.name, article.design.part_number && `part ${article.design.part_number}`, article.design.revision && `revision ${article.design.revision}`].filter(Boolean).join(', ') || 'Not stated'}</dd></div>
		<div><dt>Unit</dt><dd>{article.unit?.serial ? `Serial ${article.unit.serial}` : 'Not stated'}</dd></div>
	{/if}
{/snippet}

{#snippet reading(r: FinderReading, when: string | null)}
	{#if when}<p class="aq-small aq-muted">{when}</p>{/if}
	<FinderMark mark={closingMark(r)} word={r.label} />
	<p>{r.message}</p>
	{#if r.set_aside?.length}
		<div data-testid="mf-set-aside"><FinderMark mark="warn" word={r.set_aside.length === 1 ? 'A Gauge Was Set Aside' : `${r.set_aside.length} Gauges Were Set Aside`} />
			<ul>{#each r.set_aside as a (a.channel)}<li>{setAsideWords(a, label)}</li>{/each}</ul>
			<p class="aq-small aq-muted">{SET_ASIDE_HELP}</p>
		</div>
	{/if}
{/snippet}

{#if s?.end && said}
	<section class="aq-panel end" aria-labelledby="mf-end-t" data-testid="mf-end" data-outcome={s.end.outcome} data-reason={s.end.reason ?? ''}>
		<h2 id="mf-end-t">{said.title}</h2>
		<p>{s.end.message}</p>
		{#if !surveying}<p data-testid="mf-end-next"><strong>What to do next.</strong> {said.next}</p>{/if}
		<p class="aq-small aq-muted">Ended {dateWords(s.end.at_unix)}{s.end.by ? ` by ${s.end.by}` : ''}. {stoppedWords(s.end.stopped_at) ?? ''}</p>
		{#if open && !surveying}
			<div class="closing" data-testid="mf-end-hold" data-what={s.end.hold?.what} data-recorded={s.end.hold?.recorded}>
				<FinderMark mark={s.end.hold?.recorded ? 'warn' : 'fail'} word={open.title} />
				<p>{open.why} {open.next}</p>
			</div>
		{/if}
		{#if s.end.left_out}
			<div class="closing" data-testid="mf-end-left-out" data-part={s.end.left_out.part} data-ended-by={s.end.left_out.ended_by}>
				<FinderMark mark="warn" word="Not Finished, Left Out" />
				<dl>{#each leftOutFacts(s.end.left_out, label) as [term, said] (term)}<div><dt>{term}</dt><dd>{said}</dd></div>{/each}</dl>
				<p class="aq-small aq-muted">It counts in the time and the exposure and gave no reading.</p>
			</div>
		{/if}
		{#if s.released.length}
			<div class="closing" data-testid="mf-end-released">
				<FinderMark mark="warn" word={s.released.length === 1 ? 'A Hold Was Released' : `${s.released.length} Holds Were Released`} />
				<ul>{#each s.released as r, i (i)}<li>{releasedWords(r)}</li>{/each}</ul>
				{#if releasedMeans(s.released)}<p><strong>{releasedMeans(s.released)}</strong></p>{/if}
			</div>
		{/if}
		{#if passed.length}
			<div class="closing" data-testid="mf-end-passed">
				<FinderMark mark="warn" word={passed.length === 1 ? 'A Limit Was Passed' : 'Limits Were Passed'} />
				<ul>{#each passed as p (p.channel)}<li>{label(p.channel)}: {p.over_db.toFixed(1)} dB over its limit at {p.hz.toFixed(0)} Hz, in burst {p.n}{p.cut ? ', which was cut' : ''}.</li>{/each}</ul>
				{#if passed.some((p) => !p.cut)}<p class="aq-small aq-muted">A burst is cut when a reading passes its limit by more than averaging explains. A smaller passing is named here.</p>{/if}
			</div>
		{/if}
		{#if typedCeilingWords(s.ceiling)}<p data-testid="mf-end-ceiling">{typedCeilingWords(s.ceiling)}</p>{/if}
		<p class="aq-small aq-muted" data-testid="mf-end-means">{NOT_CERTIFIED}</p>
		{#if depends}<p data-testid="mf-end-depends"><strong>How it depends on level.</strong> {depends}</p>{/if}
		{#if s.closing}
			<div class="closing" data-testid="mf-closing" data-verdict={s.closing.verdict} data-surveys={s.closing.surveys} data-again={s.closing.again.length}>
				<div data-testid="mf-closing-first" data-verdict={first?.verdict}>{@render reading(first!, s.closing.again.length ? 'At the End of the Run' : null)}</div>
				{#each s.closing.again as a, i (i)}<div class="later" data-testid="mf-closing-again" data-verdict={a.verdict}>{@render reading(a, `Surveyed Again ${dateWords(a.started_unix)}, by ${a.by}`)}</div>{/each}
				{#if closingHelp(s.closing)}<p data-testid="mf-closing-help">{closingHelp(s.closing)}</p>{/if}
				{#if surveying}<p role="status" data-testid="mf-again-now"><strong>Surveying again.</strong> The drives are on. Stop and Abort are above.</p>
				{:else if finder.again.visible}
					<div class="later" data-testid="mf-again">
						<p>{againWords(s)} <strong>The drives come on as soon as you press it.</strong> Leave the article mounted as it was, and let it rest first.</p>
						<label for="mf-again-name">Your name, kept with the survey</label>
						<div class="row"><input id="mf-again-name" class="field" bind:value={() => name, (v) => (typedName = v)} autocomplete="name" maxlength="200" disabled={!finder.isController} data-testid="mf-again-name" />
							<button class="btn" class:off={againWait !== null} aria-disabled={againWait !== null} title={againWait ?? 'One more low-level survey, compared with the opening one'} onclick={() => void surveyAgain()} data-testid="mf-survey-again">Survey Again</button>{#if againWait}<span class="aq-small" data-testid="mf-again-wait">{againWait}</span>{/if}</div>
					</div>
				{/if}
			</div>
		{/if}
		{#if m}
			<div class="model" data-testid="mf-model">
				<h3>Stored Model</h3>
				<dl>
					{@render who()}
					<div><dt>Levels</dt><dd class="num" data-testid="mf-model-levels">{levelsWords(m)}</dd></div>
					<div><dt>Band</dt><dd class="num">{Number(m.band_hz[0].toPrecision(5))} to {Number(m.band_hz[1].toPrecision(5))} Hz, every {Number(m.df_hz.toPrecision(4))} Hz</dd></div>
				</dl>
				<p class="hash mono" title={m.content_hash} data-testid="mf-model-hash">{m.content_hash}</p>
				<p class="aq-small aq-muted">The hash names exactly this model. A test that uses it records it, so you can tell later which model it was.</p>
				<p class="path mono" data-testid="mf-model-folder">{m.folder}</p>
				{#if gone}<p data-testid="mf-model-gone"><strong>Deleted with the run's folder.</strong> {opening === 'done' ? 'The project keeps its own copy.' : 'It was not opened, so no project here has it.'}</p>{/if}
				<div class="row">
					{#if !gone || opening === 'done'}<button class="btn primary" data-testid="mf-open-model" data-status={opening} aria-busy={opening === 'working'} disabled={opening === 'working'} onclick={() => void modelOpener.open(m.folder, gone ? undefined : (s.closing?.again.length ?? 0))}>{opening === 'working' ? 'Opening the Model' : opening === 'done' ? 'Show the Model' : 'Open the Model'}</button>{/if}
					<button class="btn sm" onclick={() => void copy(m.content_hash)} data-testid="mf-copy-hash">Copy Hash</button>
					<span class="aq-small" role="status">{copied ?? ''}</span>
				</div>
				{#if opening === 'refused' && modelOpener.refusal}<p role="alert" class="aq-small" data-testid="mf-open-refused">The model did not open. {modelOpener.refusal.message}</p>{/if}
			</div>
		{:else}
			<p data-testid="mf-no-model"><strong>No model was stored.</strong> {s.model_problem ?? ''}</p>
			<dl data-testid="mf-end-article">{@render who()}</dl>
		{/if}
		{#if finder.record}
			<RunRecordLine record={finder.record} ended actions={false} />
			{#if !surveying && !lost}<RunOpenActions record={finder.record} {opener} />{/if}
		{/if}
	</section>
{/if}

<style>
	.end {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	h2 {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}

	h3 {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	ul {
		margin: 0;
		padding-left: var(--sp-4);
		font-size: var(--text-sm);
	}

	p {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.later {
		padding-top: var(--sp-2);
		border-top: 1px solid var(--line-2);
	}

	.closing,
	.model {
		display: flex;
		flex-direction: column;
		gap: var(--sp-1);
		padding: var(--sp-2) var(--sp-3);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	dl {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
		gap: var(--sp-1) var(--sp-3);
		margin: 0;
	}

	dt {
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	dd {
		margin: 0;
		font-size: var(--text-sm);
	}

	.hash,
	.path {
		font-size: var(--text-xs);
		overflow-wrap: anywhere;
		user-select: all;
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
	}
</style>
