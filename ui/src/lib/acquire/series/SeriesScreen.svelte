<script lang="ts">
	/**
	 * The Series board: a signed series of tests, carried out in order by the control service's
	 * rules (docs/series.md, "The Series Board"). The bar says where it is and keeps Stop in reach;
	 * the steps are at the left, and at the right whatever waits for a person, the model in use,
	 * what was signed, and the record of every decision. It runs on the simulator only.
	 */
	import { onMount } from 'svelte';
	import '$lib/acquire/acquire.css';
	import type { AppState } from '$lib/app/state.svelte';
	import AgentGate from '$lib/agent/AgentGate.svelte';
	import SeatControls from '$lib/agent/SeatControls.svelte';
	import { agentSeatFeed } from '$lib/agent/context';
	import { isMac } from '$lib/platform';
	import type { NoticesHost } from '../actions';
	import ConfigureButton from '../ConfigureButton.svelte';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import Notices from '../Notices.svelte';
	import StationChip from '../screen/StationChip.svelte';
	import { clock } from '../words';
	import SeriesBuild from './SeriesBuild.svelte';
	import SeriesLoad from './SeriesLoad.svelte';
	import SeriesMark from './SeriesMark.svelte';
	import SeriesPutDown from './SeriesPutDown.svelte';
	import SeriesReport from './SeriesReport.svelte';
	import SeriesModel from './SeriesModel.svelte';
	import SeriesPolicy from './SeriesPolicy.svelte';
	import SeriesRecord from './SeriesRecord.svelte';
	import SeriesSign from './SeriesSign.svelte';
	import SeriesSteps from './SeriesSteps.svelte';
	import SeriesStopPanel from './SeriesStopPanel.svelte';
	import SeriesTerms from './SeriesTerms.svelte';
	import { nowWords } from './seriesProgress';
	import { SIMULATOR_ONLY, STATE_WORDS, says, stepTitle, STOP_WORDS, TAKE_BACK, TAKE_BACK_FROM_ANOTHER } from './seriesWords';

	interface Props {
		app: AppState;
	}
	let { app }: Props = $props();

	const series = $derived(app.series);
	const acq = $derived(app.acquire);
	const mimo = $derived(app.mimo);
	const tests = $derived(app.tests);
	const status = $derived(series.status);
	const lost = $derived(!series.connected && series.loaded);
	const mark = $derived(lost ? { word: `Connection Lost. Last Known: ${STATE_WORDS[series.state].word}`, mark: 'stopped' as const } : series.stopping ? { word: 'Stopping', mark: 'stopping' as const } : STATE_WORDS[series.state]);
	const over = $derived(series.state === 'completed' || series.state === 'ended');
	const seat = $derived(acq.session?.controller ?? null);
	const canClaim = $derived(acq.connected && !acq.isController && (acq.asksBack || !seat || !seat.present));
	const seatFeed = agentSeatFeed();
	const abortKeys = isMac ? 'Cmd .' : 'Ctrl .';
	let heading: HTMLElement;
	let body: HTMLElement;
	let where = $state<HTMLElement>();

	// Whatever has come to wait for a person is at the top.
	const waits = $derived(`${status?.folder}/${status?.to_sign?.phase}/${status?.stop ? status.stops : ''}`);
	$effect(() => {
		void waits;
		body.scrollTo({ top: 0 });
	});
	// A panel that goes away with its button leaves the keyboard here, before what can be done next.
	$effect(() => {
		void waits;
		void series.state;
		if (document.activeElement === document.body || document.activeElement === null) where?.focus({ preventScroll: true });
	});
	const doing = $derived(status && !lost ? nowWords(status, mimo.isLive ? mimo.status : null) : null);

	onMount(() => {
		series.opened();
		if (app.tests.takeFocus()) heading.focus();
	});

	let now = $state(Date.now());
	$effect(() => {
		if (!series.underWay) return;
		now = Date.now();
		const t = setInterval(() => (now = Date.now()), 500);
		return () => clearInterval(t);
	});
	const orphanLeft = $derived(mimo.isLive && acq.orphanDeadline !== null ? Math.max(0, Math.ceil((acq.orphanDeadline - now) / 1000)) : null);

	const startWhy = $derived(series.whyNot ?? (series.hardware ? SIMULATOR_ONLY : null));
	const stopWhy = $derived(!series.connected ? 'The control service is not connected.' : series.stopping ? 'A stop is asked for: it takes effect at the end of the ramp or the step.' : !series.isLive ? 'No step is under way, so there is nothing to stop.' : null);

	const abortWhy = $derived(series.connected ? null : 'The control service is not connected: use the amplifier or the hardware stop.');

	/** The refusals of the board and of the station's own verbs show in one place. */
	const notices: NoticesHost = {
		get refusal() {
			return series.refusal ?? acq.refusal;
		},
		get note(): NoticesHost['note'] {
			return series.note ? { tone: 'info', text: series.note } : acq.note;
		},
		get connected() {
			return acq.connected;
		},
		run: null,
		get isLive() {
			return series.isLive;
		},
		get control() {
			return acq.control;
		},
		get syncError() {
			return series.syncError;
		},
		dismissRefusal() {
			if (series.refusal) series.dismissRefusal();
			else acq.dismissRefusal();
		},
		dismissNote() {
			if (series.note) series.note = null;
			else acq.dismissNote();
		}
	};

