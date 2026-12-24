<script lang="ts">
	/**
	 * The climb, on one fixed screen with Stop and Abort always on top. Left: the frequency response
	 * at every level over each other, and one finished burst against its prediction. Right: the steps
	 * with each verdict by word and shape, how far each gauge stays under its limit, what the article
	 * has seen, the resonances and the protections. A hold or the end comes first. The service sends
	 * a burst's numbers when it ends, so the one playing is shown as playing and nothing more.
	 */
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import { timeWords } from '$lib/model/modelWords';
	import MimoModelMark from '../mimo/MimoModelMark.svelte';
	import RunBar from '../RunBar.svelte';
	import RunRecordLine from '../RunRecordLine.svelte';
	import type { RunOpen } from '../runOpen.svelte';
	import { db } from '../words';
	import FinderEndCard from './FinderEndCard.svelte';
	import FinderHere from './FinderHere.svelte';
	import FinderHoldCard from './FinderHoldCard.svelte';
	import FinderProtections from './FinderProtections.svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { burstView, FRF_SHOWN, frfView, type FrfShown } from './finderViews';
	import { BURST_KIND_WORDS, BURST_OUTCOME_WORDS, budgetWords, FINDER_PART_WORDS, playingNow, shortLevel, verdictMark } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
		abortKeys: string;
		opener: RunOpen;
		modelOpener: RunOpen;
	}
	let { finder, abortKeys, opener, modelOpener }: Props = $props();

	const s = $derived(finder.now);
	const plan = $derived(s?.plan ?? null);
	const burst = $derived(finder.burst);
	const playing = $derived(s ? playingNow(s) : null);
	const name = (channel: number) => {
		const g = plan?.gauges.find((x) => x.channel === channel) ?? plan?.drives.find((x) => x.channel === channel);
		return g?.label ? `${channel}, ${g.label}` : `Channel ${channel}`;
	};

	let what = $state<FrfShown>('magnitude');
	const frf = $derived(finder.frf && finder.frf.run_id === s?.run_id ? frfView(finder.frf, what) : null);
	const spectra = $derived(finder.spectra && finder.spectra.run_id === s?.run_id && finder.spectra.burst === burst?.n ? finder.spectra : null);
	const drawn = $derived(spectra ? burstView(spectra, name(spectra.gauge)) : null);

	/** Planned levels the climb has not come to: those over the last level reached. */
	const next = $derived(s?.progress.next_db ?? null);
	const later = $derived(plan && s && s.state !== 'finished' && next !== null ? plan.rows.filter((r) => r.part === 'level' && (r.level_db ?? 0) >= next) : []);
	const surveyed = (part: string) => s?.surveys.find((x) => x.part === part);
	/** The latest finished burst that left a level: what the headroom shown is of. */
	const measured = $derived(s?.bursts.findLast((b) => b.headroom.length > 0) ?? null);
	const share = (part: number, whole: number) => `${Math.max(0, Math.min(100, (100 * part) / whole))}%`;
	const fixed = (v: number | null | undefined, n = 3) => (v === null || v === undefined ? '-' : String(Number(v.toPrecision(n))));
	const LOWERED = [
		['response_limits', 'the response limits'],
		['widened_dips', 'widened dips'],
		['neighbor_bound', 'neighboring lines'],
		['growth_cap', 'the growth cap']
	] as const;
</script>

