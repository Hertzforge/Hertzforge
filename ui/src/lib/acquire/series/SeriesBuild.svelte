<script lang="ts">
	/**
	 * Building a series by hand (docs/series.md, "Building a Series"): tests from the project's
	 * setups or from the MIMO Random screen, in order, with what passes each; the terms at their
	 * cautious values; the article model and the limits. Building makes the series and loads it for
	 * its first signature. It signs nothing and plays nothing.
	 */
	import { untrack } from 'svelte';
	import type { AppState } from '$lib/app/state.svelte';
	import { formatNumber } from '$lib/viz/format';
	import { saveFile } from '$lib/viz/saveFile';
	import ModelMark from '../model/ModelMark.svelte';
	import type { RunEntry, SavedSetupEntry, SetupListing, TestSetupObject } from '../setupFiles/setupFile';
	import { knownOrigin } from '../setupFiles/setupOrigin.svelte';
	import { toRefusal } from '../words';
	import { setupWords, type PlanTest } from './seriesPlan.svelte';
	import type { SeriesStore } from './seriesStore.svelte';

	interface Props {
		app: AppState;
		series: SeriesStore;
	}
	let { app, series }: Props = $props();

	const plan = $derived(series.plan);
	const d = $derived(plan.draft);
	const models = $derived(series.list?.models ?? []);
	const model = $derived(models.find((m) => m.content_hash === d.model?.content_hash) ?? null);
	const other = $derived(!!model?.unit && d.unit.trim() !== model.unit);
	const hasProject = $derived(app.analysis.isOpen && !!app.project?.summary);
	const onScreen = $derived(app.mimo.wire ?? null);
	/** Building loads the series too, so both are asked. */
	const refused = $derived(series.whyNo('build') ?? series.whyNo('load'));
	/** What the service found, while it is of the plan as it stands. */
	const judged = $derived(series.judged?.of === series.asks ? series.judged : null);
	/** The first test the service would refuse, by what the person calls it. */
	const stopped = $derived.by(() => {
		const i = d.tests.findIndex((t) => judged?.tests[t.id]?.length);
		return i < 0 ? null : `${d.tests[i].name.trim() || `Test ${i + 1}`} cannot be in a series: what stands against it is said under it.`;
	});
	const whyNot = $derived(refused ?? plan.wants[0] ?? stopped ?? judged?.plan[0] ?? (judged ? null : 'Reading the setups.'));
	const when = (unix: number | null) => (unix === null ? '' : new Date(unix * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }));

	let listing = $state.raw<SetupListing | null>(null);
	let adding = $state<string | null>(null);
	let file: HTMLInputElement;
	let where: HTMLElement;

	const saved = $derived<SavedSetupEntry[]>((listing?.setups ?? []).filter((s) => s.module === 'mimo_random'));
	const runs = $derived<RunEntry[]>((listing?.runs ?? []).filter((r) => r.module === 'mimo_random' && r.has_config));
	const left = $derived((listing?.setups.length ?? 0) - saved.length);

	async function list() {
		try {
			listing = await app.analysis.request<SetupListing>('project.setups', {});
		} catch (err) {
			listing = null;
			plan.note = { tone: 'warn', text: `The project's setups could not be listed: ${toRefusal('List the Setups', err).message}` };
		}
	}
	$effect(() => {
		if (hasProject) void list();
		else listing = null;
	});
	$effect(() => plan.keep());
	/** The plan as it was when it was last looked at: a refusal is over at the next change to it. */
	let was: string | null = null;
	$effect(() => {
		const now = JSON.stringify(plan.wire());
		if (was !== null && now !== was) untrack(() => series.dismissRefusal());
		was = now;
	});
	$effect(() => {
		if (refused || series.asks === null) return;
		const later = setTimeout(() => void series.judge(), 300);
		return () => clearTimeout(later);
	});

	async function add(name: string) {
		if (adding !== null) return;
		adding = name;
		try {
			plan.addSaved(name, (await app.analysis.request<{ setup: TestSetupObject }>('project.open_setup', { name })).setup);
		} catch (err) {
			plan.note = { tone: 'warn', text: `"${name}" was not added: ${toRefusal('Open the Setup', err).message}` };
		} finally {
			adding = null;
		}
	}
	function addScreen() {
		if (onScreen) plan.add('', $state.snapshot(onScreen) as unknown as Record<string, unknown>, knownOrigin(app.mimo)?.recorded ?? { kind: 'typed' });
	}
	/** Its Setup, to fill or change one: not the page a run that ended left it on. */
	function toMimo() {
		if (!app.mimo.isLive) app.mimo.step = 'setup';
		app.tests.choose('mimo_random');
	}
	/** The row a person moved goes with the keyboard. */
	function move(t: PlanTest, i: number, by: -1 | 1) {
		plan.move(i, by);
		requestAnimationFrame(() => where.querySelector<HTMLElement>(`[data-row="${t.id}"] [data-move="${by}"]`)?.focus());
	}
	function remove(i: number) {
		plan.remove(i);
		requestAnimationFrame(() => where.focus());
	}

	async function save() {
		const name = d.name.trim().replace(/[^\w.-]+/g, '_') || 'series';
		try {
			const done = await saveFile(`${name}.series-plan.json`, JSON.stringify(plan.wire(), null, 2), { name: 'Series plan', extensions: ['json'] }, 'Save the Plan');
			if (done !== 'cancelled') plan.note = { tone: 'pass', text: 'The plan was saved, with every setup in it. It is not signed.' };
		} catch (err) {
			plan.note = { tone: 'warn', text: `The plan was not saved: ${err instanceof Error ? err.message : String(err)}` };
		}
	}
	async function take(e: Event & { currentTarget: HTMLInputElement }) {
		const input = e.currentTarget;
		const f = input.files?.[0];
		if (f) plan.read(await f.text(), f.name);
		input.value = '';
	}
