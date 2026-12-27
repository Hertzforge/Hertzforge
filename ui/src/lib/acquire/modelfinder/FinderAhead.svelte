<script lang="ts">
	/**
	 * What each level is expected to take, from the second opening survey on: every drive's share of
	 * its ceiling, every shaker rating's, and where the drive is lowered and why. The numbers are the
	 * service's. A cause has a hatch of its own as well as a color, and the table names it.
	 */
	import type { FinderLowered } from '$lib/protocol/modelFinder';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { aheadRows, hzPlace, hzTicks } from './finderViews';
	import { LOWERED_WORDS, shortLevel } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
		name: (channel: number) => string;
	}
	let { finder, name }: Props = $props();

	const s = $derived(finder.now);
	const rows = $derived(s ? aheadRows(s) : []);
	const band = $derived<[number, number]>(s?.plan.grid.band_hz ?? [1, 10]);
	const causes = $derived((Object.keys(LOWERED_WORDS) as (keyof FinderLowered)[]).filter((k) => rows.some((r) => r.p.notches.some((n) => n.by === k))));
	const deepest = $derived(Math.max(1, ...rows.flatMap((r) => r.p.notches.map((n) => n.depth_db))));
	const NOW_WORDS = { playing: 'Playing now', next: 'Next to play', played: 'Played', not_reached: 'Not reached', to_come: 'To come', not_played: 'Not played' };
	const n3 = (v: number) => String(Number(v.toPrecision(3)));
	/** The level whose notches are listed: the one picked, else the highest. */
	let picked = $state<number | null>(null);
	const open = $derived(rows.find((r) => r.level_db === picked) ?? rows.at(-1) ?? null);
	const uid = $props.id();
</script>

