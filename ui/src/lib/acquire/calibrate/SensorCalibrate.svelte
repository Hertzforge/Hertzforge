<script lang="ts">
	/**
	 * Calibrate's Accelerometer tab: a sensor compared with a reference gauge on the station's
	 * shaker (docs/sensor-calibration.md).
	 *
	 * The service plans the run and holds every protection: it opens nothing to plan, drives nothing
	 * before a person's acknowledgment and nothing but on Measure, keeps the drive at zero while a
	 * person acts, and refuses the acknowledgment and the review to an agent. This tab sets the run
	 * up, shows the plan or why the service refused it, walks the step the run waits on with its
	 * diagram, and shows each point as it comes in, the response and the results in words and shapes
	 * (never by colour alone).
	 */
	import UseStationName from '$lib/shell/UseStationName.svelte';
	import { counted } from '$lib/viz/format';
	import type { AppState } from '$lib/app/state.svelte';
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import { MARKER_ORDER } from '$lib/viz/roles';
	import type { Arrangement, ReferenceClass, SensorMode } from '$lib/protocol/calibrateSensor';
	import { VERDICT_WORDS, acknowledged } from './calibrateWords';
	import { sensorDraftProblem, type SensorDraft } from './sensorCalibrateStore.svelte';
	import {
		ARRANGEMENT_WORDS,
		CLASS_WORDS,
		LIVE_STATUS_WORDS,
		SENSOR_MODE_WORDS,
		SENSOR_STATE_WORDS,
		fixed,
		hzWords,
		inputName,
		kindWords,
		liveRows,
		liveTally,
		personOnly,
		refusalWords,
		responseViews,
		resultRows,
		sensorEndWords,
		sensorProgressWords,
		sensorWaitingTitle,
		signed,
		stepWords
	} from './sensorCalibrateWords';
	import SensorDiagram from './SensorDiagram.svelte';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	type TextKey = { [K in keyof SensorDraft]: SensorDraft[K] extends string ? (string extends SensorDraft[K] ? K : never) : never }[keyof SensorDraft];

	const sc = $derived(app.calibrateSensor);
	const cal = $derived(app.calibrate);
	const acq = $derived(app.acquire);
	const d = $derived(sc.draft);
	const run = $derived(sc.run);
	const waiting = $derived(run?.waiting ?? null);
	const ended = $derived(run !== null && ['finished', 'aborted', 'failed'].includes(run.state));
	const measuring = $derived(run?.state === 'measuring');
	const problem = $derived(sensorDraftProblem(d));
	const whyNot = $derived(
		!acq.connected ? 'The control service is not connected.' : !acq.isController ? 'Take control to calibrate a sensor.' : acq.locked ? 'A test run is live.' : cal.isLive ? 'A station calibration is live.' : null
	);
	const seat = $derived(acq.session?.controller ?? null);
	const canClaim = $derived(acq.connected && !acq.isController && (!seat || !seat.present));
	const live = $derived(liveRows(run, sc.readings, sc.referencePoints));
	const views = $derived(responseViews(run?.results, live, sc.referencePoints));
	const results = $derived(resultRows(run?.results));
	const recordKind = $derived(run?.record?.kind ?? CLASS_WORDS[sc.sent?.reference.reference_class ?? d.ref_class].kind);
	/** Channel table rows bound to the test sensor's serial, in g. */
	const bound = $derived(
		d.sensor_serial.trim() === '' ? [] : acq.rows.filter((r) => (r.serial_number ?? '').trim() === d.sensor_serial.trim() && r.units === 'g' && r.sensitivity_mv_per_eu > 0)
	);
	const stationRecords = $derived([
		...(cal.records?.records ?? []).map((r) => ({ id: r.record_id, words: `${r.record_id} (${r.kind}, ${r.date})` })),
		...(cal.records?.simulated ?? []).map((r) => ({ id: r.record_id, words: `${r.record_id} (${r.kind}, ${r.date}, simulator)` }))
	]);
	const stationIn = $derived(run?.station ?? null);
	const refIn = $derived(waiting?.kind === 'connection' ? inputName(waiting.reference_input, 'reference input') : (stationIn?.inputs[0]?.channel ?? d.reference_input) || 'reference input');
	const testIn = $derived(waiting?.kind === 'connection' ? inputName(waiting.test_input, 'test input') : (stationIn?.inputs[1]?.channel ?? d.test_input) || 'test input');
	const outName = $derived((stationIn?.outputs[0]?.channel ?? d.drive_output) || 'drive output');
	const arrangement = $derived<Arrangement>(sc.sent?.mounting.arrangement ?? d.arrangement);
	const styles = (n: number) => Array.from({ length: n }, (_, i) => ({ marker: i === 0 ? MARKER_ORDER[0] : null }));

	const MODES: SensorMode[] = ['sensor_check', 'comparison', 'linearity'];
	const CLASSES: ReferenceClass[] = ['reference_standard', 'calibrated_gauge', 'working'];
	const ARRANGEMENTS: Arrangement[] = ['stacked_on_reference', 'stacked_on_block', 'side_by_side'];
	const BUILT_IN_SPECS = ['Generic 100 mV/g IEPE', 'Generic 10 mV/g IEPE'];

	let ticked = $state<boolean[]>([]);

	/** A new acknowledgment starts unticked. */
	$effect(() => {
		if (waiting?.kind === 'acknowledgment') ticked = waiting.statements.map(() => false);
	});
