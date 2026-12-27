<script lang="ts">
	/**
	 * The Identification card. Where the run's FRF comes from: identified at the start of the run, or a stored
	 * model of the same article. A model is chosen by its folder and previewed: the control service
	 * says what it is and what a load would answer, and the load is held to the model previewed.
	 * What the service says of it is shown as it says it. A load is for one run.
	 */
	import NumberField from '../NumberField.svelte';
	import { formatNumber } from '$lib/viz/format';
	import { tick } from 'svelte';
	import type { MimoModelIdentityItem, MimoModelLedger, MimoModelMode } from '$lib/protocol/mimo';
	import ModelBurst from './ModelBurst.svelte';
	import ModelClimb from './ModelClimb.svelte';
	import ModelHolds from './ModelHolds.svelte';
	import ModelIdentity from './ModelIdentity.svelte';
	import ModelMark from './ModelMark.svelte';
	import { MODE_WORDS, VERDICT_WORDS, channelWords, checkedWords, differenceWords, gateValue, ledgerProblemWords, ledgerWords, levelWords, levelsWords, madeWords, modeNotOffered, modelName, notRecordedWords, openHolds, plainWords, rateWords, refreshWords, refusedWords, sentence, setupWords, timeRows, when, notCheckedWords } from './model';
	import { MODEL_VERBS, type StoredModel } from './storedModel.svelte';

	interface Props {
		model: StoredModel;
	}
	let { model }: Props = $props();

	const d = $derived(model.draft);
	const locked = $derived(model.host.locked);
	const ALL: MimoModelMode[] = ['compare', 'step', 'start_at_level'];
	/** A mode the test type does not have is not shown as one that waits. */
	const MODES = $derived(ALL.filter((m) => !modeNotOffered(p, m) && !(m === 'start_at_level' && !model.host.startAtLevel)));
	const levelWhy = $derived(model.startAtLevelWhy);
	const loadWhy = $derived(model.loadWhy);
	const loaded = $derived(model.current);
	/** What this model's last check on its own unit and setup read, before this load. */
	const before = $derived(loaded?.history.last_own ?? null);
	const refusal = $derived(model.host.refusal?.verb === MODEL_VERBS.load ? model.host.refusal : null);
	const p = $derived(model.previewed?.preview ?? null);
	const previewWhy = $derived(model.previewWhy);
	const previewRefusal = $derived(model.host.refusal?.verb === MODEL_VERBS.preview ? model.host.refusal : null);
	const previewing = $derived(model.host.busy === MODEL_VERBS.preview);
	const ledger = $derived<MimoModelLedger | null>(p?.ledger ?? null);
	/** The model loaded says how it stands once it is there, so a preview's word on that is not said twice. */
	const compared = $derived(loaded && !model.stale ? null : (p?.comparison ?? null));
	/** Why the model cannot stand in for this test's identification, first and in one sentence. */
	const cannot = $derived(compared ? refusedWords(compared, model.host.acq.rows, model.host.oneControl) : null);
	const burst = $derived((model.stale ? null : loaded?.burst) ?? p?.burst ?? null);
	const time = $derived((model.stale ? null : loaded?.time) ?? p?.time ?? null);
	const refreshed = $derived(refreshWords(loaded?.refresh, loaded?.mode_in_force ?? loaded?.mode));
	const unread = $derived(notCheckedWords(loaded));
	const FEW = 6;
	const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;
	const loading = $derived(model.host.busy === MODEL_VERBS.load);
	const lines = (i: Parameters<typeof channelWords>[0]) => channelWords(i, model.host.acq.rows, model.host.oneControl);

	/** The button is off while it loads, so the focus goes on to what was loaded. */
	let report = $state<HTMLElement | null>(null);
	async function loadIt() {
		const done = await model.load();
		await tick();
		if (done && (document.activeElement === null || document.activeElement === document.body)) report?.focus();
	}

	/** Left and right move between the modes, as in any set of radio buttons. */
	function onModeKey(e: KeyboardEvent) {
		const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
		if (!step || locked) return;
		e.preventDefault();
		const open = MODES.filter((m) => !(m === 'start_at_level' && levelWhy !== null));
		const to = open[(open.indexOf(d.mode) + step + open.length) % open.length];
		d.mode = to;
		(e.currentTarget as HTMLElement).querySelector<HTMLElement>(`[data-mode="${to}"]`)?.focus();
	}
