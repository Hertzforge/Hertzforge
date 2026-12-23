<script lang="ts">
	/**
	 * The Specify workspace, in Analysis's three columns: the service life with its events and their
	 * sources, the seven stages of the event's derivation with the form of the operation chosen at
	 * the current one, and the reading: what is selected or was just run, the record so far, and what
	 * the life will issue. The service says where the derivation stands and what each stage offers
	 * (`project.derivation_stages`). Every state and tag is a word, never a color alone.
	 */
	import { onDestroy, untrack } from 'svelte';
	import { isMac } from '$lib/platform';
	import type { AppState } from '$lib/app/state.svelte';
	import type { Chosen, Step } from '$lib/app/specifyStages';
	import ParamForm from '$lib/forms/ParamForm.svelte';
	import type { LifeEvent } from '$lib/protocol/types';
	import Icon from '$lib/shell/Icon.svelte';
	import ViewRenderer from '$lib/viz/ViewRenderer.svelte';
	import { shownForms } from './readingLayout';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const s = $derived(app.specify);
	const a = $derived(app.analyze);

	const KINDS: Record<LifeEvent['kind'], string> = { random: 'random', random_and_tones: 'random + tones', shock: 'shock', replication: 'replication' };
	const count = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

	// where the derivation stands is asked again when the project changes or another event is picked
	$effect(() => {
		void app.project.summary;
		void app.catalog;
		void s.environment?.name;
		void s.event?.name;
		void s.record?.name;
		untrack(() => void s.refresh());
	});
	onDestroy(() => app.specify.leave());

	const sources = $derived(s.events.reduce((n, e) => n + e.sources.length, 0));
	const stage = $derived(s.stages[s.stage] ?? null);
	const shownViews = $derived(s.result?.views ?? (a.shown ? shownForms(a.shown.views, a.prefs.flat) : []));
	const shownTitle = $derived(s.result?.title ?? a.shown?.title ?? '');

	/** The words of who chose a step's values, each once, people first. */
	function choosers(step: Step): Chosen['by'][] {
		return (['PERSON', 'APPROVED', 'AGENT', 'DEFAULT'] as const).filter((by) => step.chosen.some((c) => c.by === by));
	}

	function onKey(e: KeyboardEvent) {
		if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
			e.preventDefault();
			void s.run();
		}
	}
</script>

<svelte:window onkeydown={onKey} />

