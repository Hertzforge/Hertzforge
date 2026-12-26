<script lang="ts">
	/**
	 * What the drives are playing now: the running response of one gauge against its limit, the stage
	 * the burst is at, how near a limit it has come, and what the model predicts of it. Between two
	 * bursts it has the same of the burst about to play. It is as of the service's last state.
	 */
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import { signed } from '$lib/model/modelWords';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { liveView } from './finderViews';
	import { nearestCut, overWords, playingNow } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
		/** A channel by its number and name. */
		name: (channel: number) => string;
	}
	let { finder, name }: Props = $props();

	const s = $derived(finder.now);
	const playing = $derived(s ? playingNow(s) : null);
	const live = $derived(finder.live && finder.live.run_id === s?.run_id && s.part !== 'noise' ? finder.live : null);
	const drawn = $derived(live ? liveView(live, name(live.gauge)) : null);
	const p = $derived(s?.playing ?? null);
	const said = $derived(p?.predicted ?? s?.next ?? null);
	const unit = (channel: number) => s?.plan.gauges.find((g) => g.channel === channel)?.unit ?? '';
	const n3 = (v: number) => String(Number(v.toPrecision(3)));
</script>

{#if s && playing}
	<section class="aq-panel" aria-labelledby="mf-now-t" data-testid="mf-now" data-part={s.part} data-what={live?.what ?? ''} data-frames={live?.frames ?? 0}>
		<div class="aq-head wrap">
			<h2 id="mf-now-t">Playing Now</h2>
			<label>Gauge <select class="field" value={finder.gauge?.channel} onchange={(e) => (finder.shown.gauge = Number(e.currentTarget.value))} data-testid="mf-now-gauge">{#each finder.gauges as g (g.channel)}<option value={g.channel}>{g.channel}, {g.label}</option>{/each}</select></label>
		</div>
		<p class="line" data-testid="mf-now-line"><strong>{playing.title}.</strong> {playing.line}</p>
		{#if p}
			<ol class="stages" aria-label="Stages of the burst, dB from its level">
				{#each p.stages_db as v, i (i)}<li class:past={i < p.stage} class:on={i === p.stage} aria-current={i === p.stage ? 'step' : undefined}>{v === 0 ? 'Full' : signed(v, Number.isInteger(v) ? 0 : 1)}</li>{/each}
			</ol>
			{#if p.held}<p class="line" data-testid="mf-now-held">Kept at this stage: {name(p.held.channel)} would read {overWords(p.held.over_db)} its limit at {p.held.hz.toFixed(0)} Hz.</p>{/if}
		{/if}
		{#if s.part !== 'noise'}
			{#if drawn}
				<div class="plot" data-testid="mf-live-plot"><SpectrumPane view={drawn.view} styles={drawn.styles} showTitle minHeight={190} wheelNeedsKey scaleToggle scaleOf="model_finder_live" /></div>
			{:else}<p class="line muted wait">The running response is shown once its first frame is measured.</p>{/if}
			{#if live?.worst}<p class="line" data-testid="mf-now-worst">Nearest to a limit now: {name(live.worst.channel)}, {overWords(live.worst.over_db)} at {live.worst.hz.toFixed(0)} Hz.</p>{/if}
			{#if p?.highest}<p class="line muted" data-testid="mf-now-nearest">{nearestCut(p.highest, name, true)}</p>{/if}
		{/if}
		{#if said}
			<div class="wide">
				<table class="aq-table" data-testid="mf-predicted">
					<caption>Predicted at its full level</caption>
					<thead><tr><th>Drive</th><th class="num">V rms</th><th class="num">Of Its Ceiling</th></tr></thead>
					<tbody>{#each said.drives as d (d.channel)}<tr><td>{name(d.channel)}</td><td class="num">{n3(d.rms_v)}</td><td class="num">{n3(d.ceiling_percent)}%</td></tr>{/each}</tbody>
				</table>
				<table class="aq-table">
					<caption>&nbsp;</caption>
					<thead><tr><th>Gauge</th><th class="num">Response (rms)</th></tr></thead>
					<tbody>{#each said.gauges as g (g.channel)}<tr><td>{name(g.channel)}</td><td class="num">{n3(g.rms)} {unit(g.channel)}</td></tr>{/each}</tbody>
				</table>
			</div>
			{#each said.ratings as r, i (i)}<p class="line muted">{name(r.channel)}, {r.label}: {n3(r.predicted)} of {n3(r.rating)} {r.unit} ({n3(r.percent)}%).</p>{/each}
			{#each said.refused as r, i (i)}<p class="line" role="alert">It will not be played: {r}</p>{/each}
		{/if}
	</section>
{/if}

<style>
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

	.line {
		margin: var(--sp-1) 0;
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	.muted {
		color: var(--text-2);
	}

	.plot,
	.wait {
		height: 260px;
	}

	.plot {
		display: flex;
		flex-direction: column;
	}

	.stages {
		display: flex;
		flex-wrap: wrap;
		gap: 4px;
		margin: var(--sp-1) 0;
		padding: 0;
		list-style: none;
	}

	/* the stage in hand by weight and frame, those past by a tick, never by color alone */
	.stages li {
		padding: 1px 8px;
		font-size: var(--text-xs);
		font-variant-numeric: tabular-nums;
		color: var(--text-2);
		border: 1px dashed var(--line-3);
		border-radius: var(--radius-sm);
	}

	.stages li.past {
		border-style: solid;
	}

	.stages li.past::before {
		content: '\2713\00a0';
	}

	.stages li.on {
		font-weight: var(--weight-strong);
		color: var(--text-1);
		border: 2px solid var(--blue-2);
	}

	.wide {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
		gap: var(--sp-3);
		align-items: start;
		margin-top: var(--sp-2);
		overflow-x: auto;
	}

	caption {
		padding-bottom: 4px;
		font-size: var(--text-xs);
		color: var(--text-2);
		text-align: left;
	}
</style>
