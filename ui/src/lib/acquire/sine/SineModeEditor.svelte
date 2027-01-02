<script lang="ts">
	/**
	 * What the test does with the frequency: a sweep across a band at a rate; a dwell at one frequency;
	 * or a step test that holds each step across a band. How many sweeps, which way, and how long a
	 * dwell lasts are the level schedule's alone. The frequency, its direction and the tone's
	 * phase are the control service's, never the control law's. The rate the station runs at is
	 * here too. Each kind keeps its own settings, so a change of kind loses nothing.
	 */
	import { formatNumber } from '$lib/viz/format';
	import Findings from '../Findings.svelte';
	import NumberField from '../NumberField.svelte';
	import SampleRateField from '$lib/acquire/SampleRateField.svelte';
	import type { SineStore } from './sineStore.svelte';
	import { startEdge } from './sineSetup';
	import { bandWords, testTimeWords } from './sineWords';

	interface Props {
		sine: SineStore;
	}
	let { sine }: Props = $props();

	const t = $derived(sine.setup.test);
	const acq = $derived(sine.setup.acquisition);
	const locked = $derived(sine.locked);
	const E = $derived(sine.fieldErrors);
	const W = $derived(sine.fieldWarnings);
	const errs = (k: string) => E[k] ?? [];
	const dry = $derived(sine.check && sine.checkedKey === sine.key ? sine.check.derived : null);
	/** The band's top in hertz, not as a fraction of a rate the person has to look up. */
	const toHelp = $derived.by(() => {
		const fs = dry?.grid.fs_hz ?? acq.fs_hz ?? 16384;
		return `At most ${formatNumber(0.45 * fs, 5)} Hz at the station rate of ${formatNumber(fs, 6)} Hz (0.45 of it).`;
	});
	const KINDS = [
		{ id: 'sweep' as const, label: 'Sweep', help: 'The frequency moves across the band at a rate. The level schedule sets how many sweeps, and which way.' },
		{ id: 'dwell' as const, label: 'Dwell', help: 'The tone holds one frequency. The level schedule sets how long.' },
		{ id: 'step' as const, label: 'Step', help: 'The tone holds each step across the band in turn.' }
	];
</script>