</script>

{#snippet differences(x: Parameters<typeof channelWords>[0] & { differences: MimoModelIdentityItem[] })}
	{#each lines(x) as t (t)}<p class="aq-small" data-testid="model-channel-words">{t}</p>{/each}
	{#if x.differences.length}
		<details open={x.differences.length <= FEW}>
			<summary>{count(x.differences.length, 'difference')} between the model and this test</summary>
			<table class="aq-table" data-testid="model-differences">
				<thead><tr><th>Different</th><th>In the Model</th><th>In This Test</th></tr></thead>
				<tbody>
					{#each x.differences as y, i (i)}
						{@const w = differenceWords(y)}
						<tr><td>{w.where}</td><td>{w.model}</td><td>{w.test}</td></tr>
					{/each}
				</tbody>
			</table>
		</details>
	{/if}
{/snippet}

<div class="source" data-testid="model-source" data-source={d.source}>
	<div class="aq-seg" role="radiogroup" aria-label="Identification">
		<button type="button" role="radio" aria-checked={d.source === 'identify'} disabled={locked} onclick={() => (d.source = 'identify')} data-testid="source-identify">Identify at the Start of the Run</button>
		<button type="button" role="radio" aria-checked={d.source === 'model'} disabled={locked} onclick={() => (d.source = 'model')} data-testid="source-model">Start From a Stored Model</button>
	</div>
	<p class="help">
		{d.source === 'identify'
			? 'The run measures the response to the drive before anything drives at test level.'
			: 'An identification kept from an earlier test of the same article, compared with this one or used in its place after a check burst.'}
	</p>
	{#if d.source === 'identify' && model.toRemove}
		<p class="aq-notice warn aq-small" role="status" data-testid="model-to-remove">The service still holds a stored model for this run. Apply Setup removes it.</p>
	{/if}

	{#if d.source === 'model'}
		<div class="model" data-testid="model-fields">
			{#if model.recents.list.length}
				<div class="tf">
					<label class="lbl" for="mm-recent">Recent models</label>
					<select id="mm-recent" class="field" value={model.recents.list.some((r) => r.path === d.path) ? d.path : ''} disabled={locked || previewing} onchange={(e) => model.useRecent(e.currentTarget.value)} data-testid="model-recent">
						<option value="">Choose a model</option>
						{#each model.recents.list as r (r.path)}<option value={r.path}>{r.name} ({r.path})</option>{/each}
					</select>
					<p class="help">Models stored or loaded on this computer's screens, in any test type. Choosing one fills in its folder and previews it.</p>
				</div>
			{/if}
			<div class="tf">
				<label class="lbl" for="mm-path">Model folder</label>
				<input id="mm-path" class="field mono" value={d.path} oninput={(e) => model.setPath(e.currentTarget.value)} disabled={locked} placeholder="Full path on the computer that runs the test" autocomplete="off" spellcheck="false" data-testid="model-path" />
			</div>
			<div class="aq-actions">
				<button class="btn" disabled={previewWhy !== null || previewing} title={previewWhy ?? undefined} onclick={() => model.preview()} data-testid="model-preview-go">{previewing ? 'Reading' : p ? 'Preview Again' : 'Preview Model'}</button>
				{#if previewWhy && !locked && !previewing}<span class="aq-small why" data-testid="model-preview-why">{previewWhy}</span>{/if}
			</div>
			<p class="help">Shows what the model is and compares it with the setup the control service holds. Nothing is loaded. The load then takes this model only: a folder changed since is refused.</p>
			{#if previewRefusal}
				<p class="aq-notice warn aq-small" role="alert" data-testid="model-preview-refusal"><span><strong>{previewRefusal.title}.</strong> {[plainWords(previewRefusal.message), ...previewRefusal.facts].join(' ')}</span></p>
			{/if}
			{#if p}
				{@const own = p.ledger.last_own}
				{@const last = p.ledger.last}
				<section class="report" aria-label="The model in the folder" data-testid="model-preview" data-hash={p.content_hash}>
					<h4>{modelName(p)}</h4>
					<dl>
						<div><dt>Made</dt><dd data-testid="model-made">{madeWords(p.made)}</dd></div>
						<div><dt>Measured</dt><dd>{when(p.made.at_unix)}</dd></div>
						<div><dt>Measured with</dt><dd>{count(p.setup.controls, 'control')}, {count(p.setup.drives, 'drive')}{p.setup.limits ? `, ${count(p.setup.limits, 'limit channel')}` : ''}{p.setup.declared?.fixture?.name ? `; fixture ${p.setup.declared.fixture.name}` : ''}</dd></div>
						<div><dt>Band</dt><dd class="num">{formatNumber(p.band_hz[0])} to {formatNumber(p.band_hz[1])} Hz, lines {formatNumber(p.df_hz)} Hz apart</dd></div>
						<div><dt>{p.levels.length === 1 ? 'Level' : 'Levels'}</dt><dd data-testid="model-levels">{levelsWords(p)}</dd></div>
						<div>
							<dt>Last verdict</dt>
							<dd data-testid="model-last-verdict" data-verdict={own?.verdict ?? ''}>
								{#if own}<ModelMark mark={VERDICT_WORDS[own.verdict].mark} word={VERDICT_WORDS[own.verdict].word} /> {ledgerWords(own)}, {when(own.at_unix)}{:else}{p.ledger.problem ? 'Not known' : 'This copy is not checked yet on its own unit and setup.'}{/if}
							</dd>
						</div>
						{#if last && last.seq !== own?.seq}
							<div><dt>Last check</dt><dd data-testid="model-last-check"><ModelMark mark={VERDICT_WORDS[last.verdict].mark} word={VERDICT_WORDS[last.verdict].word} /> {ledgerWords(last)}, {when(last.at_unix)}</dd></div>
						{/if}
						<div><dt>Content hash</dt><dd class="mono" data-testid="model-hash">{p.content_hash}</dd></div>
					</dl>
					{#if p.ledger.problem}
						<p class="aq-notice warn aq-small" data-testid="model-preview-ledger-problem"><ModelMark mark="fail" word="Ledger Not Usable" /> <span>{ledgerProblemWords(p.ledger.problem)}</span></p>
					{/if}
					{#if ledger?.not_recorded}
						<p class="aq-notice warn aq-small" data-testid="model-preview-not-recorded"><ModelMark mark="fail" word="Hold Not Recorded" /> <span>{notRecordedWords(ledger.not_recorded)}</span></p>
					{/if}
					<ModelClimb climb={p.climb} testid="model-preview-climb" />
					<ModelHolds holds={openHolds({ history: p.ledger })} testid="model-preview-open-hold" />
				</section>
			{/if}

			<h4>On the Station Now</h4>
			<ModelIdentity {model} disabled={locked} idPrefix="model" />
			<div class="untouched">
				<label class="aq-switch" for="mm-untouched">
					<input id="mm-untouched" type="checkbox" role="switch" checked={model.untouched !== null} disabled={locked} onchange={(e) => (model.untouched = e.currentTarget.checked ? '' : null)} data-testid="model-untouched" />
					<span class="track" aria-hidden="true"><span class="thumb"></span></span>
					<span>Nothing was touched since the model was measured</span>
					<span class="word">{model.untouched !== null ? 'On' : 'Off'}</span>
				</label>
				<p class="help">Neither the article, its mounting, the gauges nor {model.host.drives.length === 1 ? 'the drive' : 'the drives'}. Off: the setup counts as re-mounted. It is your statement, kept with the run, and is asked for again for every run.</p>
				{#if model.untouched !== null}
					<div class="tf">
						<label class="lbl" for="mm-untouched-why">How you know</label>
						<input id="mm-untouched-why" class="field" bind:value={model.untouched} disabled={locked} placeholder="For example: the article has not left the fixture since the survey." autocomplete="off" data-testid="model-untouched-why" />
					</div>
					<div class="tf">
						<label class="lbl" for="mm-untouched-name">Your name</label>
						<input id="mm-untouched-name" class="field" bind:value={model.vouchedBy} disabled={locked} autocomplete="name" data-testid="model-untouched-name" />
					</div>
				{/if}
			</div>

			{#if p && !(loaded && !model.stale)}
				<section class="report" aria-label="The model against this setup" data-testid="model-compared" data-setup={compared?.identity.setup ?? ''} data-stale={model.previewStale}>
					{#if compared}
						{@const setup = setupWords(compared.identity.setup, compared.identity.unit, compared.identity.not_same_because)}
						<div class="top">
							<h4>Against This Setup</h4>
							<ModelMark mark={setup.mark} word={setup.word} />
						</div>
						{#if model.previewStale}
							<p class="aq-notice warn aq-small" data-testid="model-preview-stale">What is entered has changed since this comparison. Preview the model again.</p>
						{:else if model.setupDiffers}
							<p class="aq-notice warn aq-small" data-testid="model-preview-unapplied">Compared with the setup the control service holds, which is not the one on this screen. Apply the setup and preview the model again to compare that one.</p>
						{/if}
						{#if cannot}<p class="aq-notice warn aq-small" data-testid="model-would-refuse"><span><strong>{cannot}</strong> Compare can still be tried: it uses nothing of the model.</span></p>{/if}
						<p class="aq-small">{setup.text}</p>
						{#if rateWords(compared.identity.differences)}<p class="aq-notice warn aq-small" data-testid="model-rate">{rateWords(compared.identity.differences)}</p>{/if}
						{@render differences(compared.identity)}
						{#if compared.lines && compared.lines.known < compared.lines.band}{@const half = compared.lines.known * 2 < compared.lines.band}<p class={half ? 'aq-notice warn aq-small' : 'aq-small'} data-testid="model-lines">The model has {compared.lines.known} of the test's {compared.lines.band} lines.{half ? ' A check needs half of them for a verdict, so it would read Not Judged. Use a test in the band the model was measured in, or measure the model over this band.' : ''}</p>{/if}
					{:else}
						<h4>Against This Setup</h4>
						<p class="aq-small" data-testid="model-not-compared">{#if model.unnamed}Not compared yet. {model.unnamed} Then compare again.{:else}Not compared yet: the model is compared with a setup the control service holds. {p.modes.step.refusal ? plainWords(p.modes.step.refusal.message) : ''}{/if}</p>
					{/if}
					<div class="aq-actions">
						<button class="btn sm" disabled={previewWhy !== null || previewing} title={previewWhy ?? undefined} onclick={() => model.preview()} data-testid="model-compare-again">Compare Again</button>
						{#if !compared || model.setupDiffers}
							<button class="btn sm" disabled={previewWhy !== null || previewing || model.applyWhy !== null} title={model.applyWhy ?? (model.status?.state === 'finished' ? 'Applies the setup, which clears the finished run, and compares. Nothing is loaded.' : 'Applies the setup and compares. Nothing is loaded.')} onclick={() => model.applyAndPreview()} data-testid="model-apply-compare">Apply Setup and Compare</button>
						{/if}
					</div>
				</section>
			{/if}

			{#if time || burst}
				<section class="report" aria-label="What the start costs" data-testid="model-time">
					{#if burst}<ModelBurst {burst} testid="model-source-burst" />{/if}
					{#if time}
						<h4>Drive Time Before the Schedule</h4>
						<table class="aq-table">
							<thead><tr><th>The Run</th><th>It Plays First</th><th class="num">Drive Time</th>{#if model.host.takesRecent}<th class="num">With a Check Already Made</th>{/if}</tr></thead>
							<tbody>
								{#each timeRows(time) as t (t.id)}
									<tr class:chosen={(t.id === 'identify') === (d.mode === 'compare')} data-testid="model-time-{t.id}"><td>{t.label}</td><td>{t.plays}</td><td class="num">{t.burst}</td>{#if model.host.takesRecent}<td class="num">{t.without}</td>{/if}</tr>
								{/each}
							</tbody>
						</table>
						<p class="aq-small" data-testid="model-time-message">{time.message}</p>
						{#if model.host.takesRecent}<p class="help">With a check already made no burst plays: the check made at the end of the last test stands for this one. Only on the same setup, within five minutes, with nothing driven since. It is read again for this run, and must read Current. You ask for it when the run holds.</p>{/if}
					{/if}
				</section>
			{/if}

			<h4>Mode</h4>
			<!-- svelte-ignore a11y_interactive_supports_focus -->
			<div class="aq-seg" role="radiogroup" aria-label="How the model is used" onkeydown={onModeKey}>
				{#each MODES as m (m)}
					<button type="button" role="radio" aria-checked={d.mode === m} tabindex={d.mode === m ? 0 : -1} data-mode={m} disabled={locked || (m === 'start_at_level' && levelWhy !== null)} onclick={() => (d.mode = m)} title={m === 'start_at_level' ? (levelWhy ?? undefined) : undefined} data-testid="model-mode-{m}">{MODE_WORDS[m].label}</button>
				{/each}
			</div>
			<p class="help" data-testid="model-mode-help">{MODE_WORDS[d.mode].help}</p>
			{#if d.mode !== 'compare' && cannot}<p class="aq-notice warn aq-small" data-testid="model-mode-refused"><span>{MODE_WORDS[d.mode].label} is refused for this model: {cannot}</span></p>{/if}
			{#if !MODES.includes('start_at_level')}<p class="help" data-testid="model-no-level">This test type has no Start at Level: it plays the test's own schedule.</p>{/if}
			{#if levelWhy && !locked && MODES.includes('start_at_level')}
				<p class="help" data-testid="model-level-why"><strong>Start at Level is not available.</strong> {plainWords(levelWhy)}</p>
			{/if}
			{#if d.mode !== 'compare' && model.host.modeNote}
				<p class="help" data-testid="model-held-note">{model.host.modeNote}</p>
			{/if}

			<div class="aq-fields">
				<NumberField id="mm-level" label="Level to read" unit="dB" step={1} nullable="Highest" fallback={-20} bind:value={d.level_db} errors={d.level_db !== null && !Number.isFinite(d.level_db) ? ['Give a number in dB.'] : []} help="Of the levels stored, the one whose response is nearest to this, relative to the reference. Usual: the highest." disabled={locked} testid="model-level" />
			</div>
			{#if d.mode !== 'compare' || model.host.afterInCompare}
				<div class="tog">
					<label class="aq-switch" for="mm-after">
						<input id="mm-after" type="checkbox" role="switch" bind:checked={d.check_after} disabled={locked} data-testid="model-check-after" />
						<span class="track" aria-hidden="true"><span class="thumb"></span></span>
						<span>Check again after the run</span>
						<span class="word">{d.check_after ? 'On' : 'Off'}</span>
					</label>
					<p class="help">Plays the check burst again once the run has completed, at the same level. A small drift is kept beside the model as its refresh. A change holds the next run that uses the model.{model.host.takesRecent ? ' In a series this check also stands for the one before the next test.' : ''}</p>
				</div>
			{/if}

			<div class="aq-actions">
				<button class="btn" disabled={loadWhy !== null || loading} title={loadWhy ?? undefined} onclick={loadIt} data-testid="model-load">{loading ? 'Loading' : model.applyBeforeLoad ? 'Apply Setup and Load' : loaded ? 'Load Again' : 'Load Model'}</button>
				{#if loadWhy}<span class="aq-small why" data-testid="model-load-why">{loadWhy}</span>{/if}
			</div>
			{#if refusal}
				<p class="aq-notice warn aq-small" role="alert" data-testid="model-refusal"><span><strong>{refusal.title}.</strong> {[plainWords(refusal.message), ...refusal.facts].join(' ')}</span></p>
			{/if}

			{#if loaded}
				{@const setup = setupWords(loaded.identity.setup, loaded.identity.unit, loaded.identity.not_same_because)}
				<section class="report" aria-label="The model loaded" data-testid="model-report" data-setup={loaded.identity.setup} data-stale={model.stale}>
					<div class="top">
						<h4 tabindex="-1" bind:this={report}>{modelName(loaded)}</h4>
						<ModelMark mark={setup.mark} word={setup.word} />
					</div>
					{#if model.stale}<p class="aq-notice warn aq-small" data-testid="model-stale">What is entered has changed since this model was loaded. Load it again.</p>{/if}
					<p class="aq-small">{setup.text}</p>
					{#if refreshed}<p class="aq-small" data-testid="model-refresh" data-used={loaded.refresh?.used?.seq ?? ''}>{refreshed}</p>{/if}
					{#if unread}<p class="aq-small" data-testid="model-loaded-not-checked">{unread}</p>{/if}
					<dl>
						<div><dt>Measured on</dt><dd>{loaded.source === 'SIM' ? 'The simulator' : 'Hardware'}</dd></div>
						<div><dt>Level read</dt><dd>{levelWords(loaded)}</dd></div>
						{#if checkedWords(loaded.level)}<div><dt>Checked against</dt><dd data-testid="model-checked-against">{checkedWords(loaded.level)}</dd></div>{/if}
						<div><dt>Mode</dt><dd>{MODE_WORDS[loaded.mode].label}</dd></div>
						<div><dt>Lines covered</dt><dd class="num">{loaded.lines.known} of {loaded.lines.band} in the test's band</dd></div>
						<div><dt>Gates</dt><dd class="num">Current under {gateValue(loaded.gates.current_below)}, Changed over {gateValue(loaded.gates.changed_above)}, {loaded.gates.basis === 'repeat' ? "from the model's own repeated survey" : 'the standard ones: the model has no repeated survey'}</dd></div>
						<div>
							<dt>Last verdict</dt>
							<dd data-testid="model-loaded-verdict" data-verdict={before?.verdict ?? ''}>
								{#if before}<ModelMark mark={VERDICT_WORDS[before.verdict].mark} word={VERDICT_WORDS[before.verdict].word} /> {ledgerWords(before)}, {when(before.at_unix)}{:else}{loaded.history.problem ? 'Not known' : 'This copy is not checked yet on its own unit and setup.'}{/if}
							</dd>
						</div>
						<div><dt>Content hash</dt><dd class="mono">{loaded.content_hash}</dd></div>
						<div><dt>Ledger</dt><dd class="mono">{loaded.ledger}</dd></div>
					</dl>
					{#if loaded.history.problem && loaded.mode !== 'compare'}
						<p class="aq-notice warn aq-small" data-testid="model-loaded-ledger-problem"><ModelMark mark="fail" word="Ledger Not Usable" /> <span>{ledgerProblemWords(loaded.history.problem)}</span></p>
					{/if}
					{#if loaded.history.not_recorded && loaded.mode !== 'compare'}
						<p class="aq-notice warn aq-small" data-testid="model-loaded-not-recorded"><ModelMark mark="fail" word="Hold Not Recorded" /> <span>{notRecordedWords(loaded.history.not_recorded)}</span></p>
					{/if}
					{#if loaded.mode !== 'compare'}<ModelHolds holds={openHolds(loaded)} testid="model-loaded-open-hold" />{/if}
					<!-- the preview above says it of the same model -->
					{#if p?.content_hash !== loaded.content_hash}<ModelClimb climb={loaded.climb} testid="model-loaded-climb" />{/if}
					{@render differences(loaded.identity)}
					{#if loaded.outside?.band_hz}
						<p class="aq-notice warn aq-small" data-testid="model-outside"><span>This test's band goes past the model's: {formatNumber(loaded.outside.band_hz.asked[0])} to {formatNumber(loaded.outside.band_hz.asked[1])} Hz asked, {formatNumber(loaded.outside.band_hz.measured[0])} to {formatNumber(loaded.outside.band_hz.measured[1])} Hz measured.</span></p>
					{/if}
					{#if loaded.outside && (loaded.outside.overall_db || loaded.outside.gauges.length)}
						<p class="help" data-testid="model-outside-level">Measured at {loaded.outside.overall_db ? `${formatNumber(loaded.outside.overall_db.measured, 3)} dB` : 'a lower response'}: how the article answers at full level is not known from the model.</p>
					{/if}
				</section>
			{/if}
		</div>
	{/if}
</div>

<style>
	.source {
		margin-bottom: var(--sp-3);
	}

	.model {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		margin-top: var(--sp-3);
	}

	h4 {
		margin: 0;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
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
		margin: 4px 0 0;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.untouched .tf {
		margin-top: var(--sp-2);
	}

	.why {
		color: var(--text-2);
	}

	.report {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-3);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.report .top {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: var(--sp-2);
		font-size: var(--text-sm);
	}


	.chosen td {
		font-weight: var(--weight-strong);
	}

	dl {
		display: flex;
		flex-direction: column;
		gap: 3px;
		margin: 0;
		font-size: var(--text-xs);
	}

	dl div {
		display: grid;
		grid-template-columns: 110px minmax(0, 1fr);
		gap: var(--sp-2);
	}

	dt {
		color: var(--text-3);
	}

	dd {
		margin: 0;
		overflow-wrap: anywhere;
	}
</style>