</script>

<section class="aq-panel" aria-labelledby="sb-title" data-testid="series-build">
	<div class="aq-head">
		<h2 id="sb-title" tabindex="-1" bind:this={where}>Build a Series</h2>
		<span class="aq-spacer"></span>
		<div class="aq-actions">
			<button class="btn sm" data-testid="plan-load" onclick={() => file.click()}>Load a Plan</button>
			<button class="btn sm" disabled={plan.empty} data-testid="plan-save" onclick={save}>Save the Plan</button>
			<button class="btn sm ghost" disabled={plan.empty} data-testid="plan-clear" onclick={() => plan.clear()}>Clear</button>
		</div>
		<input type="file" accept=".json,application/json" class="visually-hidden" bind:this={file} onchange={take} tabindex="-1" aria-hidden="true" data-testid="plan-file" />
	</div>
	<p class="aq-small">Put tests in order, say what passes each and what the series does when something is found. Building it plays nothing: you read and sign it next.</p>
	{#if plan.note}<p class="aq-small" role="status" data-testid="plan-note"><ModelMark mark={plan.note.tone} word={plan.note.tone === 'pass' ? 'Done' : 'Not Done'} /> {plan.note.text}</p>{/if}

	<div class="fields">
		<label>Name of the series<input class="field" bind:value={d.name} maxlength="120" autocomplete="off" data-testid="plan-name" /></label>
		<label class="wide">Notes, if you want them kept<input class="field" bind:value={d.notes} autocomplete="off" data-testid="plan-notes" /></label>
	</div>

	<h3>Article</h3>
	{#if models.length}
		<div class="fields">
			<label class="wide">Article model
				<select class="field" value={d.model?.content_hash ?? ''} data-testid="plan-model" onchange={(e) => plan.choose(models.find((m) => m.content_hash === e.currentTarget.value) ?? null)}>
					<option value="">Choose one</option>
					{#if d.model && !model}<option value={d.model.content_hash}>Not in this data folder: {d.model.path}</option>{/if}
					{#each models as m (m.content_hash)}<option value={m.content_hash}>{m.design ?? 'No design'}, serial {m.unit ?? 'not known'}{m.highest_db === null ? '' : `, measured to ${formatNumber(m.highest_db, 3)} dB`}{m.source === 'SIM' ? ', simulated' : ''}. {when(m.at_unix)}. {m.path}</option>{/each}
				</select>
			</label>
			<label>Serial number on the table<input class="field" bind:value={d.unit} autocomplete="off" data-testid="plan-unit" /></label>
		</div>
		{#if d.model && !model}<p class="aq-small" data-testid="plan-model-missing"><ModelMark mark="warn" word="Missing" /> The plan's article model is not in this service's data folder. Choose another.</p>{/if}
		{#if other}<p class="aq-small" data-testid="plan-other-unit"><ModelMark mark="warn" word="Another Unit" /> The model is of serial {model?.unit}. A check then compares two units and cannot read Current or Changed: "If a check can only compare", below, says what happens.</p>{/if}
	{:else}
		<p class="aq-small" data-testid="plan-no-model"><ModelMark mark="warn" word="No Article Model" /> A series starts from a stored measurement of the article, and there is none in the service's data folder. Run a MIMO Random test on the article and choose Store as a Model while it holds a level, then come back. Give it a new folder inside <span class="path" data-testid="plan-data-folder">{series.list?.data_folder ?? "the data folder"}</span>.</p>
	{/if}

	<h3>Tests, in Order</h3>
	{#if d.tests.length}
		<ol class="tests" data-testid="plan-tests">
			{#each d.tests as t, i (t.id)}
				{@const s = setupWords(t.setup)}
				<li data-row={t.id} data-testid="plan-test-{i}">
					<div class="top">
						<span class="n">{i + 1}</span>
						<label>Name<input class="field" bind:value={t.name} maxlength="120" autocomplete="off" data-testid="plan-test-{i}-name" /></label>
						<label>Specification<input class="field" bind:value={t.specification} autocomplete="off" data-testid="plan-test-{i}-spec" /></label>
						<label class="short">Revision<input class="field" bind:value={t.revision} autocomplete="off" data-testid="plan-test-{i}-revision" /></label>
						<label class="wide">How it starts
							<select class="field" bind:value={t.start} data-testid="plan-test-{i}-start">
								<option value="step">From the model, climbing its levels</option>
								<option value="compare">By itself; the model is compared only</option>
								<option value="at_level">At full level, skipping the levels before it</option>
							</select>
						</label>
						<div class="aq-actions">
							<button class="btn sm ghost" disabled={i === 0} data-move="-1" aria-label="Move {t.name} up" onclick={() => move(t, i, -1)}>Up</button>
							<button class="btn sm ghost" disabled={i === d.tests.length - 1} data-move="1" aria-label="Move {t.name} down" onclick={() => move(t, i, 1)}>Down</button>
							<button class="btn sm ghost" aria-label="Copy {t.name}" onclick={() => plan.copy(i)}>Copy</button>
							<button class="btn sm ghost" aria-label="Take {t.name} out" data-testid="plan-test-{i}-remove" onclick={() => remove(i)}>Remove</button>
						</div>
					</div>
					<p class="aq-small">MIMO Random. {s.words}.</p>
					{#if s.problem}<p class="aq-small" data-testid="plan-test-{i}-problem"><ModelMark mark="warn" word="Cannot Be Used" /> {s.problem}</p>{/if}
					{#if !s.problem}{#each judged?.tests[t.id] ?? [] as why, k (k)}<p class="aq-small" data-testid="plan-test-{i}-stops"><ModelMark mark="warn" word="Cannot Be Used" /> {why}</p>{/each}{/if}
					<fieldset>
						<legend>Passes if</legend>
						<label class="line">At every control, at least <input class="field num" inputmode="decimal" bind:value={t.lines} data-testid="plan-test-{i}-lines" /> percent of the lines are inside the alarm lines (100 is the strictest)</label>
						<label class="line">That holds for at least <input class="field num" inputmode="decimal" bind:value={t.time} placeholder="not asked" data-testid="plan-test-{i}-time" /> percent of the time at full level</label>
						<label class="line">The time at full level is at least <input class="field num" inputmode="decimal" bind:value={t.seconds} placeholder="as set up" data-testid="plan-test-{i}-seconds" /> s</label>
						<label class="line">A limit gauge reads at most <input class="field num" inputmode="decimal" bind:value={t.over} data-testid="plan-test-{i}-over" /> dB over its limit</label>
						<label class="line">An alarm
							<select class="field" bind:value={t.alarms} data-testid="plan-test-{i}-alarms">
								<option value="none">fails the test</option>
								<option value="recorded">is recorded and does not fail the test</option>
							</select>
						</label>
					</fieldset>
					<label class="aq-small note">Note, if you want one. It is shown at the signature and is not part of what is signed.<input class="field" bind:value={t.note} autocomplete="off" /></label>
				</li>
			{/each}
		</ol>
	{:else}
		<p class="aq-muted" data-testid="plan-empty">No test yet. Add one from the setups below.</p>
	{/if}

	<h4>Add a Test</h4>
	<div class="aq-actions">
		<button class="btn sm" disabled={!onScreen} data-testid="plan-add-screen" title={onScreen ? undefined : 'The MIMO Random screen holds no complete setup.'} onclick={addScreen}>Add the MIMO Random Screen's Setup</button>
		<span class="aq-small">{onScreen ? (onScreen.title ?? 'No title') : 'That screen holds no complete setup.'}</span>
		<button class="btn sm ghost" data-testid="plan-to-mimo" onclick={toMimo}>Open MIMO Random</button>
	</div>
	<p class="aq-small">For an issued specification: open MIMO Random, choose Seed From Project there to fill the setup from it, then add that setup here. The specification's name comes with it.</p>
	{#if !hasProject}
		<p class="aq-small" data-testid="plan-no-project">Open a project to add its saved setups and the setups of its runs.</p>
	{:else if saved.length || runs.length}
		<ul class="offer" data-testid="plan-setups">
			{#each saved as s (s.name)}
				<li><div><strong>{s.name}</strong><p class="aq-small">Saved setup. {s.title}</p></div>
					<button class="btn sm" disabled={adding !== null} aria-label="Add {s.name}" data-testid="plan-add-{s.name}" onclick={() => add(s.name)}>Add</button></li>
			{/each}
			{#each runs as r (r.name)}
				<li><div><strong>{r.name}</strong><p class="aq-small">The setup of a run. {r.title}</p></div>
					<button class="btn sm" disabled={adding !== null} aria-label="Add {r.name}" data-testid="plan-add-{r.name}" onclick={() => add(r.name)}>Add</button></li>
			{/each}
		</ul>
	{:else if listing}
		<p class="aq-small" data-testid="plan-no-setups">The project holds no MIMO Random setup. Save one there with Save Setup.</p>
	{/if}
	{#if left > 0}<p class="aq-small">{left === 1 ? '1 saved setup of another test type is' : `${left} saved setups of other test types are`} not offered: a series runs MIMO Random tests.</p>{/if}

	<h3>When Something Is Found</h3>
	<p class="aq-small">Each starts at the cautious choice.</p>
	<div class="fields">
		<label>If a check reads Drifted
			<select class="field" bind:value={d.on_drifted} data-testid="plan-drifted"><option value="person">Stop for a person</option><option value="step">Go on, starting from the model</option></select></label>
		<label>If a check can only compare
			<select class="field" bind:value={d.on_compared} data-testid="plan-compared"><option value="person">Stop for a person</option><option value="step">Go on, starting from the model</option></select></label>
		<label>Who gives the second signature
			<select class="field" bind:value={d.two_people} data-testid="plan-people"><option value="required">Another person</option><option value="not_required">May be the same person</option></select></label>
	</div>
	<p class="aq-small">A check that reads Changed always stops for a person.</p>

	<h3>Limits</h3>
	<p class="aq-small">Before the tests are signed the second time, each one's response and drive are predicted from the model. One over these stops for a person. The setups are driven as they are: nothing is tailored.</p>
	<div class="fields">
		<label>Predicted response, percent of each gauge's limit<input class="field num" inputmode="decimal" bind:value={d.response} data-testid="plan-response" /></label>
		<label>Predicted drive, percent of each drive's ceiling<input class="field num" inputmode="decimal" bind:value={d.drive} data-testid="plan-drive" /></label>
		<label>Who answers for these limits<input class="field" bind:value={d.by} autocomplete="off" data-testid="plan-by" /></label>
		<label class="wide">The agreement or document they come from, if there is one<input class="field" bind:value={d.basis} autocomplete="off" data-testid="plan-basis" /></label>
	</div>

	<div class="aq-actions end">
		<button class="btn primary" class:off={!!whyNot} aria-disabled={!!whyNot} aria-describedby="plan-why" data-testid="plan-build" onclick={() => !whyNot && series.build()}>Build and Load the Series</button>
		<span id="plan-why" class="aq-small" aria-live="polite" data-testid="plan-why">{whyNot ?? (judged?.unread ? `The setups could not be read before building: ${judged.unread} Building reads them.` : 'Ready to build. Nothing is signed and nothing plays.')}</span>
	</div>
	{#if !refused && plan.wants.length > 1}
		<details><summary>{plan.wants.length} things are still wanted</summary><ul class="wants" data-testid="plan-wants">{#each plan.wants as w (w)}<li>{w}</li>{/each}</ul></details>
	{/if}
</section>

<style>
	.path {
		font-family: var(--font-mono);
		overflow-wrap: anywhere;
	}

	h2:focus {
		outline: none;
	}

	h3 {
		margin: var(--sp-4) 0 2px;
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	h4 {
		margin: var(--sp-3) 0 var(--sp-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
	}

	.fields,
	.top {
		display: flex;
		flex-wrap: wrap;
		align-items: flex-end;
		gap: var(--sp-3);
		margin-top: var(--sp-2);
	}

	label {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.fields label,
	.top label {
		display: flex;
		flex-direction: column;
		gap: 4px;
		flex: 1 1 180px;
		min-width: 0;
	}

	.fields .wide,
	.top .wide {
		flex-basis: 340px;
	}

	.top .short {
		flex: 0 1 90px;
	}

	select,
	input {
		min-width: 0;
		max-width: 100%;
	}

	.num {
		width: 12ch;
	}

	.fields .num {
		width: 100%;
	}

	.tests,
	.offer {
		margin: var(--sp-2) 0 0;
		padding: 0;
		list-style: none;
	}

	.tests > li {
		padding: var(--sp-3) 0;
		border-top: 1px solid var(--line-1);
	}

	.n {
		align-self: center;
		font-weight: var(--weight-strong);
	}

	fieldset {
		margin: var(--sp-2) 0 0;
		padding: 0;
		border: 0;
	}

	legend {
		padding: 0;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
	}

	.line {
		display: block;
		margin-top: 4px;
	}

	.note {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin-top: var(--sp-2);
	}

	.offer li {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--sp-3);
		padding: 7px 0;
		border-top: 1px solid var(--line-1);
	}

	.offer div {
		min-width: 0;
		overflow-wrap: anywhere;
	}

	.offer strong {
		font-size: var(--text-sm);
	}

	.end {
		margin-top: var(--sp-4);
	}

	summary {
		cursor: pointer;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.wants {
		margin: 4px 0 0;
		padding-left: 18px;
		font-size: var(--text-xs);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}
</style>