</script>

<div class="acquire" data-testid="series-screen" data-state={series.state}>
	<div class="top">
		<div class="crumb">
			{#if tests.canLeave}
				<button class="btn ghost sm back" data-testid="test-type-back" onclick={() => tests.toChooser()}>
					<svg viewBox="0 0 12 12" width="11" height="11" aria-hidden="true"><path d="M7.5 2.5L4 6l3.5 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" /></svg>
					Test type
				</button>
				<span class="sep" aria-hidden="true">/</span>
			{/if}
			<h1 class="here" tabindex="-1" bind:this={heading}>Test Series</h1>
			<StationChip live={false} source={null} />
			<span class="grow"></span>
			<ConfigureButton onclick={() => tests.toConfigure()} />
		</div>

		<section class="bar" aria-label="Series control" data-testid="series-bar">
			<div class="line">
				<span class="state {mark.mark}" role="status" tabindex="-1" bind:this={where} data-testid="series-state" data-state={series.state}><SeriesMark mark={mark.mark} /> {mark.word}</span>
				{#if status && series.loaded}
					<span class="name" data-testid="series-name" title={status.name}>{status.name}</span>
					<dl class="nums">
						<div><dt>Elapsed</dt><dd class="num" data-testid="series-elapsed">{clock(series.elapsed(now))}</dd></div>
						<div><dt>Tests Completed</dt><dd class="num" data-testid="series-runs">{status.runs.done} of {status.runs.of}</dd></div>
						<div><dt>Stops</dt><dd class="num" data-testid="series-stops">{status.stops}</dd></div>
						{#if series.step && series.underWay}<div><dt>Now</dt><dd>{stepTitle(series.step)}{series.step.test && series.step.step !== 'tailor' ? `, ${series.step.test}` : ''}</dd></div>{/if}
					</dl>
				{/if}
				<div class="seat" data-testid="session">
					{#if acq.isController && acq.connected}
						<span class="role mine" data-testid="session-role" data-role="controller">
							<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><circle cx="5" cy="7" r="3.2" fill="currentColor" /><path d="M8 7h5M11 7v2.5M13 7v2" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" /></svg>
							In Control
						</span>
						<button class="btn sm" data-testid="release" onclick={() => acq.release()} disabled={!acq.connected || acq.busy !== null} title="Let another screen take control. A test under way stops with its ramp if nobody takes it.">Release</button>
					{:else}
						<span class="role" data-testid="session-role" data-role="observer">
							<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><path d="M1 7s2.3-4 6-4 6 4 6 4-2.3 4-6 4-6-4-6-4z" fill="none" stroke="currentColor" stroke-width="1.3" /><circle cx="7" cy="7" r="1.8" fill="currentColor" /></svg>
							<span>Observing{#if seat}, {seat.name} {seat.present ? 'has control' : 'held control and is disconnected'}{/if}</span>
						</span>
						<button class="btn sm primary" data-testid="claim" onclick={() => acq.claim()} disabled={!canClaim || acq.busy === 'Take Control'} title={canClaim ? 'Take control of the station and the series.' : seat?.present ? `${seat.name} has control. Control passes when it is released.` : 'The control service is not connected.'}>Take Control</button>
					{/if}<AgentGate seat={seatFeed?.seat}><SeatControls connected={acq.connected} live={series.isLive} /></AgentGate>
					{#if orphanLeft !== null}<span class="orphan" role="alert"><MimoModelMark mark="warn" word="Nobody holds control. The test stops with its ramp in {orphanLeft} s" /></span>{/if}
				</div>
			</div>
			{#if doing}
				<div class="line now" data-testid="series-now">{says(doing.text)}{#if doing.alarm}<MimoModelMark mark="warn" word={doing.alarm} />{/if}</div>
			{/if}
			{#if series.loaded}
				<div class="line verbs">
					{#if series.state === 'ready'}
						<button class="btn primary" class:off={!!startWhy} aria-disabled={!!startWhy} title={startWhy ?? 'Begin the first step.'} data-testid="series-start" onclick={() => !startWhy && series.start()}>Start the Series</button>
					{/if}
					{#if mimo.isLive}
						<button class="btn" data-testid="series-watch" onclick={() => tests.choose('mimo_random')} title="The run's own screen. The top bar comes back here.">Watch the Run</button>
					{/if}
					<p class="says" data-testid="series-stop-words">{series.stopping ? 'Stopping. The test under way ramps down, or the step ends, and then the series waits for a person.' : over ? 'The series is over, and nothing is left to stop.' : STOP_WORDS}</p>
					<div class="ends">
						<button class="btn stop" class:off={!!stopWhy} aria-disabled={!!stopWhy} title={stopWhy ?? undefined} data-testid="series-stop-act" onclick={() => !stopWhy && series.stop()}>
							<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M2 4h4l8 8" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" /></svg>
							<span class="two"><span>Stop the Series</span><small>Ramps down</small></span>
						</button>
						{#if mimo.isLive}
							<button class="btn abort" class:off={!!abortWhy} aria-disabled={!!abortWhy} data-testid="series-abort" aria-keyshortcuts={abortKeys.replace('Cmd', 'Meta').replace('Ctrl', 'Control').replace(' ', '+')} title={abortWhy ?? `Abort the test under way now (${abortKeys}). The series then stops for a person.`} onclick={() => mimo.abort()}>
								<svg viewBox="0 0 14 14" width="16" height="16" aria-hidden="true"><path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M4.8 7h4.4" stroke="var(--status-fail-fill)" stroke-width="1.8" stroke-linecap="round" /></svg>
								<span class="two"><span>Abort the Run</span><small>Immediate</small></span>
								<kbd>{abortKeys}</kbd>
							</button>
						{/if}
					</div>
				</div>
			{/if}
		</section>
		{#if series.hardware}
			<div class="aq-notice warn" role="status" data-testid="series-simulator-only">
				<MimoModelMark mark="warn" word="Simulator Only" />
				<div class="grow">{SIMULATOR_ONLY} Choose the simulator in Configure.</div>
			</div>
		{/if}
		{#if mimo.refusal}
			<div class="aq-notice warn" role="alert"><div class="grow"><strong>{mimo.refusal.title}.</strong> {mimo.refusal.message}</div><button class="btn sm" data-testid="series-run-refusal-close" onclick={() => mimo.dismissRefusal()}>Close</button></div>
		{/if}
		{#if acq.asksBack && !acq.isController}
			<div class="aq-notice warn" role="status" data-testid="series-take-back">
				<MimoModelMark mark="warn" word="Not in Control" />
				<div class="grow">{seat?.present ? TAKE_BACK_FROM_ANOTHER : TAKE_BACK}{orphanLeft !== null ? ` With nobody in control the test under way ramps down in ${orphanLeft} s.` : ''}</div>
				<button class="btn sm primary" data-testid="series-take-back-act" onclick={() => acq.claim()} disabled={!acq.connected || acq.busy === 'Take Control'}>Take Control Back</button>
			</div>
		{/if}
		<Notices acq={notices} />
	</div>

	<div class="body" bind:this={body}>
		{#if status && series.loaded}
			<div class="board">
				<SeriesSteps {status} />
				<div class="side">
					{#if status.to_sign}
						{#key status.to_sign.digest}<SeriesSign {series} {status} toSign={status.to_sign} />{/key}
					{:else if status.stop}
						{#key `${status.stops}/${status.stop.step}/${status.stop.rule}`}<SeriesStopPanel {series} {status} stop={status.stop} />{/key}
					{/if}
					{#if status.state === 'completed' || status.state === 'ended'}
						<section class="aq-panel" data-testid="series-over">
							<div class="aq-head"><SeriesMark mark={mark.mark} /><h2>{mark.word}</h2></div>
							<p class="outcome" data-testid="series-outcome">{status.outcome}</p>
							<ul class="came" data-testid="series-tests">
								{#each status.tests as t (t.test)}<li><strong>{t.test}</strong> {t.words}</li>{/each}
							</ul>
							<p class="aq-small">{status.stops} {status.stops === 1 ? 'stop' : 'stops'} for a person. The record below is closed and sealed.</p>
						</section>
						<SeriesReport {app} {series} />
						<SeriesLoad {series} />
						<SeriesBuild {app} {series} />
					{/if}
					{#if status.same_person}<p class="same" data-testid="series-same-person"><MimoModelMark mark="warn" word="One Signer" /> {status.same_person}</p>{/if}
					<SeriesModel {series} />
					<SeriesRecord {series} entries={series.entries} folder={status.folder} />
					{#if ['unsigned', 'ready', 'waiting_for_signature', 'stopped'].includes(status.state)}<SeriesPutDown {series} />{/if}
					{#if status.given && !status.to_sign}
						<section class="aq-panel" aria-labelledby="sp-title" data-testid="series-signed">
							<div class="aq-head"><h2 id="sp-title">Signed Policy and Terms</h2><span class="aq-sub">{status.given.design}, serial {status.given.unit}</span></div>
							<SeriesPolicy policy={status.given.policy} />
							<h3>Terms</h3>
							<SeriesTerms terms={status.given.terms} />
						</section>
					{/if}
				</div>
			</div>
		{:else}
			<div class="first">
				<div class="start">
					<SeriesLoad {series} />
					<SeriesBuild {app} {series} />
				</div>
				<section class="aq-panel" aria-labelledby="sw-title">
					<div class="aq-head"><h2 id="sw-title">What a Series Does</h2></div>
					<ol class="how">
						<li>A person signs the series: its tests, what may be changed in them, and what it does when something is found.</li>
						<li>The rules read the <strong>article model</strong>, a stored measurement of how the article responds, and fit each test to it.</li>
						<li>A person signs the tests exactly as they will be driven.</li>
						<li>Each test runs after a low-level check that the article still responds as the model says, with the same check after it.</li>
						<li>It stops for a person at whatever it was not signed to go on from, and every decision is recorded with its reason.</li>
					</ol>
					<h3>The Words It Uses</h3>
					<dl class="terms">
						<dt>Tailor</dt><dd>To change a specification so that this article is tested as intended, for example to lower a band where it responds too much.</dd>
						<dt>Policy</dt><dd>What tailoring may change and how far, with the limits on the predicted response and drive.</dd>
						<dt>Terms</dt><dd>What the series does at a check that is not as the model, and how each test starts.</dd>
						<dt>Agent</dt><dd>A program that holds the station for a person. It may read a series, ask for a stop and propose a release. It may not sign, start or release one.</dd>
					</dl>
				</section>
			</div>
		{/if}
	</div>
</div>

<style>
	.acquire {
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 0;
	}

	.top {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		padding: var(--sp-2) var(--sp-5) 0;
	}

	.crumb {
		display: flex;
		align-items: center;
		gap: var(--sp-1);
		min-height: 24px;
		min-width: 0;
	}

	.grow {
		flex: 1;
	}

	.crumb .back {
		gap: 4px;
		margin-left: calc(-1 * var(--sp-2));
		color: var(--text-2);
	}

	.crumb .sep {
		color: var(--text-4);
	}

	.here {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.here:focus {
		outline: none;
	}

	.bar {
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
	}

	.line {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2) var(--sp-3);
		padding: 10px var(--sp-4);
	}

	.line.verbs {
		border-top: 1px solid var(--line-1);
	}

	.state {
		display: inline-flex;
		align-items: center;
		gap: 7px;
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}

	.state:focus {
		outline: none;
	}

	.state.running,
	.state.done,
	.state.sign,
	.state.ready {
		color: var(--blue-1);
	}

	.state.stopped,
	.state.stopping {
		color: var(--amber-1);
	}

	.name {
		max-width: 34ch;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.nums {
		display: flex;
		flex-wrap: wrap;
		gap: 4px var(--sp-4);
		margin: 0;
	}

	.nums div {
		display: flex;
		align-items: baseline;
		gap: 6px;
	}

	dt {
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	dd {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.seat {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2);
		margin-left: auto;
	}

	.role {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.role.mine {
		color: var(--blue-1);
		font-weight: var(--weight-strong);
	}

	.orphan {
		font-size: var(--text-xs);
	}

	.terms {
		display: grid;
		grid-template-columns: 64px minmax(0, 1fr);
		gap: 6px var(--sp-2);
		margin: 0;
	}

	.terms dd {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.now {
		border-top: 1px solid var(--line-1);
		font-size: var(--text-sm);
		font-variant-numeric: tabular-nums;
		color: var(--text-1);
	}

	.says {
		flex: 1;
		min-width: 240px;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.ends {
		display: flex;
		gap: var(--sp-2);
		margin-left: auto;
	}

	.two {
		display: inline-flex;
		flex-direction: column;
		align-items: flex-start;
		line-height: 1.05;
	}

	.two small {
		font-size: var(--text-2xs);
		font-weight: var(--weight-regular);
		opacity: 0.8;
	}

	.stop,
	.abort {
		height: 38px;
		padding: 0 14px 0 11px;
	}

	.stop:not(.off) {
		color: var(--amber-1);
		background: var(--amber-weak);
		border-color: var(--amber-line);
	}

	.abort {
		color: var(--status-fail-text);
		background: var(--status-fail-fill);
		border-color: var(--status-fail-fill);
	}

	.btn.off {
		opacity: 0.5;
		cursor: default;
	}

	.body {
		/* holds the hidden labels and boxes inside it, or they stretch the page */
		position: relative;
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: var(--sp-3) var(--sp-5) var(--sp-6);
	}

	.board {
		display: grid;
		grid-template-columns: minmax(300px, 380px) minmax(0, 1fr);
		gap: var(--sp-3);
		align-items: start;
	}

	.side {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	h3 {
		margin: var(--sp-4) 0 var(--sp-2);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	.same {
		margin: 0;
		font-size: var(--text-sm);
	}

	.outcome {
		font-size: var(--text-md);
		font-weight: var(--weight-strong);
	}

	.came {
		display: grid;
		gap: 2px;
		margin: var(--sp-2) 0;
		padding: 0;
		list-style: none;
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.start {
		display: grid;
		gap: var(--sp-3);
		min-width: 0;
	}

	.first {
		display: grid;
		grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
		gap: var(--sp-3);
		align-items: start;
	}

	.how {
		display: grid;
		gap: 6px;
		margin: 0;
		padding-left: var(--sp-5);
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	@media (max-width: 1000px) {
		.board,
		.first {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
