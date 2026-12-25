<script lang="ts">
	/**
	 * Where the run's FRF comes from: identified at the start of the run, or a stored
	 * model of the same article. A model is chosen by its folder and previewed: the control service
	 * says what it is and what a load would answer, and the load is held to the model previewed.
	 * What the service says of it is shown as it says it. A load is for one run.
	 */
	import NumberField from '../NumberField.svelte';
	import { formatNumber } from '$lib/viz/format';
	import type { MimoModelMode } from '$lib/protocol/mimo';
	import { refusalFacts } from '../words';
	import MimoModelIdentity from './MimoModelIdentity.svelte';
	import MimoModelMark from './MimoModelMark.svelte';
	import { MODE_WORDS, SETUP_WORDS, VERDICT_WORDS, differenceWords, ledgerProblemWords, ledgerWords, levelWords, levelsWords, madeWords, modelName, notRecordedWords, openHoldWords, sentence } from './mimoModel';
	import type { MimoState } from './mimoStore.svelte';

	interface Props {
		mimo: MimoState;
	}
	let { mimo }: Props = $props();

	const d = $derived(mimo.model);
	const locked = $derived(mimo.locked);
	const MODES: MimoModelMode[] = ['compare', 'step', 'start_at_level'];
	const levelWhy = $derived(mimo.startAtLevelWhy);
	const loadWhy = $derived(mimo.modelLoadWhy);
	const loaded = $derived(mimo.status?.state === 'finished' ? null : (mimo.status?.model ?? null));
	/** What this model's last check on its own unit and setup read, before this load. */
	const before = $derived(loaded?.history.last_own ?? null);
	const refusal = $derived(mimo.refusal?.verb === 'Load Model' ? mimo.refusal : null);
	const p = $derived(mimo.previewed?.preview ?? null);
	const previewWhy = $derived(mimo.modelPreviewWhy);
	const previewRefusal = $derived(mimo.refusal?.verb === 'Preview Model' ? mimo.refusal : null);
	const previewing = $derived(mimo.busy === 'Preview Model');
	/** The model loaded says how it stands once it is there, so a preview's word on that is not said twice. */
	const compared = $derived(loaded && !mimo.modelStale ? null : (p?.comparison ?? null));
	/** What a load in the mode chosen would be refused with, as the service holds the setup. */
	const wouldRefuse = $derived(p && compared && !mimo.previewStale && !mimo.applyBeforeLoad ? p.modes[d.mode].refusal : null);
	const when = (unix: number) => new Date(unix * 1000).toLocaleString();
	const loading = $derived(mimo.busy === 'Load Model');
	const mismatched = $derived(loaded ? [...loaded.identity.only_in_model.map((r) => `The model's channel ${r.channel} (${r.label}) has no match in this test.`), ...loaded.identity.only_in_test.map((r) => `This test's channel ${r.channel} (${r.label}) has no match in the model.`)] : []);
</script>