{#snippet nums()}
	<div><dt>Part</dt><dd data-testid="run-part">{s?.part ? FINDER_PART_WORDS[s.part] : '-'}</dd></div>
	<div><dt>Levels</dt><dd class="num" data-testid="run-levels">{s ? `${s.progress.levels_done} of ${s.progress.levels_planned}` : '-'}</dd></div>
	<div><dt>Driven</dt><dd class="num" data-testid="run-driven">{s ? timeWords(s.progress.driven_s) : '-'}</dd></div>
	<div><dt>Left</dt><dd class="num" data-testid="run-left">{s ? timeWords(s.progress.left_s) : '-'}</dd></div>
{/snippet}

<div class="climb" data-testid="mf-run" data-state={s?.state ?? 'none'} data-part={s?.part ?? ''}>
	<RunBar acq={finder} onoverride={() => {}} {abortKeys} {nums} />
	<div class="scroll">
		<FinderHere {finder} />
		<FinderHoldCard {finder} />
		<FinderEndCard {finder} {opener} {modelOpener} />
		{#if !s}
			<p class="say">No setup is applied. The climb is shown here once a run starts.</p>
		{:else}
			<div class="cols">
				<div class="col">
					<section class="aq-panel" aria-labelledby="mf-frf-t">
						<div class="aq-head wrap">
							<h2 id="mf-frf-t">Frequency Response by Level</h2>
							<label>Gauge <select class="field" value={finder.gauge?.channel} onchange={(e) => (finder.shown.gauge = Number(e.currentTarget.value))} data-testid="mf-gauge">{#each finder.gauges as g (g.channel)}<option value={g.channel}>{g.channel}, {g.label}</option>{/each}</select></label>
							<label>Drive <select class="field" value={finder.drive?.channel} onchange={(e) => (finder.shown.drive = Number(e.currentTarget.value))} data-testid="mf-drive">{#each plan?.drives ?? [] as d (d.channel)}<option value={d.channel}>{d.channel}, {d.label}</option>{/each}</select></label>
							<div class="aq-seg sm" role="radiogroup" aria-label="What is drawn">{#each FRF_SHOWN as x (x.id)}<button role="radio" aria-checked={what === x.id} onclick={() => (what = x.id)} data-testid="mf-frf-{x.id}">{x.label}</button>{/each}</div>
						</div>
						{#if frf}
							<div class="plot" data-testid="mf-frf" data-levels={finder.frf?.levels.length}><SpectrumPane view={frf.view} styles={frf.styles} showTitle={false} minHeight={190} scaleToggle scaleOf="model_finder_frf" /></div>
							{#if what === 'singular'}<p class="aq-small aq-muted">The response from all drives to all controls, one line to a drive direction.</p>{/if}
						{:else}<p class="say">{finder.frfError ?? 'The response is shown once the first survey ends.'}</p>{/if}
					</section>

					<section class="aq-panel" aria-labelledby="mf-burst-t" data-testid="mf-burst" data-burst={burst?.n ?? ''}>
						<div class="aq-head wrap">
							<h2 id="mf-burst-t">Burst Against Its Prediction</h2>
							{#if burst}<label>Burst <select class="field" value={finder.shown.burst ?? 'latest'} onchange={(e) => (finder.shown.burst = e.currentTarget.value === 'latest' ? null : Number(e.currentTarget.value))} data-testid="mf-burst-pick"><option value="latest">Latest</option>{#each s.bursts as b (b.n)}<option value={b.n}>{b.n}, {shortLevel(b.asked_db)}</option>{/each}</select></label>{/if}
						</div>
						{#if playing && s.part === 'climb'}<p class="playing" data-testid="mf-burst-playing">{playing.title}. {playing.line}</p>{/if}
						{#if burst}
							{#if drawn}
								<div class="plot" data-testid="mf-burst-plot"><SpectrumPane view={drawn.view} styles={drawn.styles} showTitle minHeight={190} scaleToggle scaleOf="model_finder_burst" /></div>
							{:else if finder.spectraError}<p class="say" role="alert">{finder.spectraError}</p>{/if}
							<div class="wide">
								<table class="aq-table" data-testid="mf-controls">
									<thead><tr><th>Control</th><th class="num">Asked (rms)</th><th class="num">Predicted</th><th class="num">Measured</th><th class="num">In Band</th><th class="num">Largest Line</th></tr></thead>
									<tbody>{#each burst.controls as c (c.channel)}<tr><td>{name(c.channel)}</td><td class="num">{fixed(c.asked_rms)}</td><td class="num">{fixed(c.predicted_rms)}</td><td class="num">{fixed(c.measured_rms)}</td><td class="num">{db(c.error_rms_db)}</td><td class="num">{c.largest_error_db === null ? '-' : `${db(c.largest_error_db)} at ${fixed(c.largest_error_hz, 4)} Hz`}</td></tr>{/each}</tbody>
								</table>
							</div>
							<div class="wide">
								<table class="aq-table next" data-testid="mf-drives">
									<thead><tr><th>Drive</th><th class="num">V rms</th><th class="num">Of Its Ceiling</th></tr></thead>
									<tbody>{#each burst.drives as d (d.channel)}<tr><td>{name(d.channel)}</td><td class="num">{fixed(d.rms_v)}</td><td class="num">{fixed(d.ceiling_percent)}%</td></tr>{/each}</tbody>
								</table>
							</div>
							{#if LOWERED.some(([k]) => burst.lowered_lines[k] > 0)}<p class="aq-small next">The drive was lowered: {LOWERED.filter(([k]) => burst.lowered_lines[k] > 0).map(([k, w]) => `${burst.lowered_lines[k]} ${burst.lowered_lines[k] === 1 ? 'line' : 'lines'} for ${w}`).join(', ')}.</p>{/if}
						{:else}<p class="say">No burst has ended yet.</p>{/if}
					</section>
				</div>

				<div class="col">
					<section class="aq-panel" aria-labelledby="mf-steps-t">
						<div class="aq-head"><h2 id="mf-steps-t">Steps</h2></div>
						<ol data-testid="mf-steps">
							{#each ['opening_survey_1', 'opening_survey_2'] as const as part (part)}
								<li class:later={!surveyed(part)}><span class="lev">{FINDER_PART_WORDS[part]}</span>{#if surveyed(part)}<span class="said">{part === 'opening_survey_2' && s.repeat ? `The two differ by ${fixed(s.repeat.reading)}% (${fixed(s.repeat.noise)}% from averaging alone).` : `${timeWords(surveyed(part)?.time_s ?? 0)} driven.`}</span>{:else if s.part === part && playing}<span class="now" data-testid="mf-playing">{playing.line}</span>{:else}<span class="said">Not yet</span>{/if}</li>
							{/each}
							{#each s.bursts as b (b.n)}
								{@const v = verdictMark(b)}
								<li data-testid="mf-step-{b.n}" data-verdict={b.verdict?.what ?? 'not_judged'} data-outcome={b.outcome.what}>
									<button class="lev" title="Show this burst" onclick={() => (finder.shown.burst = b.n)}>{b.n}. {shortLevel(b.asked_db)}</button>
									<span class="marks"><MimoModelMark mark={v.mark} word={v.word} />{#if BURST_KIND_WORDS[b.kind]}<span class="tag">{BURST_KIND_WORDS[b.kind]}</span>{/if}{#if b.outcome.what !== 'completed'}<span class="tag">{BURST_OUTCOME_WORDS[b.outcome.what]}</span>{/if}</span>
									{#if b.outcome.what !== 'completed'}<span class="said">{b.outcome.message}</span>{/if}
									{#if b.verdict && b.verdict.what !== 'as_predicted'}<span class="said">{b.verdict.message}{#each b.verdict.reasons as r, i (i)}{' '}{r}{/each}</span>{/if}
								</li>
							{/each}
							{#if playing && s.part === 'climb'}<li class="on" data-testid="mf-playing"><span class="lev">{playing.title}</span><span class="now">{playing.line}</span></li>{/if}
							{#each later as r, i (i)}{#if !(playing && s.part === 'climb' && i === 0 && !s.bursts.at(-1)?.verdict?.half_step)}<li class="later"><span class="lev">{shortLevel(r.level_db)}</span><span class="said">Planned, {timeWords(r.time_s)}</span></li>{/if}{/each}
							<li class:later={!surveyed('closing_survey')}><span class="lev">{FINDER_PART_WORDS.closing_survey}</span>{#if s.closing}<span class="said">{s.closing.label}</span>{:else if s.part === 'closing_survey' && playing}<span class="now" data-testid="mf-playing">{playing.line}</span>{:else}<span class="said">{s.state === 'finished' ? 'Not played' : 'Not yet'}</span>{/if}</li>
						</ol>
					</section>

					<section class="aq-panel" aria-labelledby="mf-room-t">
						<div class="aq-head wrap"><h2 id="mf-room-t">Response Against the Limits</h2>{#if measured}<span class="aq-sub">Burst {measured.n}, the last one measured</span>{/if}</div>
						{#if measured}
							<ul class="room" data-testid="mf-headroom">
								{#each measured.headroom as h (h.channel)}
									{@const over = h.headroom_db < 0}
									<li><span>{name(h.channel)}</span><span class="bar" aria-hidden="true"><i class:over style:width={share(20 - h.headroom_db, 20)}></i></span><span class="num">{over ? `${(-h.headroom_db).toFixed(1)} dB over` : `${h.headroom_db.toFixed(1)} dB under`} at {fixed(h.hz, 4)} Hz</span></li>
								{/each}
							</ul>
							<p class="aq-small aq-muted">Each gauge's worst line against its full-level limit. A full bar is at the limit, an empty one 20 dB under.</p>
						{:else}<p class="say">Shown once a burst ends.</p>{/if}
					</section>

					<section class="aq-panel" aria-labelledby="mf-seen-t">
						<div class="aq-head"><h2 id="mf-seen-t">What the Article Has Seen</h2></div>
						<dl class="seen">
							<div><dt>Time driven</dt><dd class="num" data-testid="mf-driven">{timeWords(s.exposure.driven_s)}</dd></div>
							<div><dt>At the ceiling</dt><dd class="num" data-testid="mf-exposure">{budgetWords(s.exposure)}</dd></div>
							{#each s.exposure.highest as h (h.channel)}<div><dt>Highest, {name(h.channel)}</dt><dd class="num">{fixed(h.rms)} {plan?.gauges.find((g) => g.channel === h.channel)?.unit ?? ''} rms</dd></div>{/each}
						</dl>
						{#if s.exposure.budget_s}<div class="bar budget" role="meter" aria-label="Exposure budget spent" aria-valuemin="0" aria-valuemax={s.exposure.budget_s} aria-valuenow={s.exposure.ceiling_s}><i style:width={share(s.exposure.ceiling_s, s.exposure.budget_s)}></i></div>{/if}
					</section>

					{#if s.resonances.length}
						<section class="aq-panel" aria-labelledby="mf-res-t">
							<div class="aq-head"><h2 id="mf-res-t">Resonances</h2></div>
							<div class="wide">
								<table class="aq-table" data-testid="mf-resonances">
									<thead><tr><th class="num">Survey (Hz)</th><th class="num">Now (Hz)</th><th class="num">Change</th><th class="num">Damping (%)</th><th>At</th></tr></thead>
									<tbody>{#each s.resonances as r (r.mode)}<tr><td class="num">{fixed(r.survey_hz, 4)}</td><td class="num">{fixed(r.hz, 4)}</td><td class="num">{r.change_percent > 0 ? '+' : ''}{r.change_percent.toFixed(2)}%</td><td class="num">{fixed(r.survey_damping_percent)} to {fixed(r.damping_percent)}</td><td>{shortLevel(r.level_db)}</td></tr>{/each}</tbody>
								</table>
							</div>
						</section>
					{/if}

					<section class="aq-panel" aria-labelledby="mf-rprot-t"><div class="aq-head"><h2 id="mf-rprot-t">Protections</h2></div><FinderProtections {finder} />
						<p class="aq-small next">Ceiling: {s.ceiling.percent}% of the highest test{s.ceiling.changed ? `, set by ${s.ceiling.changed.by}: ${s.ceiling.changed.reason}` : ''}.</p>
					</section>
					{#if finder.record && s.state !== 'finished'}<section class="aq-panel"><RunRecordLine record={finder.record} ended={false} /></section>{/if}
					{#if finder.log.length}
						<details class="aq-panel" data-testid="mf-log"><summary>Log</summary><ol class="log">{#each [...finder.log].reverse() as e (e.seq)}<li><span class="mono">{new Date(e.at_unix * 1000).toLocaleTimeString()}</span> {e.text}</li>{/each}</ol></details>
					{/if}
				</div>
			</div>
		{/if}
	</div>
</div>

<style>
	.next { margin-top: 10px; }
	.climb {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		height: 100%;
		min-height: 0;
	}

	/* The run bar stays: only what is under it scrolls, so Stop is always in reach. */
	.scroll {
		display: flex;
		flex: 1;
		flex-direction: column;
		gap: var(--sp-2);
		min-height: 0;
		overflow-y: auto;
		padding: 0 var(--sp-2) var(--sp-3) 0;
	}

	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1.5fr) minmax(320px, 1fr);
		gap: var(--sp-2);
		align-items: start;
	}

	.col {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		min-width: 0;
	}

	.wrap {
		flex-wrap: wrap;
	}

	label {
		display: inline-flex;
		gap: 6px;
		align-items: center;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.plot {
		display: flex;
		flex-direction: column;
		height: 290px;
	}

	.say {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	.playing,
	.now {
		margin: 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.playing {
		margin-bottom: var(--sp-2);
		padding: var(--sp-1) var(--sp-2);
		border: 1px dashed var(--line-3);
		border-radius: var(--radius-sm);
	}

	.wide {
		overflow-x: auto;
	}

	ol,
	ul {
		margin: 0;
		padding: 0;
		list-style: none;
	}

	li {
		padding: 6px 0;
		font-size: var(--text-sm);
	}

	li + li {
		border-top: 1px solid var(--line-1);
	}

	ol:not(.log) > li {
		display: grid;
		grid-template-columns: 150px minmax(0, 1fr);
		gap: 2px var(--sp-2);
		align-items: center;
	}

	li.on {
		padding-left: 6px;
		border-left: 4px solid var(--blue-2);
	}

	li.later .lev,
	.said {
		color: var(--text-2);
	}

	.said {
		grid-column: 2;
		font-size: var(--text-xs);
	}

	.lev {
		padding: 0;
		font-size: var(--text-sm);
		font-weight: var(--weight-medium);
		color: var(--text-1);
		text-align: left;
		background: transparent;
		border: 0;
	}

	button.lev {
		text-decoration: underline dotted;
		text-underline-offset: 3px;
		cursor: pointer;
	}

	.marks {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
	}

	.tag {
		padding: 1px 6px;
		font-size: var(--text-2xs);
		color: var(--text-1);
		border: 1px solid var(--line-3);
		border-radius: var(--radius-sm);
	}

	.room li {
		display: grid;
		grid-template-columns: minmax(90px, 1fr) minmax(60px, 1fr) auto;
		gap: var(--sp-2);
		align-items: center;
	}

	.bar {
		display: block;
		height: 10px;
		overflow: hidden;
		background: var(--bg-3);
		border: 1px solid var(--line-3);
		border-radius: 3px;
	}

	.bar i {
		display: block;
		height: 100%;
		background: var(--blue-2);
	}

	.bar i.over {
		background: repeating-linear-gradient(45deg, var(--amber-1) 0 4px, var(--bg-1) 4px 7px);
	}

	.budget {
		margin-top: var(--sp-2);
	}

	.seen {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
		gap: var(--sp-2);
		margin: 0;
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

	.log li {
		padding: 3px 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	@media (max-width: 1100px) {
		.cols {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
