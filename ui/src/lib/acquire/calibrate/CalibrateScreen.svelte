<script lang="ts">
	/**
	 * Calibrate: the station's drive outputs calibrated against a reference meter, then its inputs
	 * against a calibrated output (docs/calibration-record.md). Opened from Configure, and back to it.
	 *
	 * The service runs the procedure and holds every protection: it drives nothing before a person's
	 * acknowledgment, keeps the drive at zero while a person acts, and refuses the acknowledgment and
	 * the review to an agent. This screen sets the run up, shows the step the run waits on, and shows
	 * each point's result in words and a shape (never by colour alone).
	 */
	import UseStationName from '$lib/shell/UseStationName.svelte';
	import { counted } from '$lib/viz/format';
	import type { AppState } from '$lib/app/state.svelte';
	import { onMount, untrack } from 'svelte';
	import {
		MODE_WORDS,
		POINTS_WORDS,
		STATE_WORDS,
		VERDICT_WORDS,
		acknowledged,
		channelName,
		endWords,
		meterLabel,
		meterNote,
		pointRows,
		progressWords,
		proposalWords,
		reviewWords,
		tally,
		tallyWords,
		waitingTitle
	} from './calibrateWords';
	import { draftProblem } from './calibrateStore.svelte';
	import type { CalibrateMode } from '$lib/protocol/calibrate';
	import SensorCalibrate from './SensorCalibrate.svelte';
	import CalibrationGraphs from './CalibrationGraphs.svelte';
	import { recordCsv, recordPage, type CalibrationRecordAnswer } from './calibrateResults';
	import { printPage, saveFile } from '$lib/viz/saveFile';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const cal = $derived(app.calibrate);
	const sensor = $derived(app.calibrateSensor);
	const TABS = [
		{ id: 'station', label: 'Station' },
		{ id: 'accelerometer', label: 'Accelerometer' }
	] as const;
	let tablist = $state<HTMLElement | null>(null);
	function onTabKey(e: KeyboardEvent) {
		const i = TABS.findIndex((t) => t.id === sensor.tab);
		const n = TABS.length;
		const next = e.key === 'ArrowRight' ? TABS[(i + 1) % n].id : e.key === 'ArrowLeft' ? TABS[(i - 1 + n) % n].id : e.key === 'Home' ? TABS[0].id : e.key === 'End' ? TABS[n - 1].id : null;
		if (!next) return;
		e.preventDefault();
		sensor.tab = next;
		tablist?.querySelector<HTMLButtonElement>(`[data-tab="${next}"]`)?.focus();
	}
	const tests = $derived(app.tests);
	const acq = $derived(app.acquire);
	const run = $derived(cal.run);
	const waiting = $derived(run?.waiting ?? null);
	const ended = $derived(run !== null && ['finished', 'stopped', 'aborted', 'failed'].includes(run.state));
	const rows = $derived(pointRows(run?.points, run?.mode));
	const count = $derived(tally(rows));
	const problem = $derived(draftProblem(cal.draft));
	const whyNot = $derived(!acq.connected ? 'The control service is not connected.' : !acq.isController ? 'Take control to calibrate the station.' : acq.locked ? 'A test run is live.' : null);
	const seat = $derived(acq.session?.controller ?? null);
	/** Control can be taken here: connected, not held, and nobody present holds it. */
	const canClaim = $derived(acq.connected && !acq.isController && (!seat || !seat.present));
	/** The meter as its identity names it: maker and model. */
	const meterName = (identity: string) => identity.split(',').map((x) => x.trim()).filter(Boolean).slice(0, 2).join(' ') || identity;
	const MODES: CalibrateMode[] = ['calibrate', 'verify', 'quick_check'];

	const shown = $derived(cal.shown);
	const shownRows = $derived(pointRows(shown?.record.points, shown?.record.kind === 'calibration' ? 'calibrate' : 'verify'));
	/** What became of the last print or save, where it needs saying. */
	let said = $state('');
	async function deliver(what: 'print' | 'page' | 'csv', a: CalibrationRecordAnswer) {
		said = '';
		const name = a.record.record_id;
		try {
			if (what === 'print') await printPage(name, recordPage(a, true));
			else if (what === 'page') await saveFile(`${name}.html`, recordPage(a), { name: 'Web page', extensions: ['html'] }, 'Save the Record');
			else await saveFile(`${name}.csv`, recordCsv(a), { name: 'Comma-separated values', extensions: ['csv'] }, 'Save the Values');
		} catch (e) {
			said = `The record was not ${what === 'print' ? 'printed' : 'saved'}: ${e instanceof Error ? e.message : String(e)}`;
		}
	}
	/** The newest run's record opens by itself once it is written. */
	const written = $derived(ended ? (run?.record?.record_id ?? null) : null);
	$effect(() => {
		const id = written;
		if (id) untrack(() => void cal.show(id));
	});

	let heading = $state<HTMLElement | null>(null);
	let ticked = $state<boolean[]>([]);
	let reading = $state('');
	let pctReading = $state('');
	let pctRange = $state('');

	onMount(() => {
		if (tests.takeFocus()) heading?.focus();
	});

	/** The meters and outputs are looked for when the setup is shown. */
	$effect(() => {
		if (acq.connected && run === null) untrack(() => void cal.scan());
	});

	/** A new acknowledgment starts unticked. */
	$effect(() => {
		if (waiting?.kind === 'acknowledgment') ticked = waiting.statements.map(() => false);
	});

	async function enter() {
		const v = Number(reading);
		if (reading.trim() === '' || !Number.isFinite(v)) return;
		if (await cal.enterReading(v)) reading = '';
	}

	async function limits(product: string) {
		const r = Number(pctReading);
		const g = pctRange.trim() === '' ? 0 : Number(pctRange);
		if (!(r > 0) || !Number.isFinite(g) || g < 0) return;
		if (await cal.limits(product, r, g)) {
			pctReading = '';
			pctRange = '';
		}
	}