{#snippet tag(source: LifeEvent['sources'][number])}
	<span class="tag of-{source.class}" data-testid="source-class">{source.class.toUpperCase()}</span>
	{#if source.label === 'SIM'}<span class="tag sim" data-testid="source-sim" title="Simulated data, not hardware">SIM</span>{/if}
{/snippet}

<div class="specify" data-testid="specify">
	<aside class="col" aria-label="The environment">
		<header class="colhead">
			<h2 class="eyebrow">Environment</h2>
			{#if s.environment}<span class="meta" data-testid="environment-count">{count(s.events.length, 'event')} · {count(sources, 'source')}</span>{/if}
		</header>
		{#if s.environment}
			<div class="lifename">
				{#if s.environments.length > 1}
					<select class="field" aria-label="Environment" data-testid="environment-picker" value={s.environment.name} onchange={(e) => s.pickEnvironment(e.currentTarget.value)}>
						{#each s.environments as life (life.name)}<option value={life.name}>{life.name}</option>{/each}
					</select>
					<span class="meta">{s.environments.findIndex((o) => o.name === s.environment?.name) + 1} of {s.environments.length}</span>
				{:else}
					<h3 data-testid="environment-name">{s.environment.name}</h3>
				{/if}
			</div>
		{/if}
		<div class="scroll events">
			{#if !app.project.summary}
				<p class="muted">Waiting for the analysis service.</p>
			{:else if !s.environment}
				<p class="muted" data-testid="environment-none">The project has no environment. Create one to hold the events the article sees and where each was measured.</p>
			{:else if !s.events.length}
				<p class="muted">No events yet. Add the first one.</p>
			{/if}
			{#each s.events as event (event.name)}
				{@const on = event.name === s.event?.name}
				<section class="event" class:on data-testid="event">
					<button class="eventhead" aria-pressed={on} data-testid="event-{event.name}" onclick={() => s.pickEvent(event.name)}>
						<span class="name">{event.name}</span>
						<span class="meta">{KINDS[event.kind]} · {event.occurrences > 1 ? `${event.occurrences} × ` : ''}{event.duration_s} s</span>
					</button>
					{#each event.sources as source (source.object)}
						<button class="source" class:picked={app.project.selection.objects.includes(source.object)} data-testid="source-{source.object}" title="Show {source.object}" onclick={() => { if (!on) s.pickEvent(event.name); s.showObject(source.object); }}>
							{@render tag(source)}
							<span class="name">{source.object}</span>
						</button>
					{/each}
				</section>
			{/each}
		</div>
		<footer class="colfoot">
			{#if s.environment}
				<button class="btn sm" data-testid="add-event" onclick={() => s.openAtSources('project.add_environment_event')}>Add event</button>
				<button class="btn sm" data-testid="add-source" disabled={!s.event} title={s.event ? undefined : 'Add an event first'} onclick={() => s.openAtSources('project.add_environment_source')}>Add source</button>
				<button class="btn ghost sm" data-testid="from-run" disabled={!s.event} title={s.event ? 'Import a run, or any file, and name what it holds as a source of the event' : 'Add an event first'} onclick={() => void s.fromRun()}>From a run</button>
			{:else}
				<button class="btn sm" data-testid="new-environment" disabled={!app.project.summary} onclick={() => s.openAtSources('project.new_environment')}>Create environment</button>
			{/if}
		</footer>
	</aside>

	<aside class="col" aria-label="The derivation">
		<header class="colhead">
			<h2 class="eyebrow">Derivation</h2>
			{#if s.records.length > 1}
				<select class="field sm records" aria-label="Derivation" data-testid="record-picker" value={s.record?.name} onchange={(e) => s.pickRecord(e.currentTarget.value)}>
					{#each s.records as record (record.name)}<option value={record.name}>{record.name}{record.derives?.revision ? `, revision ${record.derives.revision}` : ', open'}</option>{/each}
				</select>
			{:else if s.event}
				<span class="meta">{s.record ? `${s.record.name}${s.record.derives?.revision ? `, revision ${s.record.derives.revision}` : ', open'}` : `${s.event.name}, not started`}</span>
			{/if}
		</header>
		{#if s.stages.length}
			<ol class="stages" data-testid="stages">
				{#each s.stages as each, i (each.name)}
					<li>
						<button class="stage" class:on={i === s.stage} class:done={each.state === 'Done'} class:attention={each.waiting > 0} aria-current={i === s.stage ? 'step' : undefined} data-testid="stage-{i + 1}" title={each.summary || undefined} onclick={() => s.pickStage(i)}>
							<span class="number" aria-hidden="true">{each.state === 'Done' ? '✓' : each.waiting ? '!' : i + 1}</span>
							<span class="name">{each.name}</span>
							<span class="state">{each.state}{each.waiting ? ` (${each.waiting})` : ''}</span>
						</button>
					</li>
				{/each}
			</ol>
		{/if}
		<div class="scroll">
			{#if s.stagesError}<p class="error" role="alert">{s.stagesError}</p>{/if}
			<section class="form" aria-label="The operation at this stage">
				{#if stage?.summary}<p class="muted" data-testid="stage-summary">{stage.summary}</p>{/if}
				{#if s.findings.length}
					<div class="suggested" data-testid="suggested">
						<strong>Suggested</strong>
						<ul>
							{#each s.findings as each (each.finding)}
								<li>
									{each.finding}. <span class="does">{each.action}.</span>
									{#if s.openRecord && each.accepts}<button class="link" onclick={() => s.acceptFinding(each.finding)}>Accept it as it is</button>{/if}
								</li>
							{/each}
						</ul>
					</div>
				{/if}
				{#if s.operations.length > 1}
					<label class="choose">
						<span>Operation</span>
						<select class="field" data-testid="operation-picker" value={s.opId} onchange={(e) => s.openOp(e.currentTarget.value)}>
							{#each s.operations as op (op.id)}<option value={op.id}>{op.title}</option>{/each}
						</select>
					</label>
				{/if}
				{#if s.op}
					{#key s.op.id}
						<h3 data-testid="form-title">{s.op.title}</h3>
						<p class="muted">{s.op.summary}</p>
						{#if s.unrecorded}<p class="note" data-testid="unrecorded">{s.unrecorded}</p>{/if}
						{#if s.readsSeveral}
							<fieldset class="reads" data-testid="reads">
								<legend>Sources read</legend>
								{#each s.readable as source (source.object)}
									<label><input type="checkbox" checked={s.picked.includes(source.object)} onchange={() => s.togglePicked(source.object)} /> {@render tag(source)} <span class="name">{source.object}</span></label>
								{:else}
									<p class="muted">The event has no source this reads.</p>
								{/each}
							</fieldset>
						{/if}
						<ParamForm params={s.formParams} bind:values={s.values} showAllErrors={s.tried} idPrefix="specify-{s.op.id.replace('.', '-')}" />
					{/key}
				{/if}
			</section>
		</div>
		{#if s.op}
			{#if s.runError}<p class="error" role="alert" data-testid="specify-error">{s.runError}</p>{/if}
			<footer class="colfoot">
				<button class="btn primary" data-testid="specify-apply" disabled={s.running || !app.analysis.isOpen} onclick={() => void s.run()}>{s.running ? 'Applying' : 'Apply'}</button>
				<button class="btn" data-testid="specify-preview" disabled={!s.canPreview || s.running} title={s.canPreview ? 'Show what Apply would do, without changing the project' : 'This operation has no preview'} onclick={() => void s.run(true)}>Preview</button>
				<button class="btn ghost" data-testid="specify-suggest" disabled={!s.canSuggest || s.running} title={s.canSuggest ? 'Fill in the values the data suggests' : 'This operation suggests no values yet'} onclick={() => void s.suggest()}>Suggest</button>
				<span class="keys"><kbd>{isMac ? 'Cmd' : 'Ctrl'}</kbd><kbd>Enter</kbd></span>
			</footer>
		{/if}
	</aside>

	<main class="reading" aria-label="The reading">
		{#if shownViews.length || a.showError}
			<section class="panel views" data-testid="specify-views">
				<header>
					<h3>{shownTitle}</h3>
					{#if a.showError && !s.result}<p class="error" role="alert">{a.showError}</p>{/if}
					<button class="btn ghost icon sm" aria-label="Close" title="Close" data-testid="specify-views-close" onclick={() => (s.result ? (s.result = null) : app.project.clearSelection())}><Icon name="close" size={13} /></button>
				</header>
				{#each shownViews as view, i (i)}
					<div class="view" class:drawn={view.view !== 'table' && view.view !== 'reading'}>
						<ViewRenderer {view} layout="strip" showTitle={view.view === 'spectrum' || view.view === 'table'} minHeight={240} scope="specify" onrows={view.view === 'table' && view.more ? (start, n) => a.moreRows(view.more!, start, n) : undefined} />
					</div>
				{/each}
			</section>
		{/if}

		{#if s.event}
			<section class="panel" data-testid="record">
				<header>
					<h3>The record</h3>
					<span class="meta">every step, what it made, and who chose it</span>
				</header>
				{#if s.steps.length}
					<table>
						<thead><tr><th>Stage</th><th>What was done</th><th>Chosen by</th></tr></thead>
						<tbody>
							{#each s.steps as step (step.number)}
								<tr data-testid="record-step">
									<td class="nowrap">{step.stage}</td>
									<td>
										{step.done}{#if step.made}{' made '}<button class="link" onclick={() => s.showObject(step.made.split(', ')[0])}>{step.made}</button>{/if}{#if step.read}, from {step.read}{/if}
										{#if step.note}<p class="muted">{step.note}</p>{/if}
										{#if step.chosen.length}
											<details>
												<summary>{count(step.chosen.length, 'value')}</summary>
												<ul class="values">
													{#each step.chosen as each (each.param)}
														<li><span class="chip {each.by.toLowerCase()}">{each.by}</span> {each.param}: <span class="mono">{each.value || 'blank'}</span>{#if each.name}<span class="meta">, {each.name}</span>{/if}</li>
													{/each}
												</ul>
											</details>
										{/if}
									</td>
									<td class="nowrap">{#each choosers(step) as by (by)}<span class="chip {by.toLowerCase()}" data-testid="chosen-{by.toLowerCase()}">{by}</span>{' '}{/each}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				{:else}
					<p class="muted">{s.record ? 'No step yet. Each operation applied at a stage is written here with what it read, what it made and who chose each value.' : 'No derivation is started for this event.'}</p>
				{/if}
			</section>

			<section class="panel" data-testid="will-issue">
				<header><h3>What this environment will issue</h3></header>
				<table>
					<thead><tr><th>Event</th><th>Specified as</th><th>In the life</th><th>Issued</th><th>Needs</th></tr></thead>
					<tbody>
						{#each s.events as event (event.name)}
							<tr class:on={event.name === s.event.name} aria-current={event.name === s.event.name ? 'true' : undefined}>
								<td class="nowrap">{event.name}</td>
								<td>{event.form}</td>
								<td class="mono nowrap">{event.total_s} s</td>
								<td>{event.issued.map((each) => `${each.specification}, revision ${each.revision}`).join('; ') || 'nothing yet'}</td>
								<td>{event.needs || 'nothing'}</td>
							</tr>
						{/each}
					</tbody>
				</table>
				<p class="muted">A source that is a table or a model's prediction keeps its tag here and in the record, so the reader can see what was measured.</p>
			</section>
		{:else if !shownViews.length}
			<p class="muted">What the environment will issue, and the record of how, are shown here once it has an event.</p>
		{/if}
	</main>
</div>

<style>
	.specify {
		display: grid;
		grid-template-columns: 316px 320px minmax(0, 1fr);
		height: 100%;
		min-height: 0;
	}
	.col {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
		background: var(--bg-1);
		border-right: 1px solid var(--line-1);
		font-size: var(--text-sm);
	}
	.colhead {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--sp-2);
		padding: var(--sp-3) var(--sp-4) var(--sp-2);
	}
	.meta {
		color: var(--text-3);
		font-size: var(--text-xs);
		font-weight: 400;
	}
	.records {
		width: auto;
		min-width: 0;
	}
	.lifename {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		padding: 0 var(--sp-4) var(--sp-2);
		white-space: nowrap;
	}
	h3 {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}
	.scroll {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 0 var(--sp-3) var(--sp-3);
	}
	.colfoot {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
		padding: var(--sp-3);
		border-top: 1px solid var(--line-1);
	}
	.keys {
		margin-left: auto;
		white-space: nowrap;
	}
	.muted {
		color: var(--text-3);
		font-size: var(--text-xs);
	}
	.name {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.event {
		margin-bottom: 6px;
		overflow: hidden;
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}
	.event.on {
		border-color: var(--blue-line);
		box-shadow: 0 0 0 2px var(--blue-weak);
	}
	.eventhead,
	.source {
		display: flex;
		align-items: center;
		gap: 7px;
		width: 100%;
		padding: 6px 8px;
		color: var(--text-1);
		background: none;
		border: 0;
		text-align: left;
	}
	.eventhead {
		font-weight: var(--weight-strong);
	}
	.eventhead .meta {
		margin-left: auto;
		white-space: nowrap;
	}
	.event.on .eventhead {
		background: var(--blue-weak);
	}
	.source {
		padding: 4px 8px 4px 24px;
		color: var(--text-2);
		border-top: 1px solid var(--line-1);
	}
	.eventhead:hover,
	.source:hover,
	.stage:hover {
		background: var(--bg-3);
	}
	.source.picked {
		color: var(--text-1);
		background: var(--bg-4);
		font-weight: var(--weight-medium);
	}

	.tag,
	.chip {
		flex: none;
		display: inline-block;
		padding: 3px 5px;
		color: var(--text-2);
		background: var(--bg-3);
		border: 1px solid var(--line-3);
		border-radius: 3px;
		font-size: 9.5px;
		font-weight: var(--weight-strong);
		letter-spacing: 0.05em;
		line-height: 1;
		white-space: nowrap;
	}
	.tag.of-model,
	.chip.person,
	.chip.approved {
		color: var(--blue-1);
		background: var(--blue-weak);
		border-color: var(--blue-line);
	}
	.tag.of-table {
		border-style: dashed;
	}
	.tag.sim,
	.chip.agent {
		color: var(--amber-1);
		border-color: var(--amber-line);
	}
	.tag.sim {
		background: repeating-linear-gradient(135deg, var(--amber-weak) 0 4px, transparent 4px 8px);
	}

	.stages {
		flex: none;
		margin: 0;
		padding: 0 var(--sp-3) var(--sp-3);
		border-bottom: 1px solid var(--line-1);
		list-style: none;
	}
	.stage {
		display: flex;
		align-items: center;
		gap: 9px;
		width: 100%;
		padding: 5px 7px;
		color: var(--text-2);
		background: none;
		border: 1px solid transparent;
		border-radius: var(--radius-md);
		text-align: left;
	}
	.stage.on {
		color: var(--text-1);
		background: var(--bg-2);
		border-color: var(--blue-line);
		font-weight: var(--weight-strong);
	}
	.number {
		flex: none;
		display: grid;
		place-items: center;
		width: 20px;
		height: 20px;
		color: var(--text-3);
		border: 1.4px solid var(--line-3);
		border-radius: 50%;
		font-family: var(--font-mono);
		font-size: 10.5px;
	}
	.stage.on .number {
		color: var(--blue-2);
		border-color: var(--blue-2);
	}
	.stage.done .number {
		color: var(--bg-1);
		background: var(--text-2);
		border-color: var(--text-2);
	}
	.state {
		margin-left: auto;
		color: var(--text-3);
		font-size: 10.5px;
		font-weight: 400;
		white-space: nowrap;
	}
	.stage.attention .state {
		color: var(--amber-1);
		font-weight: var(--weight-strong);
	}

	.form {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-3) 4px 0;
	}
	.choose {
		display: flex;
		flex-direction: column;
		gap: 4px;
		color: var(--text-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
	}
	.note {
		padding: 6px 8px;
		color: var(--text-2);
		border-left: 2px solid var(--line-3);
		font-size: var(--text-xs);
	}
	.suggested {
		padding: 7px 9px;
		color: var(--text-2);
		background: var(--amber-weak);
		border: 1px dashed var(--amber-line);
		border-radius: var(--radius-md);
		font-size: var(--text-xs);
	}
	.suggested strong {
		color: var(--amber-1);
	}
	.suggested ul,
	.values {
		margin: 4px 0 0;
		padding: 0;
		list-style: none;
	}
	.suggested li + li {
		margin-top: 6px;
	}
	.does {
		color: var(--text-1);
		font-weight: var(--weight-medium);
	}
	.reads {
		display: flex;
		flex-direction: column;
		gap: 5px;
		min-width: 0;
		margin: 0;
		padding: 0;
		border: 0;
	}
	.reads legend {
		padding: 0 0 4px;
		color: var(--text-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
	}
	.reads label {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.error {
		padding: 6px 8px;
		color: var(--amber-2);
		background: var(--amber-weak);
		border-left: 2px solid var(--amber-2);
		border-radius: var(--radius-sm);
		font-size: var(--text-xs);
	}
	.link {
		padding: 0;
		color: var(--blue-1);
		background: none;
		border: 0;
		font: inherit;
		text-decoration: underline;
	}

	.reading {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
		min-height: 0;
		overflow-y: auto;
		padding: var(--sp-4) var(--sp-5) var(--sp-6);
	}
	.panel {
		flex: none;
		min-width: 0;
		padding: var(--sp-3) var(--sp-4);
		overflow-x: auto;
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
	}
	.panel > header {
		display: flex;
		align-items: center;
		gap: var(--sp-3);
		margin-bottom: var(--sp-2);
	}
	.views > header .btn {
		margin-left: auto;
	}
	.view + .view {
		margin-top: var(--sp-3);
	}
	.view.drawn {
		display: flex;
		flex-direction: column;
		height: 380px;
	}
	.view.drawn > :global(*) {
		flex: 1;
		min-height: 0;
	}
	table {
		width: 100%;
		border-collapse: collapse;
		font-size: var(--text-xs);
	}
	th {
		padding: 5px 6px;
		color: var(--text-3);
		border-bottom: 1px solid var(--line-2);
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.04em;
		text-align: left;
		text-transform: uppercase;
	}
	td {
		padding: 5px 6px;
		border-bottom: 1px solid var(--line-1);
		vertical-align: top;
	}
	tr.on td {
		background: var(--blue-weak);
		font-weight: var(--weight-medium);
	}
	.nowrap {
		white-space: nowrap;
	}
	details summary {
		color: var(--text-3);
		cursor: pointer;
	}
	.values li {
		padding: 2px 0;
	}
</style>