{#snippet share(percent: number)}
	<span class="bar" aria-hidden="true"><i class:over={percent > 100} style:width="{Math.max(0, Math.min(100, percent))}%"></i></span><span class="num">{n3(percent)}%</span>
{/snippet}

{#if rows.length}
	<section class="aq-panel" aria-labelledby="mf-ahead-t" data-testid="mf-ahead" data-levels={rows.length}>
		<div class="aq-head wrap"><h2 id="mf-ahead-t">Predicted by Level</h2><span class="aq-sub">{s?.state === 'finished' ? 'As last worked out' : 'Worked out again after every burst'}</span></div>
		<div class="wide">
			<table class="aq-table">
				<thead><tr><th>Level</th><th>Drive, of Its Ceiling</th><th>Shaker, of Its Rating</th></tr></thead>
				<tbody>
					{#each rows as r (r.level_db)}
						<tr data-testid="mf-ahead-row" data-now={r.now}>
							<td><strong>{shortLevel(r.level_db)}</strong><br /><span class="aq-muted">{NOW_WORDS[r.now]}</span></td>
							<td>{#each r.p.drives as d (d.channel)}<span class="share"><span class="who">{name(d.channel)}</span>{@render share(d.ceiling_percent)}</span>{/each}</td>
							<td>{#each r.p.ratings as x, i (i)}<span class="share"><span class="who">{name(x.channel)}, {x.label}</span>{@render share(x.percent)}</span>{:else}<span class="aq-muted">No shaker record</span>{/each}</td>
						</tr>
						{#if r.p.refused.length}<tr><td colspan="3" data-testid="mf-ahead-refused"><strong>Would not be played.</strong> {r.p.refused.join(' ')}</td></tr>{/if}
					{/each}
				</tbody>
			</table>
		</div>

		<h3>Where the Drive Is Lowered</h3>
		{#if causes.length}
			<div class="key" data-testid="mf-notch-key">
				{#each causes as k (k)}<span><svg width="22" height="12" aria-hidden="true"><rect class="notch {k}" x="0.5" y="0.5" width="21" height="11" fill="url(#{uid}-{k})" /></svg>{LOWERED_WORDS[k]}</span>{/each}
			</div>
			<svg class="defs" width="0" height="0" aria-hidden="true">
				<defs>
					<pattern id="{uid}-response_limits" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect class="ground response_limits" width="5" height="5" /><path class="line response_limits" d="M0 0V5" /></pattern>
					<pattern id="{uid}-widened_dips" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(-45)"><rect class="ground widened_dips" width="5" height="5" /><path class="line widened_dips" d="M0 0V5" /></pattern>
					<pattern id="{uid}-neighbor_bound" width="5" height="5" patternUnits="userSpaceOnUse"><rect class="ground neighbor_bound" width="5" height="5" /><path class="line neighbor_bound" d="M0 0H5M0 0V5" /></pattern>
					<pattern id="{uid}-growth_cap" width="4" height="4" patternUnits="userSpaceOnUse"><rect class="ground growth_cap" width="4" height="4" /><path class="line growth_cap" d="M0 1H4" /></pattern>
				</defs>
			</svg>
			<div class="strips" data-testid="mf-notches">
				{#each rows as r (r.level_db)}
					<button class:on={r === open} aria-pressed={r === open} title="List this level's notches" onclick={() => (picked = r.level_db)}>{shortLevel(r.level_db)}</button>
					<div class="strip" role="img" aria-label="{shortLevel(r.level_db)}: {r.p.notches.length} {r.p.notches.length === 1 ? 'notch' : 'notches'}">
						{#each hzTicks(band) as t (t)}<i class="grid" style:left="{hzPlace(t, band)}%"></i>{/each}
						{#each r.p.notches as n, i (i)}
							{@const x = hzPlace(n.from_hz, band)}
							<svg class="mark" data-by={n.by} style:left="{x}%" style:width="max(6px, {hzPlace(n.to_hz, band) - x}%)" style:height="{Math.max(20, (100 * n.depth_db) / deepest)}%"><title>{LOWERED_WORDS[n.by]}, {n3(n.depth_db)} dB at {n3(n.hz)} Hz</title><rect class="notch {n.by}" width="100%" height="100%" fill="url(#{uid}-{n.by})" /></svg>
						{/each}
					</div>
				{/each}
				<span class="axis">{#each hzTicks(band) as t (t)}<i style:left="{hzPlace(t, band)}%">{t}</i>{/each}</span>
			</div>
			<p class="aq-small aq-muted unit">Frequency, Hz. A mark hangs as deep as the drive is lowered, {n3(deepest)} dB at the deepest.</p>
			{#if open}
				<div class="wide">
					<table class="aq-table" data-testid="mf-notch-list">
						<caption>Notches at {shortLevel(open.level_db)}</caption>
						<thead><tr><th class="num">At (Hz)</th><th class="num">From, To (Hz)</th><th class="num">Depth (dB)</th><th>Because Of</th></tr></thead>
						<tbody>{#each open.p.notches as n, i (i)}<tr><td class="num">{n3(n.hz)}</td><td class="num">{n3(n.from_hz)} to {n3(n.to_hz)}</td><td class="num">{n.depth_db.toFixed(1)}</td><td>{LOWERED_WORDS[n.by]}{n.channel === null ? '' : `, ${name(n.channel)}`}</td></tr>{:else}<tr><td colspan="4">The drive is not lowered by 1 dB or more at this level.</td></tr>{/each}</tbody>
					</table>
				</div>
			{/if}
		{:else}<p class="aq-small aq-muted">The drive is not lowered by 1 dB or more at any level.</p>{/if}
	</section>
{/if}

<style>
	.wrap {
		flex-wrap: wrap;
	}

	.wide {
		overflow-x: auto;
	}

	h3 {
		margin: var(--sp-3) 0 var(--sp-1);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	td {
		vertical-align: top;
	}

	.share {
		display: grid;
		grid-template-columns: minmax(40px, 1fr) auto;
		gap: 1px 6px;
		align-items: center;
		min-width: 110px;
		margin-bottom: 3px;
	}

	.who {
		grid-column: 1 / -1;
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.bar {
		display: block;
		height: 8px;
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

	.key {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-1) var(--sp-3);
		margin-bottom: var(--sp-2);
		font-size: var(--text-xs);
		color: var(--text-1);
	}

	.key span {
		display: inline-flex;
		gap: 6px;
		align-items: center;
	}

	.defs {
		position: absolute;
	}

	.strips {
		display: grid;
		grid-template-columns: 92px minmax(0, 1fr);
		gap: 6px var(--sp-2);
		align-items: center;
	}

	.strips button {
		padding: 2px 4px;
		font-size: var(--text-xs);
		color: var(--text-2);
		text-align: left;
		text-decoration: underline dotted;
		text-underline-offset: 3px;
		cursor: pointer;
		background: transparent;
		border: 1px solid transparent;
		border-radius: var(--radius-sm);
	}

	.strips button.on {
		font-weight: var(--weight-strong);
		color: var(--text-1);
		border-color: var(--line-3);
	}

	.strip {
		position: relative;
		height: 28px;
		overflow: hidden;
		background: var(--bg-plot);
		border-top: 1px solid var(--text-2);
	}

	.mark {
		position: absolute;
		top: 0;
	}

	.grid {
		position: absolute;
		top: 0;
		bottom: 0;
		border-left: 1px solid var(--line-2);
	}

	.notch {
		stroke-width: 1.2;
	}

	.ground {
		fill-opacity: 0.28;
	}

	.line {
		fill: none;
		stroke-width: 2.4;
	}

	/* the four tokens that stay furthest apart in both themes, also without red, green or blue */
	.response_limits {
		stroke: var(--series-reference);
	}

	/* never on .notch: a fill there would hide its hatch */
	.ground.response_limits {
		fill: var(--series-reference);
	}

	.widened_dips {
		stroke: var(--series-measured);
	}

	.ground.widened_dips {
		fill: var(--series-measured);
	}

	.neighbor_bound {
		stroke: var(--series-tolerance);
	}

	.ground.neighbor_bound {
		fill: var(--series-tolerance);
	}

	.growth_cap {
		stroke: var(--series-run-reference);
	}

	.ground.growth_cap {
		fill: var(--series-run-reference);
	}

	.ground.ground {
		stroke: none;
	}

	.axis {
		position: relative;
		grid-column: 2;
		height: 14px;
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.axis i {
		position: absolute;
		font-style: normal;
		transform: translateX(-50%);
	}

	.unit {
		margin: var(--sp-1) 0 var(--sp-2);
	}

	caption {
		padding-bottom: 4px;
		font-size: var(--text-xs);
		color: var(--text-2);
		text-align: left;
	}
</style>