</script>

<div class="calibrate" data-testid="calibrate-screen">
	<header class="head">
		<button class="btn ghost sm back" data-testid="calibrate-back" disabled={cal.isLive || sensor.isLive} onclick={() => tests.fromCalibrate()}>
			<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M7.5 2.5L4 6l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
			Configure
		</button>
		<span class="sep" aria-hidden="true">/</span>
		<h1 class="here" tabindex="-1" bind:this={heading}>Calibrate</h1>
		<span class="aq-sub">{sensor.tab === 'accelerometer' ? 'An accelerometer against a reference gauge on the station’s shaker.' : "The station's drive outputs against a reference meter, then its inputs against a calibrated output."}</span>
	</header>

	<div class="tabs" role="tablist" aria-label="What is calibrated" bind:this={tablist} tabindex="-1" onkeydown={onTabKey}>
		{#each TABS as t (t.id)}
			<button role="tab" id="cal-tab-{t.id}" data-tab={t.id} data-testid="calibrate-tab-{t.id}" aria-selected={sensor.tab === t.id} tabindex={sensor.tab === t.id ? 0 : -1} class:on={sensor.tab === t.id} onclick={() => (sensor.tab = t.id)}>{t.label}</button>
		{/each}
	</div>

	{#if sensor.tab === 'accelerometer'}
	<SensorCalibrate {app} />
	{:else}

	<div class="body">
		{#if cal.syncError}<p class="aq-small" role="alert" data-testid="calibrate-sync-error">{cal.syncError}</p>{/if}
		{#if cal.refusal}<p class="refusal" role="alert" data-testid="calibrate-refusal"><span aria-hidden="true">✗</span> {cal.refusal.message}</p>{/if}

		{#if run === null}
			<section class="aq-panel" aria-labelledby="cal-setup-title" data-testid="calibrate-setup">
				<div class="aq-head"><h2 id="cal-setup-title">Set Up</h2></div>
				<div class="aq-seg" role="radiogroup" aria-label="Mode">
					{#each MODES as m (m)}
						<button role="radio" aria-checked={cal.draft.mode === m} data-testid="calibrate-mode-{m}" onclick={() => (cal.draft.mode = m)}>{MODE_WORDS[m].title}</button>
					{/each}
				</div>
				<p class="aq-small aq-muted" data-testid="calibrate-mode-summary">{MODE_WORDS[cal.draft.mode].summary}</p>
				<div class="fields">
					<label class="fld"><span class="lbl">Reference Meter</span><select class="field" data-testid="calibrate-meter" bind:value={cal.draft.meter}>
							<option value="">{cal.choices?.bench_meter ? "The simulator's own meter" : 'Choose a meter'}</option>
							{#each cal.choices?.meters ?? [] as m (m.name)}<option value={m.name}>{meterLabel(m)}</option>{/each}
						</select></label>
					<label class="fld"><span class="lbl">Operator</span><input class="field" data-testid="calibrate-operator" bind:value={cal.draft.operator} /><UseStationName value={cal.draft.operator} onuse={(name) => (cal.draft.operator = name)} /></label>
					<label class="fld"><span class="lbl">Source Output</span><select class="field" data-testid="calibrate-source" bind:value={cal.draft.source}>
							<option value="">{cal.choices?.outputs.length ? `First output (${cal.choices.outputs[0]})` : 'First output'}</option>
							{#each cal.choices?.outputs.slice(1) ?? [] as o (o)}<option value={o}>{o}</option>{/each}
						</select></label>
					<label class="fld"><span class="lbl">Ambient, °C</span><input class="field" inputmode="decimal" data-testid="calibrate-ambient" bind:value={cal.draft.ambient_c} /></label>
					<label class="fld"><span class="lbl">Warm-Up, min</span><input class="field" inputmode="decimal" data-testid="calibrate-warmup" bind:value={cal.draft.warm_up_min} /></label>
				</div>
				{#if meterNote(cal.choices)}<p class="aq-small" data-testid="calibrate-meter-note">{meterNote(cal.choices)}</p>{/if}
				<div class="aq-actions">
					{#if problem}<span class="aq-small aq-muted" data-testid="calibrate-problem">{problem}</span>{:else if whyNot}<span class="aq-small aq-muted">{whyNot}</span>{/if}
					{#if canClaim && !acq.locked}<button class="btn sm" data-testid="calibrate-claim" disabled={acq.busy === 'Take Control'} onclick={() => acq.claim()}>Take Control</button>{/if}
					<button class="btn ghost sm" data-testid="calibrate-scan" disabled={!acq.connected || cal.busy !== null} onclick={() => cal.scan()}>Scan Again</button>
					<button class="btn ghost sm" data-testid="calibrate-plan" disabled={!!problem || !acq.connected || cal.busy !== null} onclick={() => cal.showPlan()}>Show the Plan</button>
					<button class="btn primary sm" data-testid="calibrate-begin" disabled={!!problem || !!whyNot || cal.busy !== null} onclick={() => cal.begin()}>Begin</button>
				</div>
			</section>

			{#if cal.plan}
				<section class="aq-panel" aria-labelledby="cal-plan-title" data-testid="calibrate-plan-view">
					<div class="aq-head"><h2 id="cal-plan-title">The Plan</h2><span class="aq-sub">{counted(cal.plan.plan.steps.length, 'step')} on {counted(cal.plan.station.outputs.length, 'output')} and {counted(cal.plan.station.inputs.length, 'input')}; meter {meterName(cal.plan.meter.identity)}.</span></div>
					{#if cal.plan.plan.missing_specs.length}<p class="aq-small">No specification file for {cal.plan.plan.missing_specs.join(', ')}: you will enter its limits.</p>{/if}
					<ul class="notes">{#each [...cal.plan.notes] as n, i (i)}<li>{n}</li>{/each}</ul>
				</section>
			{/if}
		{:else}
			<section class="aq-panel" aria-labelledby="cal-run-title" data-testid="calibrate-run">
				<div class="aq-head">
					<h2 id="cal-run-title">{MODE_WORDS[run.mode].title}: {STATE_WORDS[run.state]}</h2>
					<span class="aq-sub" data-testid="calibrate-progress">{progressWords(run)}</span>
					<span class="aq-spacer"></span>
					{#if !ended}
						<button class="btn sm" data-testid="calibrate-stop" disabled={cal.busy !== null} onclick={() => cal.stop()}>Stop</button>
						<button class="btn sm abort" data-testid="calibrate-abort" onclick={() => cal.abort()}>Abort</button>
					{:else}
						<button class="btn sm" data-testid="calibrate-clear" disabled={cal.busy !== null} onclick={() => cal.clear()}>New Calibration</button>
					{/if}
				</div>
				{#if run.message}<p class="aq-small" data-testid="calibrate-message">{ended ? endWords(run) : run.message}</p>{/if}
			</section>

			{#if !ended && (waiting || run.meter_waiting)}
				<section class="aq-panel step" aria-labelledby="cal-step-title" data-testid="calibrate-step">
					<div class="aq-head"><h2 id="cal-step-title">{waitingTitle(waiting, run.meter_waiting)}</h2></div>
					{#if run.meter_waiting}
						<p class="aq-small">Read the meter and enter its value in volts.</p>
						<div class="aq-actions">
							<input class="field" inputmode="decimal" aria-label="Meter reading, volts" data-testid="calibrate-reading" bind:value={reading} />
							<button class="btn primary sm" data-testid="calibrate-enter" disabled={cal.busy !== null} onclick={enter}>Enter</button>
						</div>
					{:else if waiting?.kind === 'acknowledgment'}
						<p class="aq-small">Nothing is driven until each statement is ticked. A person gives this, not an agent.</p>
						<ul class="ack">
							{#each waiting.statements as s, i (i)}
								<li><label><input type="checkbox" data-testid="calibrate-ack-{i}" bind:checked={ticked[i]} /> {s}</label></li>
							{/each}
						</ul>
						<div class="aq-actions"><button class="btn primary sm" data-testid="calibrate-acknowledge" disabled={!acknowledged(waiting.statements, ticked) || cal.busy !== null} onclick={() => cal.acknowledge(waiting.statements)}>Acknowledge</button></div>
					{:else if waiting?.kind === 'connection'}
						<p data-testid="calibrate-connection">{waiting.text}</p>
						<div class="aq-actions"><button class="btn primary sm" data-testid="calibrate-confirm" disabled={cal.busy !== null} onclick={() => cal.confirm()}>Connected</button></div>
					{:else if waiting?.kind === 'limits'}
						<p class="aq-small">{waiting.product} has no specification file. Enter its accuracy from its data sheet: percent of reading, and percent of range.</p>
						<div class="aq-actions">
							<label class="fld"><span class="lbl">% of Reading</span><input class="field" inputmode="decimal" data-testid="calibrate-pct-reading" bind:value={pctReading} /></label>
							<label class="fld"><span class="lbl">% of Range</span><input class="field" inputmode="decimal" data-testid="calibrate-pct-range" bind:value={pctRange} /></label>
							<button class="btn primary sm" data-testid="calibrate-limits" disabled={cal.busy !== null} onclick={() => limits(waiting.product)}>Enter the Limits</button>
						</div>
					{:else if waiting?.kind === 'review'}
						{@const review = reviewWords(waiting.proposals, run.points)}
						<p data-testid="calibrate-review">{review.text}</p>
						<ul class="proposals" data-testid="calibrate-proposals">
							{#each waiting.proposals as p, i (i)}<li><strong>{channelName(p.channel)}</strong>: {proposalWords(p)}</li>{/each}
						</ul>
						{#if review.choice}<p class="aq-small aq-muted">A person accepts or declines. Declined corrections leave the as-found results standing.</p>{/if}
						<div class="aq-actions">
							{#if review.choice}<button class="btn sm" data-testid="calibrate-decline" disabled={cal.busy !== null} onclick={() => cal.review(false)}>Decline</button>{/if}
							<button class="btn primary sm" data-testid="calibrate-accept" disabled={cal.busy !== null} onclick={() => cal.review(true)}>{review.choice ? 'Accept' : 'Continue'}</button>
						</div>
					{:else}
						<p class="aq-small">The run is measuring.</p>
					{/if}
				</section>
			{/if}

			{#if rows.length}
				<section class="aq-panel" aria-labelledby="cal-points-title" data-testid="calibrate-points">
					<div class="aq-head"><h2 id="cal-points-title">Points</h2><span class="aq-sub" data-testid="calibrate-tally">{tallyWords(count)}</span></div>
					<p class="aq-small aq-muted" data-testid="calibrate-points-words">{POINTS_WORDS[run.mode]}</p>
					<CalibrationGraphs points={run.points} />
					<div class="aq-scroll">
						<table class="aq-table">
							<thead><tr><th>Channel</th><th>Quantity</th><th class="num">Nominal</th><th class="num">Tolerance</th><th class="num">As Found</th><th>Result</th><th class="num">As Left</th><th>Result</th></tr></thead>
							<tbody>
								{#each rows as r (r.key)}
									<tr data-testid="calibrate-point">
										<td>{r.channel}</td><td>{r.quantity}</td><td class="num">{r.nominal}</td><td class="num">{r.tolerance}</td>
										<td class="num">{r.asFound.error}</td><td class="verdict"><span aria-hidden="true">{r.asFound.mark}</span> {r.asFound.words}</td>
										<td class="num">{r.asLeft?.error ?? '-'}</td><td class="verdict">{#if r.asLeft}<span aria-hidden="true">{r.asLeft.mark}</span> {r.asLeft.words}{:else}-{/if}</td>
									</tr>
								{/each}
							</tbody>
						</table>
					</div>
				</section>
			{/if}
		{/if}

		{#if shown}
			<section class="aq-panel" aria-labelledby="cal-shown-title" data-testid="calibrate-shown">
				<div class="aq-head"><h2 id="cal-shown-title">Results of {shown.record.record_id}</h2><span class="aq-sub">{shown.passed ? 'Passed' : 'Did not pass'}, {shown.record.date}, {tallyWords(tally(shownRows))}</span></div>
				<div class="aq-actions">
					<button class="btn sm" data-testid="calibrate-print" onclick={() => deliver('print', shown)}>Print or Save as PDF</button>
					<button class="btn sm" data-testid="calibrate-save-page" onclick={() => deliver('page', shown)}>Save as Web Page</button>
					<button class="btn sm" data-testid="calibrate-save-csv" onclick={() => deliver('csv', shown)}>Save as CSV</button>
					<button class="btn ghost sm" onclick={() => cal.show(null)}>Close Results</button>
				</div>
				{#if said}<p class="refusal" role="alert">{said}</p>{/if}
				<CalibrationGraphs points={shown.record.points} />
			</section>
		{/if}

		<section class="aq-panel" aria-labelledby="cal-records-title" data-testid="calibrate-records">
			<div class="aq-head"><h2 id="cal-records-title">Records</h2><span class="aq-sub">The station's calibration and verification records, newest first.</span></div>
			{#if cal.records && cal.records.records.length}
				<table class="aq-table">
					<thead><tr><th>Record</th><th>Kind</th><th>Date</th><th>Due</th><th>Result</th><th>Operator</th><th><span class="visually-hidden">Results</span></th></tr></thead>
					<tbody>
						{#each cal.records.records as r (r.record_id)}
							<tr><td>{r.record_id}</td><td>{r.kind === 'calibration' ? 'Calibration' : 'Verification'}</td><td>{r.date}</td><td>{r.due_on ?? '-'}</td><td><span aria-hidden="true">{r.passed ? VERDICT_WORDS.pass.mark : VERDICT_WORDS.fail.mark}</span> {r.passed ? 'Passed' : 'Did not pass'}</td><td>{r.operator}</td><td><button class="btn sm" data-testid="calibrate-show" aria-expanded={shown?.record.record_id === r.record_id} disabled={cal.busy !== null} onclick={() => cal.show(shown?.record.record_id === r.record_id ? null : r.record_id)}>{shown?.record.record_id === r.record_id ? 'Close Results' : 'Show Results'}</button></td></tr>
						{/each}
					</tbody>
				</table>
			{:else}
				<p class="aq-small aq-muted">No records yet.</p>
			{/if}
			{#if cal.records?.unusable.length}<p class="aq-small" data-testid="calibrate-unusable">Not read: {cal.records.unusable.map((u) => `${u.path} (${u.why})`).join('; ')}</p>{/if}
		</section>
	</div>
	{/if}
</div>

<style>
	.calibrate {
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 0;
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px var(--sp-2);
		min-height: 40px;
		padding: 4px var(--sp-4);
		border-bottom: 1px solid var(--line-1);
	}

	.back {
		gap: 4px;
		margin-left: calc(-1 * var(--sp-2));
		color: var(--text-2);
	}

	.sep {
		color: var(--text-4);
	}

	.tabs {
		display: flex;
		align-items: flex-end;
		gap: 2px;
		margin: var(--sp-3) var(--sp-5) 0;
		border-bottom: 1px solid var(--line-2);
	}

	.tabs button {
		position: relative;
		height: 34px;
		padding: 0 14px;
		font-size: var(--text-sm);
		font-weight: var(--weight-medium);
		color: var(--text-3);
		background: transparent;
		border: 0;
		border-radius: var(--radius-md) var(--radius-md) 0 0;
		cursor: pointer;
	}

	.tabs button:hover {
		color: var(--text-1);
		background: var(--bg-2);
	}

	/* The tab shown: bold words and a bar under them, not a colour alone. */
	.tabs button.on {
		color: var(--text-1);
		font-weight: var(--weight-strong);
	}

	.tabs button.on::after {
		content: '';
		position: absolute;
		left: 8px;
		right: 8px;
		bottom: -1px;
		height: 3px;
		background: var(--blue-2);
		border-radius: 2px 2px 0 0;
	}

	.here {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.body {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-height: 0;
		overflow-y: auto;
		padding: var(--sp-4) var(--sp-5) var(--sp-6);
		max-width: 1180px;
	}

	.fields {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
		gap: var(--sp-3);
		margin: var(--sp-3) 0;
	}

	.fld {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.refusal {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.ack,
	.proposals,
	.notes {
		margin: var(--sp-2) 0;
		padding-left: var(--sp-4);
		font-size: var(--text-sm);
	}

	.ack {
		list-style: none;
		padding-left: 0;
	}

	.verdict {
		white-space: nowrap;
	}
</style>
