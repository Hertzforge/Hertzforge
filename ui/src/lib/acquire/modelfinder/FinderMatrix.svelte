<script lang="ts">
	/**
	 * Every gauge against every drive at once, as small magnitude plots on one frequency axis: a row
	 * to a gauge, a column to a drive, a line style to a level. Each point is the largest of the lines
	 * it stands for, so no peak is lost. Choosing a plot opens that pair full size.
	 */
	import { untrack } from 'svelte';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { hzTicks, matrixCells, matrixLevels } from './finderViews';
	import { shortLevel } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
		name: (channel: number) => string;
		onpick: (gauge: number, drive: number) => void;
	}
	let { finder, name, onpick }: Props = $props();

	const s = $derived(finder.now);
	/** The survey and the highest level tell the most apart; every level is a click away. */
	let all = $state(false);
	const measured = $derived(s?.surveys.length ? s.bursts.length + 1 : 0);
	const known = $derived(finder.frf && finder.frf.run_id === s?.run_id ? finder.frf.levels.map((l) => ({ level: l.level, level_db: l.level_db })) : []);
	const wanted = $derived(matrixLevels(known, all));
	const key = $derived(`${s?.run_id ?? ''} ${measured} ${wanted.join(' ')}`);
	$effect(() => {
		void key;
		untrack(() => {
			if (s?.run_id && wanted.length) void finder.loadMatrix(wanted);
		});
	});
	const m = $derived(finder.matrix && finder.matrix.run_id === s?.run_id ? finder.matrix : null);
	const grid = $derived(m ? matrixCells(m) : null);
	const e = (v: number) => (v === 0 ? '0' : v >= 0.01 && v < 1000 ? String(Number(v.toPrecision(2))) : v.toExponential(0));
</script>

<div class="top">
	<div class="aq-seg sm" role="radiogroup" aria-label="Levels drawn"><button role="radio" aria-checked={!all} onclick={() => (all = false)} data-testid="mf-pairs-two">Survey and Highest</button><button role="radio" aria-checked={all} onclick={() => (all = true)} data-testid="mf-pairs-all">Every Level</button></div>
	{#if grid}<span class="key" data-testid="mf-pairs-key">{#each grid.looks as l (l.level)}<span><svg width="30" height="8" aria-hidden="true"><path d="M0 4H30" stroke={l.look.color} stroke-width={l.look.marker ? 4 : 2} stroke-dasharray={l.look.dash.join(' ')} /></svg>Level {l.level}, {shortLevel(l.level_db)}{l.look.marker ? ' (thick)' : ''}</span>{/each}</span>{/if}
</div>
{#if m && grid}
	<div class="scroll">
		<div class="grid" data-testid="mf-pairs" data-gauges={m.gauges.length} data-drives={m.drives.length} data-levels={m.levels.length} style:--drives={m.drives.length}>
			<span></span>{#each m.drives as d (d)}<span class="head">From {name(d)}</span>{/each}
			{#each m.gauges as g, r (g.channel)}
				<span class="side"><strong>{name(g.channel)}</strong><span>{g.unit}</span><span class="num">{e(grid.rows[r].low)} to {e(grid.rows[r].high)}</span></span>
				{#each m.drives as d, c (d)}
					<button onclick={() => onpick(g.channel, d)} title="{name(g.channel)} from {name(d)}. Open it full size." aria-label="{name(g.channel)} from {name(d)}, open full size" data-testid="mf-pair">
						<svg viewBox="0 0 100 60" preserveAspectRatio="none" aria-hidden="true">
							{#each grid.ticks as t (t.hz)}<path class="line" d="M{t.x} 0V60" vector-effect="non-scaling-stroke" />{/each}
							{#each grid.rows[r].decades as y (y)}<path class="line" d="M0 {y}H100" vector-effect="non-scaling-stroke" />{/each}
							{#each grid.rows[r].cells[c] as path, k (k)}<path d={path} fill="none" stroke={grid.looks[k].look.color} stroke-width={grid.looks[k].look.marker ? 3.4 : 1.6} stroke-dasharray={grid.looks[k].look.dash.join(' ')} vector-effect="non-scaling-stroke" />{/each}
						</svg>
					</button>
				{/each}
			{/each}
			<span></span>{#each m.drives as d (d)}<span class="axis" aria-hidden="true">{#each hzTicks([m.frequency_hz[0], m.frequency_hz.at(-1) ?? 1]) as t (t)}<i style:left="{grid.ticks.find((x) => x.hz === t)?.x ?? 0}%">{t}</i>{/each}</span>{/each}
		</div>
	</div>
	<p class="aq-small aq-muted">Magnitude against frequency in Hz, both on log scales. The plots of one gauge share a scale. {m.lines_per_point > 1 ? `Each point is the largest of ${m.lines_per_point} lines. ` : ''}Choose a plot to open that pair full size.</p>
{:else}<p class="aq-small aq-muted">{finder.matrixError ?? (s?.state === 'finished' && !measured ? 'The run ended before its first survey was measured.' : 'The pairs are shown once the first survey ends.')}</p>{/if}

<style>
	.top,
	.key {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-1) var(--sp-3);
		align-items: center;
	}

	.top {
		margin-bottom: var(--sp-2);
	}

	.key {
		font-size: var(--text-xs);
	}

	.key span {
		display: inline-flex;
		gap: 6px;
		align-items: center;
	}

	.scroll {
		max-height: 460px;
		overflow: auto;
	}

	.grid {
		display: grid;
		grid-template-columns: 110px repeat(var(--drives), minmax(120px, 1fr));
		gap: 6px;
	}

	.head {
		font-size: var(--text-xs);
		color: var(--text-1);
	}

	.side {
		display: flex;
		flex-direction: column;
		justify-content: center;
		font-size: var(--text-xs);
		color: var(--text-1);
	}

	.side span {
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	button {
		display: block;
		height: 92px;
		padding: 0;
		cursor: pointer;
		background: var(--bg-plot);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-sm);
	}

	button:hover {
		border-color: var(--blue-2);
	}

	button svg {
		display: block;
		width: 100%;
		height: 100%;
	}

	.line {
		stroke: var(--line-1);
	}

	.axis {
		position: relative;
		height: 14px;
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.axis i {
		position: absolute;
		font-style: normal;
		transform: translateX(-50%);
	}
</style>