</script>

{#snippet field(label: string, key: TextKey, opts: { hint?: string; numeric?: boolean; list?: string } = {})}
	<label class="fld">
		<span class="lbl">{label}</span>
		<input class="field" data-testid="sensor-{key}" inputmode={opts.numeric ? 'decimal' : undefined} list={opts.list} placeholder={opts.hint ?? ''} bind:value={sc.draft[key]} />
	</label>
{/snippet}

<div class="body" data-testid="sensor-calibrate">
	{#if sc.syncError}<p class="aq-small" role="alert" data-testid="sensor-sync-error">{sc.syncError}</p>{/if}
	{#if sc.refusal}<p class="refusal" role="alert" data-testid="sensor-refusal"><span aria-hidden="true">✗</span> {refusalWords(sc.refusal)}</p>{/if}

	{#if run === null}
		<section class="aq-panel" aria-labelledby="sc-setup-title" data-testid="sensor-setup">
			<div class="aq-head"><h2 id="sc-setup-title">Set Up</h2><span class="aq-sub">An accelerometer compared with a reference gauge on the station’s shaker.</span></div>
			<div class="aq-seg" role="radiogroup" aria-label="Mode">
				{#each MODES as m (m)}
					<button role="radio" aria-checked={d.mode === m} data-testid="sensor-mode-{m}" onclick={() => (sc.draft.mode = m)}>{SENSOR_MODE_WORDS[m].title}</button>
				{/each}
			</div>
			<p class="aq-small aq-muted" data-testid="sensor-mode-summary">{SENSOR_MODE_WORDS[d.mode].summary}</p>
			<div class="fields">
				{@render field('Operator', 'operator')}
				<UseStationName value={sc.draft.operator} onuse={(name) => (sc.draft.operator = name)} />
				{@render field('Ambient, °C', 'ambient_c', { numeric: true })}
				{@render field('Shaker and Amplifier', 'shaker', { hint: 'As the record names them' })}
			</div>
		</section>

		<section class="aq-panel" aria-labelledby="sc-sensor-title" data-testid="sensor-test">
			<div class="aq-head"><h2 id="sc-sensor-title">Test Sensor</h2></div>
			<div class="fields">
				{@render field('Make', 'sensor_make')}
				{@render field('Model', 'sensor_model')}
				{@render field('Serial', 'sensor_serial')}
				<div class="fld">
					<span class="lbl">Interface</span>
					<div class="aq-seg sm" role="radiogroup" aria-label="Interface">
						<button role="radio" aria-checked={d.sensor_interface === 'iepe'} data-testid="sensor-interface-iepe" onclick={() => (sc.draft.sensor_interface = 'iepe')}>IEPE</button>
						<button role="radio" aria-checked={d.sensor_interface === 'voltage'} data-testid="sensor-interface-voltage" onclick={() => (sc.draft.sensor_interface = 'voltage')}>Voltage</button>
					</div>
				</div>
				{@render field('Specification', 'sensor_spec', { hint: 'A built-in model or a file of your own', list: 'sensor-specs' })}
				{@render field('Channel Table Sensitivity, mV/g', 'channel_mv_per_g', { numeric: true, hint: 'The value in use, for the as-found figure' })}
			</div>
			{#if bound.length}
				<div class="aq-actions" data-testid="sensor-bound">
					<span class="aq-small">The channel table has this serial on {bound.map((r) => `row ${r.index + 1}${r.description ? ` (${r.description})` : ''}`).join(', ')}.</span>
					<button class="btn sm" data-testid="sensor-use-table" onclick={() => (sc.draft.channel_mv_per_g = String(bound[0].sensitivity_mv_per_eu))}>Use Its {fixed(bound[0].sensitivity_mv_per_eu, 3)} mV/g</button>
				</div>
			{/if}
			<p class="aq-small aq-muted">A specification gives the sensor’s tolerance and response limits; without one, the results are indications.</p>
		</section>

		<section class="aq-panel" aria-labelledby="sc-ref-title" data-testid="sensor-reference">
			<div class="aq-head"><h2 id="sc-ref-title">Reference Gauge</h2></div>
			<div class="fields">
				{@render field('Make', 'ref_make')}
				{@render field('Model', 'ref_model')}
				{@render field('Serial', 'ref_serial')}
			</div>
			<div class="aq-seg" role="radiogroup" aria-label="Reference class">
				{#each CLASSES as c (c)}
					<button role="radio" aria-checked={d.ref_class === c} data-testid="sensor-class-{c}" onclick={() => (sc.draft.ref_class = c)}>{CLASS_WORDS[c].title}</button>
				{/each}
			</div>
			<p class="aq-small" data-testid="sensor-class-words">{CLASS_WORDS[d.ref_class].what} <strong>{CLASS_WORDS[d.ref_class].result}</strong></p>
			<div class="fields">
				{@render field('Certificate or Card', 'ref_certificate')}
				{@render field('Calibrated On', 'ref_calibrated_on', { hint: 'YYYY-MM-DD' })}
				{@render field('Due On', 'ref_due_on', { hint: 'YYYY-MM-DD' })}
				{#if d.ref_class === 'working'}{@render field('Record That Set It', 'ref_source_record')}{/if}
			</div>
			<div class="fld">
				<span class="lbl">Sensitivity</span>
				<div class="aq-seg sm" role="radiogroup" aria-label="How the sensitivity is given">
					<button role="radio" aria-checked={d.ref_form === 'single'} data-testid="sensor-ref-single" onclick={() => (sc.draft.ref_form = 'single')}>One Value</button>
					<button role="radio" aria-checked={d.ref_form === 'table'} data-testid="sensor-ref-table" onclick={() => (sc.draft.ref_form = 'table')}>A Table</button>
				</div>
			</div>
			{#if d.ref_form === 'single'}
				<div class="fields">
					{@render field('Sensitivity, mV/g', 'ref_mv_per_g', { numeric: true })}
					{@render field('At, Hz', 'ref_hz', { numeric: true })}
					{@render field('Response Away From It, ±%', 'ref_response_pct', { numeric: true, hint: 'From its specification when blank' })}
				</div>
			{:else}
				<label class="fld">
					<span class="lbl">One point per line: Hz, mV/g, and phase in degrees if the certificate gives it</span>
					<textarea class="field table-text" rows="8" data-testid="sensor-ref_table" bind:value={sc.draft.ref_table} placeholder={'100, 10.13\n159.2, 10.12, -0.4'}></textarea>
				</label>
				<p class="aq-small aq-muted">Read between its points on a logarithmic frequency axis; a frequency outside the table is refused, never extrapolated.</p>
			{/if}
			<div class="fields">
				{@render field('Uncertainty, ±%', 'ref_uncertainty_pct', { numeric: true })}
				<div class="fld">
					<span class="lbl">Stated As</span>
					<div class="aq-seg sm" role="radiogroup" aria-label="How the uncertainty is stated">
						<button role="radio" aria-checked={d.ref_distribution === 'rectangular'} data-testid="sensor-dist-rectangular" onclick={() => (sc.draft.ref_distribution = 'rectangular')}>A Tolerance</button>
						<button role="radio" aria-checked={d.ref_distribution === 'normal'} data-testid="sensor-dist-normal" onclick={() => (sc.draft.ref_distribution = 'normal')}>Expanded, at k</button>
					</div>
				</div>
				{#if d.ref_distribution === 'normal'}{@render field('k', 'ref_k', { numeric: true })}{/if}
				{@render field('Specification', 'ref_spec', { hint: 'A built-in model or a file of your own', list: 'sensor-specs' })}
			</div>
			<p class="aq-small aq-muted">{d.ref_distribution === 'normal' ? 'An expanded uncertainty is divided by its k.' : 'A tolerance with no confidence level is taken as a rectangular limit, divided by √3.'}</p>
		</section>

		<section class="aq-panel" aria-labelledby="sc-mount-title" data-testid="sensor-mounting">
			<div class="aq-head"><h2 id="sc-mount-title">Mounting</h2></div>
			<div class="aq-seg" role="radiogroup" aria-label="Arrangement">
				{#each ARRANGEMENTS as a (a)}
					<button role="radio" aria-checked={d.arrangement === a} data-testid="sensor-arrangement-{a}" onclick={() => (sc.draft.arrangement = a)}>{ARRANGEMENT_WORDS[a].title}</button>
				{/each}
			</div>
			<div class="split">
				<div>
					<p class="aq-small">{ARRANGEMENT_WORDS[d.arrangement].what}</p>
					<div class="fields">
						{@render field('Torque, N·m', 'torque_nm', { numeric: true })}
						{@render field('Stud or Adapter', 'adapter')}
						{@render field('Relative Motion, ±%', 'relative_motion_pct', { numeric: true })}
						{#if d.arrangement === 'stacked_on_reference'}{@render field('Why None', 'relative_motion_statement', { hint: 'The test sensor is on the reference’s top face' })}{/if}
					</div>
				</div>
				<SensorDiagram kind="mounting" arrangement={d.arrangement} />
			</div>
		</section>

		<section class="aq-panel" aria-labelledby="sc-station-title" data-testid="sensor-station">
			<div class="aq-head"><h2 id="sc-station-title">Station</h2><span class="aq-sub">The two inputs as first connected, and the shaker’s drive.</span></div>
			<div class="fields">
				{@render field('Reference Input', 'reference_input', { hint: 'device/channel; the stack’s own on the simulator' })}
				{@render field('Test Input', 'test_input', { hint: 'device/channel' })}
				{@render field('Drive Output', 'drive_output', { hint: 'device/channel; the first output if blank' })}
				{@render field('Drive Limit, V peak', 'drive_limit_v', { numeric: true, hint: 'Required: the most the shaker may take' })}
				<label class="fld">
					<span class="lbl">Station Calibration in Force</span>
					<select class="field" data-testid="sensor-station-record" bind:value={sc.draft.station_record}>
						<option value="">None: the channel swap takes out the mismatch</option>
						{#each stationRecords as r (r.id)}<option value={r.id}>{r.words}</option>{/each}
					</select>
				</label>
				{#if d.station_record}{@render field('Inputs’ Gain Match, ±dB', 'gain_match_db', { numeric: true, hint: 'From that record' })}{/if}
			</div>
			<p class="aq-small aq-muted">The drive is held under the smallest of this limit, the output’s range and 10 V; a level the shaker cannot reach under it is refused.</p>
		</section>

		<section class="aq-panel" aria-labelledby="sc-opts-title" data-testid="sensor-options">
			<div class="aq-head"><h2 id="sc-opts-title">Options and Settings</h2><span class="aq-sub">Blank keeps the procedure’s default.</span></div>
			<div class="fields">
				<label class="fld check"><input type="checkbox" data-testid="sensor-swap" bind:checked={sc.draft.channel_swap} /> <span>Swap the cables (required without a station calibration)</span></label>
				{#if d.channel_swap && d.mode === 'comparison'}<label class="fld check"><input type="checkbox" data-testid="sensor-swap-ends" bind:checked={sc.draft.swap_at_band_ends} /> <span>Swap at the band’s ends as well</span></label>{/if}
				{@render field('Remounts', 'remounts', { numeric: true, hint: '0' })}
				{@render field('Blocks per Point', 'blocks', { numeric: true, hint: '4' })}
				{@render field('Reference Frequency, Hz', 'reference_hz', { numeric: true, hint: '159.2' })}
				{@render field('Level, g peak', 'level_g', { numeric: true, hint: '1' })}
				{#if d.mode === 'comparison'}
					{@render field('Band From, Hz', 'band_lo_hz', { numeric: true, hint: '10' })}
					{@render field('Band To, Hz', 'band_hi_hz', { numeric: true, hint: '2000' })}
				{/if}
				{#if d.mode === 'linearity'}{@render field('Linearity Levels, g', 'linearity_levels_g', { hint: '0.5, 1, 2, 5, 10' })}{/if}
				{#if d.mode === 'sensor_check'}{@render field('Check Tolerance, ±%', 'check_tolerance_pct', { numeric: true, hint: 'The specification’s when blank' })}{/if}
				{@render field('Swap Residual, ±%', 'swap_residual_pct', { numeric: true, hint: 'Needed with one swap point' })}
				{@render field('Shaker Side Motion, %', 'side_motion_pct', { numeric: true, hint: 'Of the axial motion' })}
				{@render field('Test Sensor Transverse, %', 'dut_transverse_pct', { numeric: true, hint: 'Its specification’s when blank' })}
				{@render field('Reference Transverse, %', 'reference_transverse_pct', { numeric: true, hint: 'Its specification’s when blank' })}
			</div>
		</section>

		<div class="aq-actions foot">
			{#if problem}<span class="aq-small aq-muted" data-testid="sensor-problem">{problem}</span>{:else if whyNot}<span class="aq-small aq-muted">{whyNot}</span>{/if}
			{#if canClaim && !acq.locked}<button class="btn sm" data-testid="sensor-claim" disabled={acq.busy === 'Take Control'} onclick={() => acq.claim()}>Take Control</button>{/if}
			<button class="btn primary sm" data-testid="sensor-configure" disabled={!!problem || !!whyNot || sc.busy !== null} onclick={() => sc.configure()}>Plan the Run</button>
		</div>
		<datalist id="sensor-specs">{#each BUILT_IN_SPECS as s (s)}<option value={s}></option>{/each}</datalist>
	{:else}
		<section class="aq-panel" aria-labelledby="sc-run-title" data-testid="sensor-run">
			<div class="aq-head">
				<h2 id="sc-run-title">{SENSOR_MODE_WORDS[run.mode].title}: {SENSOR_STATE_WORDS[run.state]}</h2>
				<span class="aq-sub" data-testid="sensor-progress">{sensorProgressWords(run)}</span>
				<span class="aq-spacer"></span>
				{#if run.state === 'configured'}
					<button class="btn ghost sm" data-testid="sensor-change" disabled={sc.busy !== null} onclick={() => sc.dismiss()}>Change the Setup</button>
				{:else if !ended}
					<button class="btn sm" data-testid="sensor-interrupt" disabled={sc.busy !== null} onclick={() => sc.interrupt()}>Interrupt</button>
					<button class="btn sm abort" data-testid="sensor-abort" onclick={() => sc.abort()}>Abort</button>
				{:else}
					<button class="btn sm" data-testid="sensor-new" disabled={sc.busy !== null} onclick={() => sc.dismiss()}>New Sensor Calibration</button>
				{/if}
			</div>
			<p class="aq-small" data-testid="sensor-kind">This run makes a <strong>{kindWords(recordKind).toLowerCase()}</strong>{recordKind === 'check' ? ', not a calibration: the reference is not a reference standard' : ' against a reference standard'}. Drive held under {fixed(run.drive_limit_v, 2)} V peak.</p>
			{#if run.message || ended}<p class="aq-small" data-testid="sensor-message">{ended ? sensorEndWords(run) : run.message}</p>{/if}
		</section>

		{#if run.plan && !ended}
			<section class="aq-panel" aria-labelledby="sc-plan-title" data-testid="sensor-plan">
				<details open={run.state === 'configured'}>
					<summary><h2 id="sc-plan-title" class="inline">The Plan</h2> <span class="aq-sub">{counted(run.plan.steps.length, 'step')}{run.plan.swap_hz.length ? `; the cables swapped at ${run.plan.swap_hz.map(hzWords).join(', ')}` : ''}.</span></summary>
					<ol class="steps">{#each run.plan.steps as s, i (i)}<li class:done={i < run.step} class:here={i === run.step}>{#if i === run.step}<span class="aq-small">Now: </span>{/if}{stepWords(s)}</li>{/each}</ol>
					{#if run.plan.notes.length}<ul class="notes">{#each run.plan.notes as n, i (i)}<li>{n}</li>{/each}</ul>{/if}
				</details>
			</section>
		{/if}

		{#if !ended && (waiting || measuring)}
			<section class="aq-panel step" aria-labelledby="sc-step-title" data-testid="sensor-step">
				<div class="aq-head">
					<h2 id="sc-step-title">{sensorWaitingTitle(waiting, run.state)}</h2>
					{#if personOnly(waiting) && !measuring}<span class="person" data-testid="sensor-person-step"><span aria-hidden="true">◆</span> A person’s step</span>{/if}
				</div>
				{#if measuring}
					<p class="aq-small" data-testid="sensor-measuring">Measuring each point up to the next step a person takes. Interrupt ramps the drive to zero and asks for the acknowledgment again; Abort takes the station’s emergency stop.</p>
				{:else if waiting?.kind === 'acknowledgment'}
					<p class="aq-small">Nothing is driven until each statement is ticked. A person at the station gives this; the service refuses it to an agent.</p>
					<ul class="ack">
						{#each waiting.statements as s, i (i)}
							<li><label><input type="checkbox" data-testid="sensor-ack-{i}" bind:checked={ticked[i]} disabled={!acq.answersBench} /> {s}</label></li>
						{/each}
					</ul>
					<div class="aq-actions">
						{#if !acq.answersBench}<span class="aq-small aq-muted" data-testid="sensor-waiting-person">Waiting for a person at the station.</span>{/if}
						<button class="btn primary sm" data-testid="sensor-acknowledge" disabled={!acq.answersBench || !acknowledged(waiting.statements, ticked) || sc.busy !== null} onclick={() => sc.acknowledge(waiting.statements)}>Acknowledge</button>
					</div>
				{:else if waiting?.kind === 'connection' || waiting?.kind === 'swap' || waiting?.kind === 'remount'}
					<div class="split">
						<div>
							<p data-testid="sensor-instruction">{waiting.text}</p>
							<p class="aq-small aq-muted">The drive is at zero and the station closed while you work.</p>
							<div class="aq-actions">
								<button class="btn primary sm" data-testid="sensor-confirm" disabled={!acq.answersBench || sc.busy !== null} onclick={() => sc.confirm(waiting.kind === 'swap' ? 'Swapped' : waiting.kind === 'remount' ? 'Remounted' : 'Connected')}>
									{waiting.kind === 'swap' ? 'Swapped' : waiting.kind === 'remount' ? 'Remounted' : 'Connected'}
								</button>
							</div>
						</div>
						<SensorDiagram kind={waiting.kind === 'connection' ? 'connect' : waiting.kind} {arrangement} referenceInput={refIn} testInput={testIn} output={outName} mount={waiting.kind === 'remount' ? waiting.mount + 1 : 2} />
					</div>
				{:else if waiting?.kind === 'nothing'}
					<p class="aq-small">The next {live.filter((r) => r.status === 'next' || r.status === 'to_come').length ? 'points are' : 'point is'} ready. Measure drives the shaker, holding each level on the reference, up to the next step a person takes.</p>
					<div class="aq-actions"><button class="btn primary sm" data-testid="sensor-measure" disabled={!acq.isController || sc.busy !== null} onclick={() => sc.measure()}>Measure</button></div>
				{:else if waiting?.kind === 'review'}
					<dl class="review" data-testid="sensor-review">
						<dt>Sensitivity found</dt><dd><strong>{fixed(waiting.sensitivity_mv_per_g, 4)} mV/g</strong> ±{fixed(waiting.expanded_pct, 2)} % (k = 2)</dd>
						<dt>In use</dt><dd>{waiting.as_found_mv_per_g === null ? 'none entered' : `${fixed(waiting.as_found_mv_per_g, 4)} mV/g`}</dd>
						<dt>Result</dt><dd><span aria-hidden="true">{VERDICT_WORDS[waiting.verdict].mark}</span> {VERDICT_WORDS[waiting.verdict].words}</dd>
						<dt>Record</dt><dd>{kindWords(recordKind)}</dd>
					</dl>
					<p class="aq-small aq-muted">A person accepts or keeps the sensitivity in use; the service refuses this to an agent. Accepting writes the value found into the record as the sensitivity left in use, under your name. The channel table is not changed here.</p>
					<div class="aq-actions">
						{#if !acq.answersBench}<span class="aq-small aq-muted" data-testid="sensor-waiting-person">Waiting for a person at the station.</span>{/if}
						<button class="btn sm" data-testid="sensor-decline" disabled={!acq.answersBench || sc.busy !== null} onclick={() => sc.review(false)}>Keep the Sensitivity in Use</button>
						<button class="btn primary sm" data-testid="sensor-accept" disabled={!acq.answersBench || sc.busy !== null} onclick={() => sc.review(true)}>Accept</button>
					</div>
				{/if}
			</section>
		{/if}

		{#if live.length}
			<section class="aq-panel" aria-labelledby="sc-points-title" data-testid="sensor-points">
				<div class="aq-head"><h2 id="sc-points-title">Points</h2><span class="aq-sub" data-testid="sensor-tally">{liveTally(live)}</span></div>
				<div class="aq-scroll">
					<table class="aq-table">
						<thead><tr><th>Status</th><th>Point</th><th class="num">Frequency</th><th class="num">Level, g</th><th class="num">Ratio</th><th class="num">Ratio Phase, °</th><th class="num">Coherence</th><th class="num">Sensitivity as Read, mV/g</th></tr></thead>
						<tbody>
							{#each live as r (r.step)}
								<tr data-testid="sensor-point" data-status={r.status}>
									<td class="verdict"><span aria-hidden="true">{LIVE_STATUS_WORDS[r.status].mark}</span> {LIVE_STATUS_WORDS[r.status].words}</td>
									<td>{r.what}</td><td class="num">{hzWords(r.point.hz)}</td><td class="num">{fixed(r.point.level_g, 2)}</td>
									<td class="num">{r.reading ? fixed(r.reading.ratio.magnitude, 6) : '-'}</td><td class="num">{r.reading ? signed(r.reading.ratio.phase_deg, 3) : '-'}</td>
									<td class="num">{r.reading ? fixed(r.reading.coherence, 5) : '-'}</td><td class="num">{fixed(r.asRead, 4)}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				<p class="aq-small aq-muted">As read: the reference’s sensitivity times the ratio, before the channels’ mismatch is taken out. The results give the corrected figures.</p>
			</section>
		{/if}

		{#if views}
			<section class="aq-panel" aria-labelledby="sc-resp-title" data-testid="sensor-response" data-from={views.from}>
				<div class="aq-head"><h2 id="sc-resp-title">Response</h2><span class="aq-sub">{views.from === 'results' ? 'Deviation from the reference point and phase, with the tolerance band (dotted).' : 'As read, relative to the reference point; the tolerance band and the corrections come with the results.'}</span></div>
				<div class="plots">
					<div data-testid="sensor-plot-deviation"><SpectrumPane view={views.deviation} live minHeight={200} copyButton={false} styles={styles(views.deviation.series.length)} /></div>
					<div data-testid="sensor-plot-phase"><SpectrumPane view={views.phase} live minHeight={200} copyButton={false} styles={styles(1)} /></div>
				</div>
			</section>
		{/if}

		{#if results.length}
			<section class="aq-panel" aria-labelledby="sc-results-title" data-testid="sensor-results">
				<div class="aq-head"><h2 id="sc-results-title">Results</h2><span class="aq-sub">{kindWords(recordKind)}{run.results?.nominal_mv_per_g ? `; nominal ${fixed(run.results.nominal_mv_per_g, 3)} mV/g` : ''}.</span></div>
				<div class="aq-scroll">
					<table class="aq-table">
						<thead><tr><th>Point</th><th class="num">Frequency</th><th class="num">Sensitivity, mV/g</th><th class="num">Deviation, %</th><th class="num">Phase, °</th><th class="num">Expanded Uncertainty, %</th><th class="num">TUR</th><th class="num">Tolerance, %</th><th>Result</th></tr></thead>
						<tbody>
							{#each results as r (r.key)}
								<tr data-testid="sensor-result">
									<td>{r.what}</td><td class="num">{r.hz}</td><td class="num">{r.sensitivity}</td><td class="num">{r.deviation}</td><td class="num">{r.phase}</td><td class="num">{r.expanded}</td><td class="num">{r.tur}</td><td class="num">{r.tolerance}</td>
									<td class="verdict"><span aria-hidden="true">{r.mark}</span> {r.words}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
				{#if run.results?.linearity}
					{@const lin = run.results.linearity}
					<table class="aq-table lin" data-testid="sensor-linearity">
						<thead><tr><th class="num">Level, g</th><th class="num">Sensitivity, mV/g</th><th class="num">From the Mean, %</th></tr></thead>
						<tbody>
							{#each lin.levels as l (l.level_g)}<tr><td class="num">{fixed(l.level_g, 2)}</td><td class="num">{fixed(l.sensitivity_mv_per_g, 4)}</td><td class="num">{signed((l.sensitivity_mv_per_g / lin.mean_mv_per_g - 1) * 100, 3)}</td></tr>{/each}
						</tbody>
					</table>
					<p class="aq-small">Linearity at {hzWords(lin.hz)}: mean {fixed(lin.mean_mv_per_g, 4)} mV/g, largest deviation {fixed(lin.max_deviation_pct, 3)} %.</p>
				{/if}
			</section>
		{/if}
	{/if}
</div>

<style>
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

	.fld.check {
		flex-direction: row;
		align-items: center;
		gap: var(--sp-2);
		font-size: var(--text-sm);
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.table-text {
		font-family: var(--font-mono);
		min-height: 90px;
	}

	.split {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(240px, 380px);
		gap: var(--sp-4);
		align-items: start;
	}

	.refusal {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.ack,
	.notes,
	.steps {
		margin: var(--sp-2) 0;
		padding-left: var(--sp-5);
		font-size: var(--text-sm);
	}

	.ack {
		list-style: none;
		padding-left: 0;
	}

	.steps li.done {
		color: var(--text-3);
	}

	.steps li.here {
		font-weight: var(--weight-strong);
	}

	summary {
		cursor: pointer;
	}

	.inline {
		display: inline;
		font-size: var(--text-md);
	}

	.person {
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.review {
		display: grid;
		grid-template-columns: max-content 1fr;
		gap: 4px var(--sp-4);
		margin: var(--sp-2) 0;
		font-size: var(--text-sm);
	}

	.review dt {
		color: var(--text-2);
	}

	.review dd {
		margin: 0;
	}

	.plots {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
		gap: var(--sp-3);
	}

	.verdict {
		white-space: nowrap;
	}

	.lin {
		max-width: 460px;
		margin-top: var(--sp-3);
	}

	.foot {
		justify-content: flex-end;
	}

	@container workspace (max-width: 676px) {
		.split {
			grid-template-columns: 1fr;
		}
	}
</style>