<div class="source" data-testid="model-source" data-source={d.source}>
	<div class="aq-seg" role="radiogroup" aria-label="Identification">
		<button type="button" role="radio" aria-checked={d.source === 'identify'} disabled={locked} onclick={() => (d.source = 'identify')} data-testid="source-identify">Identify at the Start of the Run</button>
		<button type="button" role="radio" aria-checked={d.source === 'model'} disabled={locked} onclick={() => (d.source = 'model')} data-testid="source-model">Start From a Stored Model</button>
	</div>
	<p class="help">
		{d.source === 'identify'
			? "The run measures the noise floor and the FRF before anything drives at test level."
			: 'An identification kept from an earlier test of the same article. The run plays a low-level check against it before using it.'}
	</p>
	{#if d.source === 'identify' && mimo.modelToRemove}
		<p class="aq-notice warn aq-small" role="status" data-testid="model-to-remove">The service still holds a stored model for this run. Apply Setup removes it.</p>
	{/if}

	{#if d.source === 'model'}
		<div class="model" data-testid="model-fields">
			{#if d.recent.length}
				<div class="tf">
					<label class="lbl" for="mm-recent">Recent models</label>
					<select id="mm-recent" class="field" value={d.recent.some((r) => r.path === d.path) ? d.path : ''} disabled={locked || previewing} onchange={(e) => mimo.useRecent(e.currentTarget.value)} data-testid="model-recent">
						<option value="">Choose a model</option>
						{#each d.recent as r (r.path)}<option value={r.path}>{r.name} ({r.path})</option>{/each}
					</select>
					<p class="help">Models stored or loaded on this screen. Choosing one fills in its folder and previews it.</p>
				</div>
			{/if}
			<div class="tf">
				<label class="lbl" for="mm-path">Model folder</label>
				<input id="mm-path" class="field mono" value={d.path} oninput={(e) => mimo.setModelPath(e.currentTarget.value)} disabled={locked} placeholder="Full path on the computer that runs the test" autocomplete="off" spellcheck="false" data-testid="model-path" />
			</div>
			<div class="aq-actions">
				<button class="btn" disabled={previewWhy !== null || previewing} title={previewWhy ?? undefined} onclick={() => mimo.previewModel()} data-testid="model-preview-go">{previewing ? 'Reading' : p ? 'Preview Again' : 'Preview Model'}</button>
				{#if previewWhy && !locked && !previewing}<span class="aq-small why" data-testid="model-preview-why">{previewWhy}</span>{/if}
			</div>
			<p class="help">Shows what the model is and compares it with the setup the control service holds. Nothing is loaded. The load then takes this model only: a folder changed since is refused.</p>
			{#if previewRefusal}
				<p class="aq-notice warn aq-small" role="alert" data-testid="model-preview-refusal"><span><strong>{previewRefusal.title}.</strong> {previewRefusal.message}</span></p>
			{/if}
			{#if p}
				{@const own = p.ledger.last_own}
				{@const last = p.ledger.last}
				<section class="report" aria-label="The model in the folder" data-testid="model-preview" data-hash={p.content_hash}>
					<h4>{modelName(p)}</h4>
					<dl>
						<div><dt>Made</dt><dd data-testid="model-made">{madeWords(p.made)}</dd></div>
						<div><dt>Measured</dt><dd>{when(p.made.at_unix)}</dd></div>
						<div><dt>Measured with</dt><dd>{p.setup.controls} controls, {p.setup.drives} drives{p.setup.limits ? `, ${p.setup.limits} limit channels` : ''}{p.setup.declared?.fixture?.name ? `; fixture ${p.setup.declared.fixture.name}` : ''}</dd></div>
						<div><dt>Band</dt><dd class="num">{formatNumber(p.band_hz[0])} to {formatNumber(p.band_hz[1])} Hz, lines {formatNumber(p.df_hz)} Hz apart</dd></div>
						<div><dt>{p.levels.length === 1 ? 'Level' : 'Levels'}</dt><dd data-testid="model-levels">{levelsWords(p)}</dd></div>
						<div>
							<dt>Last verdict</dt>
							<dd data-testid="model-last-verdict" data-verdict={own?.verdict ?? ''}>
								{#if own}<MimoModelMark mark={VERDICT_WORDS[own.verdict].mark} word={VERDICT_WORDS[own.verdict].word} /> {ledgerWords(own)}, {when(own.at_unix)}{:else}{p.ledger.problem ? 'Not known' : 'Not checked yet on its own unit and setup.'}{/if}
							</dd>
						</div>
						{#if last && last.seq !== own?.seq}
							<div><dt>Last check</dt><dd data-testid="model-last-check"><MimoModelMark mark={VERDICT_WORDS[last.verdict].mark} word={VERDICT_WORDS[last.verdict].word} /> {ledgerWords(last)}, {when(last.at_unix)}</dd></div>
						{/if}
						<div><dt>Content hash</dt><dd class="mono" data-testid="model-hash">{p.content_hash}</dd></div>
					</dl>
					{#if p.ledger.problem}
						<p class="aq-notice warn aq-small" data-testid="model-preview-ledger-problem"><MimoModelMark mark="fail" word="Record Not Usable" /> <span>{ledgerProblemWords(p.ledger.problem)}</span></p>
					{/if}
					{#if p.ledger.not_recorded}
						<p class="aq-notice warn aq-small" data-testid="model-preview-not-recorded"><MimoModelMark mark="fail" word="Holds Cannot Be Recorded" /> <span>{notRecordedWords(p.ledger.not_recorded)}</span></p>
					{/if}
					{#if p.ledger.open_hold}
						<p class="aq-notice warn aq-small" data-testid="model-preview-open-hold"><MimoModelMark mark="fail" word="Open Hold" /> <span>{openHoldWords(p.ledger.open_hold)}</span></p>
					{/if}
				</section>
			{/if}

			<h4>On the Station Now</h4>
			<MimoModelIdentity {mimo} disabled={locked} idPrefix="model" />
			<div class="untouched">
				<label class="aq-switch" for="mm-untouched">
					<input id="mm-untouched" type="checkbox" role="switch" checked={mimo.untouched !== null} disabled={locked} onchange={(e) => (mimo.untouched = e.currentTarget.checked ? '' : null)} data-testid="model-untouched" />
					<span class="track" aria-hidden="true"><span class="thumb"></span></span>
					<span>Nothing was touched since the model was measured</span>
					<span class="word">{mimo.untouched !== null ? 'On' : 'Off'}</span>
				</label>
				<p class="help">Neither the article, its mounting, the gauges nor the drives. Off: the setup counts as re-mounted. It is your statement, kept with the run, and is asked for again for every run.</p>
				{#if mimo.untouched !== null}
					<div class="tf">
						<label class="lbl" for="mm-untouched-why">How you know</label>
						<input id="mm-untouched-why" class="field" bind:value={mimo.untouched} disabled={locked} placeholder="For example: the article has not left the fixture since the survey." autocomplete="off" data-testid="model-untouched-why" />
					</div>
				{/if}
			</div>

			{#if p && !(loaded && !mimo.modelStale)}
				<section class="report" aria-label="The model against this setup" data-testid="model-compared" data-setup={compared?.identity.setup ?? ''} data-stale={mimo.previewStale}>
					{#if compared}
						{@const setup = SETUP_WORDS[compared.identity.setup]}
						<div class="top">
							<h4>Against This Setup</h4>
							<MimoModelMark mark={setup.mark} word={setup.word} />
						</div>
						{#if mimo.previewStale}
							<p class="aq-notice warn aq-small" data-testid="model-preview-stale">What is entered has changed since this comparison. Preview the model again.</p>
						{:else if mimo.setupDiffers}
							<p class="aq-notice warn aq-small" data-testid="model-preview-unapplied">Compared with the setup the control service holds, which is not the one on this screen. Apply the setup and preview the model again to compare that one.</p>
						{/if}
						<ul class="aq-small">
							{#each [...compared.cannot_stand_in_because, ...compared.identity.not_same_because] as why, i (i)}<li>{sentence(why)}</li>{:else}<li>{setup.text}</li>{/each}
						</ul>
						{#if compared.lines}<p class="aq-small">The model knows {compared.lines.known} of the test's {compared.lines.band} lines.</p>{/if}
						{#if compared.outside}<p class="aq-small">{compared.outside.message}</p>{/if}
						{#if wouldRefuse}<p class="aq-notice warn aq-small" data-testid="model-would-refuse">{[wouldRefuse.message, ...refusalFacts(wouldRefuse.reason, undefined)].join(' ')}</p>{/if}
					{:else}
						<h4>Against This Setup</h4>
						<p class="aq-small" data-testid="model-not-compared">Not compared. {p.modes.step.refusal?.message ?? ''}</p>
					{/if}
					<div class="aq-actions"><button class="btn sm" disabled={previewWhy !== null || previewing} title={previewWhy ?? undefined} onclick={() => mimo.previewModel()} data-testid="model-compare-again">Compare Again</button></div>
				</section>
			{/if}

			<h4>Mode</h4>
			<div class="aq-seg" role="radiogroup" aria-label="How the model is used">
				{#each MODES as m (m)}
					<button type="button" role="radio" aria-checked={d.mode === m} disabled={locked || (m === 'start_at_level' && levelWhy !== null)} onclick={() => (d.mode = m)} title={m === 'start_at_level' ? (levelWhy ?? undefined) : undefined} data-testid="model-mode-{m}">{MODE_WORDS[m].label}</button>
				{/each}
			</div>
			<p class="help" data-testid="model-mode-help">{MODE_WORDS[d.mode].help}</p>
			{#if levelWhy && !locked}
				<p class="help" data-testid="model-level-why"><strong>Start at Level is not available.</strong> {levelWhy}</p>
			{/if}
			{#if d.mode !== 'compare' && mimo.setup.frf === 'update'}
				<p class="help" data-testid="model-held-note">The setup asks for the FRF to be updated. A model is held for the whole run instead.</p>
			{/if}

			<div class="aq-fields">
				<NumberField id="mm-level" label="Level to read" unit="dB" step={1} nullable="Highest" fallback={-20} bind:value={d.level_db} errors={d.level_db !== null && !Number.isFinite(d.level_db) ? ['Give a number in dB.'] : []} help="Of the levels stored, the one whose response is nearest to this, relative to the reference. Usual: the highest." disabled={locked} testid="model-level" />
			</div>
			{#if d.mode !== 'compare'}
				<div class="tog">
					<label class="aq-switch" for="mm-after">
						<input id="mm-after" type="checkbox" role="switch" bind:checked={d.check_after} disabled={locked} data-testid="model-check-after" />
						<span class="track" aria-hidden="true"><span class="thumb"></span></span>
						<span>Check again after the run</span>
						<span class="word">{d.check_after ? 'On' : 'Off'}</span>
					</label>
					<p class="help">Plays the same low-level check once a run has completed. The reading is recorded and holds nothing.</p>
				</div>
			{/if}

			<div class="aq-actions">
				<button class="btn" disabled={loadWhy !== null || loading} title={loadWhy ?? undefined} onclick={() => mimo.loadModel()} data-testid="model-load">{loading ? 'Loading' : mimo.applyBeforeLoad ? 'Apply Setup and Load' : loaded ? 'Load Again' : 'Load Model'}</button>
				{#if loadWhy}<span class="aq-small why" data-testid="model-load-why">{loadWhy}</span>{/if}
			</div>
			{#if refusal}
				<p class="aq-notice warn aq-small" role="alert" data-testid="model-refusal"><span><strong>{refusal.title}.</strong> {refusal.message}</span></p>
			{/if}

			{#if loaded}
				{@const setup = SETUP_WORDS[loaded.identity.setup]}
				<section class="report" aria-label="The model loaded" data-testid="model-report" data-setup={loaded.identity.setup} data-stale={mimo.modelStale}>
					<div class="top">
						<h4>{modelName(loaded)}</h4>
						<MimoModelMark mark={setup.mark} word={setup.word} />
					</div>
					{#if mimo.modelStale}<p class="aq-notice warn aq-small" data-testid="model-stale">What is entered has changed since this model was loaded. Load it again.</p>{/if}
					<p class="aq-small">{setup.text}</p>
					{#if loaded.identity.not_same_because.length}
						<ul class="aq-small" data-testid="model-not-same">
							{#each loaded.identity.not_same_because as why, i (i)}<li>{sentence(why)}</li>{/each}
						</ul>
					{/if}
					<dl>
						<div><dt>Measured on</dt><dd>{loaded.source === 'SIM' ? 'The simulator' : 'Hardware'}</dd></div>
						<div><dt>Level read</dt><dd>{levelWords(loaded)}</dd></div>
						<div><dt>Mode</dt><dd>{MODE_WORDS[loaded.mode].label}</dd></div>
						<div><dt>Lines known</dt><dd class="num">{loaded.lines.known} of {loaded.lines.band}</dd></div>
						<div><dt>Gates</dt><dd class="num">{formatNumber(loaded.gates.current_below)} and {formatNumber(loaded.gates.changed_above)}, {loaded.gates.basis === 'repeat' ? "from the model's own repeated survey" : 'the usual ones; the model has no repeated survey'}</dd></div>
						<div>
							<dt>Last verdict</dt>
							<dd data-testid="model-loaded-verdict" data-verdict={before?.verdict ?? ''}>
								{#if before}<MimoModelMark mark={VERDICT_WORDS[before.verdict].mark} word={VERDICT_WORDS[before.verdict].word} /> {ledgerWords(before)}, {when(before.at_unix)}{:else}{loaded.history.problem ? 'Not known' : 'Not checked yet on its own unit and setup.'}{/if}
							</dd>
						</div>
						<div><dt>Content hash</dt><dd class="mono">{loaded.content_hash}</dd></div>
						<div><dt>Ledger</dt><dd class="mono">{loaded.ledger}</dd></div>
					</dl>
					{#if loaded.history.problem && loaded.mode !== 'compare'}
						<p class="aq-notice warn aq-small" data-testid="model-loaded-ledger-problem"><MimoModelMark mark="fail" word="Record Not Usable" /> <span>{ledgerProblemWords(loaded.history.problem)}</span></p>
					{/if}
					{#if loaded.history.not_recorded && loaded.mode !== 'compare'}
						<p class="aq-notice warn aq-small" data-testid="model-loaded-not-recorded"><MimoModelMark mark="fail" word="Holds Cannot Be Recorded" /> <span>{notRecordedWords(loaded.history.not_recorded)}</span></p>
					{/if}
					{#if loaded.history.open_hold && loaded.mode !== 'compare'}
						<p class="aq-notice warn aq-small" data-testid="model-loaded-open-hold"><MimoModelMark mark="fail" word="Open Hold" /> <span>{openHoldWords(loaded.history.open_hold)}</span></p>
					{/if}
					{#if loaded.identity.differences.length}
						<table class="aq-table" data-testid="model-differences">
							<thead><tr><th>Different</th><th>In the Model</th><th>In This Test</th></tr></thead>
							<tbody>
								{#each loaded.identity.differences as x, i (i)}
									{@const w = differenceWords(x)}
									<tr><td>{w.where}</td><td>{w.model}</td><td>{w.test}</td></tr>
								{/each}
							</tbody>
						</table>
					{/if}
					{#each mismatched as t, i (i)}<p class="aq-small">{t}</p>{/each}
					{#if loaded.outside}
						<div class="aq-notice warn aq-small" data-testid="model-outside">
							<div>
								<p>{loaded.outside.message}</p>
								<ul>
									{#if loaded.outside.overall_db}<li>Response: this test asks for {formatNumber(loaded.outside.overall_db.asked)} dB; the model was measured to {formatNumber(loaded.outside.overall_db.measured)} dB.</li>{/if}
									{#if loaded.outside.band_hz}<li>Band: this test asks for {formatNumber(loaded.outside.band_hz.asked[0])} to {formatNumber(loaded.outside.band_hz.asked[1])} Hz; the model was measured from {formatNumber(loaded.outside.band_hz.measured[0])} to {formatNumber(loaded.outside.band_hz.measured[1])} Hz.</li>{/if}
									{#each loaded.outside.gauges as g (g.model_channel)}<li>The model's channel {g.model_channel}: {formatNumber(g.asked, 3)} rms asked, {formatNumber(g.highest, 3)} rms the highest measured.</li>{/each}
								</ul>
							</div>
						</div>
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

	.model p,
	.report ul {
		margin: 0;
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

	.report ul {
		padding-left: 18px;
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