<div class="cols">
	<section class="aq-panel" aria-labelledby="nm-title" data-testid="sine-test">
		<div class="aq-head"><h2 id="nm-title">Test</h2><span class="aq-sub">What the frequency does.</span></div>
		<div class="sel">
			<span class="lbl" id="nm-kind-l">Kind</span>
			<div class="aq-seg" role="radiogroup" aria-labelledby="nm-kind-l">
				{#each KINDS as k (k.id)}
					<button type="button" role="radio" aria-checked={t.kind === k.id} disabled={locked} onclick={() => (t.kind = k.id)} data-testid="sine-kind-{k.id}">{k.label}</button>
				{/each}
			</div>
			<p class="help">{KINDS.find((k) => k.id === t.kind)?.help ?? ''}</p>
		</div>

		{#if t.kind === 'rstd'}
			<p class="aq-notice aq-small" data-testid="sine-rstd">This setup came with a resonance search, track and dwell, which this screen does not edit. It is sent as it came; choose a sweep, a dwell or a step to set the test here instead.</p>
		{:else if t.kind === 'dwell'}
			<div class="aq-fields spaced">
				<NumberField id="nm-df" label="Frequency" unit="Hz" step={10} min={0} bind:value={t.dwell.freq_hz} errors={errs('test.freq_hz')} warnings={W['test.band_hz.0'] ?? []} disabled={locked} testid="sine-dwell-hz" />
			</div>
		{:else}
			<div class="aq-fields spaced">
				<NumberField id="nm-lo" label="From" unit="Hz" step={10} min={0} value={t.band_hz[0]} onchange={(v) => (t.band_hz[0] = v ?? NaN)} errors={errs('test.band_hz.0')} warnings={W['test.band_hz.0'] ?? []} disabled={locked} testid="sine-band-lo" />
				<NumberField id="nm-hi" label="To" unit="Hz" step={100} min={0} value={t.band_hz[1]} onchange={(v) => (t.band_hz[1] = v ?? NaN)} errors={errs('test.band_hz.1')} disabled={locked} testid="sine-band-hi" help={toHelp} />
			</div>
			{#if t.kind === 'sweep'}
				{@const s = t.sweep}
				<div class="aq-group sep">
					<h3>Sweep</h3>
					<div class="aq-fields">
						<div class="sel wide">
							<span class="lbl" id="nm-law-l">Sweep type</span>
							<div class="aq-seg sm" role="radiogroup" aria-labelledby="nm-law-l">
								<button type="button" role="radio" aria-checked={s.law === 'log'} disabled={locked} onclick={() => (s.law = 'log')} data-testid="sine-rate-log">Logarithmic (oct/min)</button>
								<button type="button" role="radio" aria-checked={s.law === 'linear'} disabled={locked} onclick={() => (s.law = 'linear')} data-testid="sine-rate-linear">Linear (Hz/s)</button>
							</div>
						</div>
						{#if s.law === 'log'}
							<NumberField id="nm-oct" label="Sweep rate" unit="oct/min" step={0.5} min={0} bind:value={s.oct_per_min} errors={errs('test.rate')} warnings={W['control.tracking'] ?? []} disabled={locked} testid="sine-rate" />
						{:else}
							<NumberField id="nm-hzs" label="Sweep rate" unit="Hz/s" step={1} min={0} bind:value={s.hz_per_s} errors={errs('test.rate')} warnings={W['control.tracking'] ?? []} disabled={locked} testid="sine-rate" />
						{/if}
						<NumberField id="nm-start" label="Start at" unit="Hz" nullable={s.path === 'every_down' ? "The band's high edge" : "The band's low edge"} fallback={Number.isFinite(startEdge(sine.setup)) ? startEdge(sine.setup) : 20} step={10} min={0} bind:value={s.start_hz} errors={errs('test.start_hz')} disabled={locked} testid="sine-start" />
					</div>
				</div>
			{:else}
				{@const st = t.step}
				<div class="aq-group sep">
					<h3>Steps</h3>
					<div class="aq-fields">
						<NumberField id="nm-spo" label="Steps an octave" step={1} min={0} bind:value={st.steps_per_octave} errors={errs('test.steps_per_octave')} disabled={locked} testid="sine-steps-per-octave" />
						<div class="sel">
							<span class="lbl" id="nm-sp-l">Spacing</span>
							<div class="aq-seg sm" role="radiogroup" aria-labelledby="nm-sp-l">
								<button type="button" role="radio" aria-checked={st.spacing === 'log'} disabled={locked} onclick={() => (st.spacing = 'log')} data-testid="sine-spacing-log">Even in octaves</button>
								<button type="button" role="radio" aria-checked={st.spacing === 'linear'} disabled={locked} onclick={() => (st.spacing = 'linear')} data-testid="sine-spacing-linear">Even in hertz</button>
							</div>
						</div>
						<div class="sel wide">
							<span class="lbl" id="nm-sby-l">Each step holds</span>
							<div class="aq-seg sm" role="radiogroup" aria-labelledby="nm-sby-l">
								<button type="button" role="radio" aria-checked={st.by === 'computed'} disabled={locked} onclick={() => (st.by = 'computed')} data-testid="sine-step-computed">As long as it needs</button>
								<button type="button" role="radio" aria-checked={st.by === 'seconds'} disabled={locked} onclick={() => (st.by = 'seconds')} data-testid="sine-step-seconds">Seconds</button>
								<button type="button" role="radio" aria-checked={st.by === 'cycles'} disabled={locked} onclick={() => (st.by = 'cycles')} data-testid="sine-step-cycles">Cycles</button>
							</div>
						</div>
						{#if st.by === 'seconds'}
							<NumberField id="nm-ss" label="Seconds a step" unit="s" step={1} min={0} bind:value={st.seconds} errors={errs('test.dwell.seconds')} disabled={locked} testid="sine-step-seconds-n" />
						{:else if st.by === 'cycles'}
							<NumberField id="nm-sc" label="Cycles a step" step={100} min={0} bind:value={st.cycles} errors={errs('test.dwell.cycles')} disabled={locked} testid="sine-step-cycles-n" />
						{/if}
					</div>
				</div>
			{/if}
		{/if}
		<Findings items={[...errs('test'), ...errs('test.kind')].map((message) => ({ level: 'error' as const, message }))} testid="sine-test-findings" />
	</section>

	<section class="aq-panel" aria-labelledby="nm-rate" data-testid="sine-acquisition">
		<div class="aq-head"><h2 id="nm-rate">Station Rate</h2><span class="aq-sub">The samples a second the station runs at.</span></div>
		<div class="aq-fields">
			<SampleRateField id="nm-fs" label="Rate" unit="Hz" nullable="The usual rate, 16384 Hz" fallback={16384} step={1024} min={1000} max={204800} bind:value={acq.fs_hz} errors={errs('acquisition.fs_hz')} disabled={locked} testid="sine-fs" help="Asked of the station, 1000 to 204800 Hz; the run says the rate the station adopted." />
		</div>
		{#if dry}
			<dl class="facts" data-testid="sine-test-derived">
				<div><dt>Rate</dt><dd class="num">{formatNumber(dry.grid.fs_hz, 6)} Hz{dry.grid.actual ? '' : ', until the station arms'}</dd></div>
				<div><dt>Band</dt><dd class="num">{bandWords(dry.band_hz[0], dry.band_hz[1])}</dd></div>
				<div><dt>Test time</dt><dd class="num" data-testid="sine-test-s">{testTimeWords(dry.test_s, sine.setup.schedule.mode)}</dd></div>
				<div><dt>Identification</dt><dd class="num" data-testid="sine-identification-s">{formatNumber(dry.identification_s, 4)} s</dd></div>
			</dl>
			{#if dry.tracking.message}<p class="aq-notice aq-small" class:warn={dry.tracking.verdict === 'advisory' || dry.tracking.verdict === 'refused'} data-testid="sine-tracking">{dry.tracking.message}</p>{/if}
		{:else if sine.checking}
			<p class="aq-muted aq-small">Checking the setup.</p>
		{/if}
	</section>
</div>

<style>
	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1.5fr) minmax(0, 1fr);
		gap: var(--sp-3);
		align-items: start;
	}

	.sel {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.sel.wide {
		grid-column: 1 / -1;
	}

	.lbl {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.help {
		margin: 2px 0 0;
		font-size: var(--text-xs);
		color: var(--text-3);
	}

	.spaced {
		margin-top: var(--sp-3);
	}

	.facts {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: var(--sp-2) var(--sp-3);
		margin: var(--sp-3) 0 var(--sp-2);
	}

	.facts dt {
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	.facts dd {
		margin: 0;
		font-size: var(--text-sm);
	}

	@container workspace (max-width: 1156px) {
		.cols {
			grid-template-columns: minmax(0, 1fr);
		}
	}
	/* A group after fields or a table is set off as one after another group is. */
	.sep {
		margin-top: var(--sp-5);
		padding-top: var(--sp-4);
		border-top: 1px solid var(--line-1);
	}
</style>
