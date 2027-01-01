<script lang="ts">
	/**
	 * A specification matrix, a row and a column per control channel: each channel's level on the
	 * diagonal, the coherence of each pair above it (0 to 1), and their phase below it (-180 to 180
	 * degrees). The axes are on the outer cells alone. A cell pressed, or Enter on it, opens it large, a
	 * pair's coherence and phase together;
	 * the arrow keys go from cell to cell. Channels in several units have a scale for each unit, listed
	 * above the grid with who is on it, its ends in each level's cell. With more channels than curves can be read for, each pair's
	 * coherence averaged over a band, the whole unless one is typed, is a number over one of five patterns, and the rest sketches.
	 * Where the pane has no room for every column it says which it shows and turns to the others.
	 */
	import { tick } from 'svelte';
	import {
		bandAverage, bandOf, cellValues, COHERENCE_RANGE, columnsFrom, curvesFit, frequencyTicks, largeView, levelScales, levelText, levelTicks, matrixLayout, ONE_CURVE, PHASE_COHERENCE, PHASE_RANGE, place, quantityAt, shortName, step, stepOf, STEPS, wrapped, type SpecMatrix, columnsSaid } from './specMatrix';
	import { formatTick } from './format';
	import Icon from '$lib/shell/Icon.svelte';
	import { escapeRestores } from '$lib/shell/enlarge';
	import SpectrumPane from './SpectrumPane.svelte';

	interface Props {
		matrix: SpecMatrix;
		/** The width drawn at before the pane is measured. */
		width?: number;
	}
	let { matrix, width = $bindable(0) }: Props = $props();

	const uid = $props.id();
	let summary = $state(false);
	let [bandFrom, bandTo] = $state(['', '']);
	let at = $state({ r: 0, c: 0 });
	let open = $state<{ r: number; c: number } | null>(null);
	let grid = $state<HTMLElement | null>(null);
	let turned = $state(0);

	const names = $derived(matrix.names);
	const n = $derived(names.length);
	const fits = $derived(curvesFit(names, width));
	const lay = $derived(matrixLayout(names, width, summary));
	const scales = $derived(levelScales(matrix));
	/** The scale the level of channel `k` is drawn on. */
	const scaleOf = (k: number) => scales.find((each) => each.unit === matrix.units[k]) ?? scales[0];
	const span = $derived<[number, number]>([matrix.x[0], matrix.x[matrix.x.length - 1]]);
	/** The band the coherences are averaged over, the whole of it unless one is typed. */
	const asked = $derived(bandOf(matrix, bandFrom, bandTo));
	const band = $derived('band' in asked ? asked.band : span);
	const bandWords = $derived(`${formatTick(band[0])} to ${formatTick(band[1])} Hz`);
	const xTicks = $derived(frequencyTicks(span, matrix.log, lay.cell.w));
	const levels = $derived(levelTicks(scaleOf(0).range, lay.cell.h));
	/** The first column drawn: the pane may have been widened since it was turned. */
	const from = $derived(Math.min(turned, n - lay.columns));
	const to = $derived(from + lay.columns);
	const left = (c: number) => lay.left + (c - from) * (lay.cell.w + lay.gap);
	const top = (r: number) => lay.top + r * (lay.cell.h + lay.gap);

	const cells = $derived(
		names.flatMap((row, r) =>
			names.map((column, c) => {
				const kind = quantityAt(r, c);
				const values = cellValues(matrix, r, c);
				const range = kind === 'level' ? scaleOf(r).range : kind === 'coherence' ? COHERENCE_RANGE : PHASE_RANGE;
				const X = (f: number) => (place(f, span, matrix.log) * lay.cell.w).toFixed(1);
				const Y = (v: number) => ((1 - Math.min(1, Math.max(0, place(v, range, kind === 'level')))) * lay.cell.h).toFixed(1);
				const { runs, wraps } = kind === 'phase' ? wrapped(matrix.x, values) : { runs: runsOf(values), wraps: [] };
				const path = runs.map((run) => 'M' + run.map(([f, v]) => `${X(f)} ${Y(v)}`).join('L')).join('');
				const average = kind === 'coherence' ? bandAverage(matrix, r, c, band) : null;
				const words = kind === 'level' ? `Level of ${row}${scales.length > 1 && matrix.units[r] ? `, in ${matrix.units[r]}` : ''}` : kind === 'coherence' ? `Coherence of ${row} and ${column}${average === null ? '' : `, ${average.toFixed(2)} averaged over ${bandWords}`}` : `Phase of ${column} relative to ${row}`;
				return { r, c, kind, path, wraps: wraps.map((w) => ({ x: Number(X(w.x)), up: w.up })), average, words };
			})
		)
	);

	const shown = $derived(cells.filter((cell) => cell.c >= from && cell.c < to));

	function runsOf(values: Float64Array): [number, number][][] {
		const runs: [number, number][][] = [[]];
		values.forEach((v, k) => (Number.isFinite(v) ? runs.at(-1)!.push([matrix.x[k], v]) : runs.push([])));
		return runs.filter((run) => run.length);
	}

	function turn(by: number) {
		turned = Math.max(0, Math.min(n - lay.columns, from + by));
		// the grid keeps one stop of the Tab key among the columns shown
		at = { r: at.r, c: Math.min(turned + lay.columns - 1, Math.max(turned, at.c)) };
	}
	async function focusCell(cell: { r: number; c: number }) {
		at = cell;
		turned = columnsFrom(from, lay.columns, n, cell.c);
		await tick();
		grid?.querySelector<HTMLElement>(`[data-cell="${cell.r}-${cell.c}"]`)?.focus();
	}
	function onKey(e: KeyboardEvent, r: number, c: number) {
		const next = step(e.key, r, c, n);
		if (!next) return;
		e.preventDefault();
		void focusCell(next);
	}
	function close() {
		const was = open;
		open = null;
		if (was) void focusCell(was);
	}
</script>

<div class="matrix" data-testid="spec-matrix" bind:clientWidth={width}>
	{#if open}
		{@const pair = open.r !== open.c}
		{@const [low, high] = [Math.min(open.r, open.c), Math.max(open.r, open.c)]}
		{@const views = pair ? [largeView(matrix, low, high), largeView(matrix, high, low)] : [largeView(matrix, open.r, open.c)]}
		<!-- svelte-ignore a11y_no_static_element_interactions -->
		<div class="large" data-testid="matrix-large" use:escapeRestores={{ on: true, restore: close }}>
			<!-- svelte-ignore a11y_autofocus -->
			<button class="btn ghost icon sm" autofocus data-testid="matrix-back" aria-label="Restore the Matrix" title="Restore (Esc)" onclick={close}><Icon name="restore" size={13} /></button>
			<!-- a pair's phase is read only where its coherence is high, so the two are drawn one over the other -->
			{#each views as view, i (i)}
				<div class="pane" class:half={pair}><SpectrumPane {view} legend="off" styles={view.series.map(() => ONE_CURVE)} yFixed={pair ? (i ? PHASE_RANGE : COHERENCE_RANGE) : null} minHeight={pair ? 220 : 300} /></div>
			{/each}
			{#if pair}<p class="caption">Where the phase is positive, {names[low]} leads {names[high]}. The curve breaks where the phase passes 180° and comes in again at the other edge. It is not drawn where the coherence is under {PHASE_COHERENCE}: there it is noise.</p>{/if}
		</div>
	{:else if width}
		{#if fits}
			<div class="choice" role="group" aria-label="What the cells show">
				<button class="btn sm" aria-pressed={!summary} onclick={() => (summary = false)}>Curves</button>
				<button class="btn sm" aria-pressed={summary} data-testid="matrix-summary" onclick={() => (summary = true)}>Band averages</button>
			</div>
		{/if}
		{#if lay.columns < n}
			<div class="choice" data-testid="matrix-more">
				<span role="status">{columnsSaid(from, to - from, n)}</span>
				<button class="btn sm" disabled={!from} data-testid="matrix-earlier" onclick={() => turn(-lay.columns)}>Earlier columns</button>
				<button class="btn sm" disabled={to >= n} data-testid="matrix-later" onclick={() => turn(lay.columns)}>Later columns</button>
			</div>
		{/if}
		{#if !lay.curves}
			<div class="band" role="group" aria-label="Band the coherence is averaged over">
				<label>Average from <input class="field" inputmode="decimal" data-testid="matrix-band-from" placeholder={formatTick(span[0])} bind:value={bandFrom} /></label>
				<label>to <input class="field" inputmode="decimal" data-testid="matrix-band-to" placeholder={formatTick(span[1])} bind:value={bandTo} /> Hz</label>
				{#if bandFrom || bandTo}<button class="btn sm" onclick={() => ([bandFrom, bandTo] = ['', ''])}>Whole Band</button>{/if}
				{#if 'why' in asked}<span role="alert">{asked.why}</span>{/if}
			</div>
			<ul class="key" aria-label="Coherence averaged over the band" data-testid="matrix-key">
				<li>Coherence, {bandWords}:</li>
				{#each STEPS as words, k (k)}
					<li><svg width="26" height="14" aria-hidden="true"><rect class="cell" x="0.5" y="0.5" width="25" height="13" />{#if k}<rect width="26" height="14" fill="url(#{uid}-{k})" />{/if}</svg>{words}</li>
				{/each}
			</ul>
		{/if}
		{#if scales.length > 1}
			<ul class="key" aria-label="The scale of each unit" data-testid="matrix-scales">
				<li>Levels, a scale for each unit:</li>
				{#each scales as each, i (i)}<li>{each.unit ?? 'No unit'}, {levelText(each.range[0])} to {levelText(each.range[1])}: {each.names.join(', ')}</li>{/each}
			</ul>
		{/if}
		<div class="scroller">
			<div class="grid" class:numbers={!lay.curves} class:small={lay.cell.w < 34} bind:this={grid} role="group" aria-label="{n} control channels by {n}. The arrow keys go from cell to cell; Enter opens one large" style:width="{lay.width}px" style:height="{lay.height}px">
				<!-- the names over the columns, which stay while the rows scroll under them -->
				<svg class="heads" width={lay.width} height={lay.top} style:margin-bottom="-{lay.top}px" aria-hidden="true">
					{#each names as name, k (k)}
						{#if k >= from && k < to}
							<text class="name" data-testid="matrix-column" transform="translate({left(k) + lay.cell.w / 2 + (lay.upright ? 4 : 0)} {lay.upright ? lay.top - 6 : 14}){lay.upright ? ' rotate(-90)' : ''}" text-anchor={lay.upright ? 'start' : 'middle'}>{shortName(name, lay.chars.column)}<title>{name}</title></text>
						{/if}
					{/each}
				</svg>
				<svg width={lay.width} height={lay.height} aria-hidden="true">
					<defs>
						<pattern id="{uid}-1" width="8" height="8" patternUnits="userSpaceOnUse"><circle class="fill" cx="2" cy="2" r="1" /></pattern>
						<pattern id="{uid}-2" width="8" height="8" patternUnits="userSpaceOnUse"><path class="ink" d="M-2 2L2 -2M0 8L8 0M6 10L10 6" /></pattern>
						<pattern id="{uid}-3" width="4" height="4" patternUnits="userSpaceOnUse"><path class="ink" d="M-1 1L1 -1M0 4L4 0M3 5L5 3" /></pattern>
						<pattern id="{uid}-4" width="4" height="4" patternUnits="userSpaceOnUse"><path class="ink" d="M0 0L4 4M0 4L4 0" /></pattern>
					</defs>
					{#each names as name, k (k)}
						<text class="name" data-testid="matrix-row" x="0" y={top(k) + lay.cell.h / 2 + 4}>{shortName(name, lay.chars.row)}<title>{name}</title></text>
					{/each}
					{#each shown as cell (`${cell.r}-${cell.c}`)}
						<g transform="translate({left(cell.c)} {top(cell.r)})">
							<rect class="cell {cell.kind}" width={lay.cell.w} height={lay.cell.h} />
							{#if !lay.curves && cell.kind === 'coherence'}
								{#if cell.average !== null}
									{#if stepOf(cell.average)}<rect width={lay.cell.w} height={lay.cell.h} fill="url(#{uid}-{stepOf(cell.average)})" />{/if}
									<rect class="chip" x={Math.max(0.5, lay.cell.w / 2 - 15)} y={lay.cell.h / 2 - (lay.cell.w < 34 ? 6.5 : 8)} width={Math.min(30, lay.cell.w - 1)} height={lay.cell.w < 34 ? 13 : 16} rx="2" />
									<text class="number" data-testid="matrix-average" x={lay.cell.w / 2} y={lay.cell.h / 2 + 4} text-anchor="middle">{cell.average.toFixed(2)}</text>
								{/if}
							{:else}
								{#if lay.curves}
									{#each xTicks as t, i (i)}<line class="rule" x1={t.at} x2={t.at} y1="0" y2={lay.cell.h} />{/each}
								{/if}
								{#if cell.kind !== 'level'}<line class="rule" x1="0" x2={lay.cell.w} y1={lay.cell.h / 2} y2={lay.cell.h / 2} />{/if}
								<path class="curve" d={cell.path} />
								{#if lay.curves}
									<!-- the axis at the left edge is the first channel's: another level has the ends of its scale in its own cell -->
									{#if cell.kind === 'level' && cell.r && scales.length > 1}
										{@const [low, high] = scaleOf(cell.r).range}
										<text class="tick end" data-testid="matrix-level-end" x="3" y="10">{levelText(high)}</text>
										<text class="tick end" data-testid="matrix-level-end" x="3" y={lay.cell.h - 3}>{levelText(low)}</text>
									{/if}
									{#each cell.wraps as w, i (i)}<path class="wrap" data-testid="matrix-wrap" d={w.up ? `M${w.x - 3} 5L${w.x} 0L${w.x + 3} 5Z` : `M${w.x - 3} ${lay.cell.h - 5}L${w.x} ${lay.cell.h}L${w.x + 3} ${lay.cell.h - 5}Z`} />{/each}
								{/if}
							{/if}
						</g>
					{/each}
					{#if lay.curves}
						{#each names as _, k (k)}
							{@const y = top(k)}
							{@const foot = y + lay.cell.h}
							<!-- the left edge: the first row is a level, the rest are phases -->
							<text class="axis" transform="translate({lay.left - 46} {y + lay.cell.h / 2}) rotate(-90)" text-anchor="middle">{#if k}Phase [°]{:else}<tspan x="0" dy={matrix.units[0] ? -12 : 0}>Level</tspan>{#if matrix.units[0]}<tspan x="0" dy="12">[{matrix.units[0]}]</tspan>{/if}{/if}</text>
							{#if k}
								{#each [180, 0, -180] as v (v)}<text class="tick" x={lay.left - 5} y={v > 0 ? y + 9 : v ? foot : y + lay.cell.h / 2 + 4} text-anchor="end">{v}</text>{/each}
							{:else}
								{#each levels as t, i (i)}<text class="tick" data-testid="matrix-level-tick" x={lay.left - 5} y={Math.min(foot, Math.max(y + 9, y + (1 - place(t.v, scaleOf(0).range, true)) * lay.cell.h + 4))} text-anchor="end">{t.text}</text>{/each}
							{/if}
							<!-- the right edge: coherences -->
							{@const right = left(n - 1) + lay.cell.w}
							{#if k < n - 1}
								<text class="axis" transform="translate({right + 42} {y + lay.cell.h / 2}) rotate(90)" text-anchor="middle">Coherence</text>
								{#each [1, 0.5, 0] as v (v)}<text class="tick" x={right + 5} y={v === 1 ? y + 9 : v ? y + lay.cell.h / 2 + 4 : foot}>{v}</text>{/each}
							{/if}
							{#each xTicks as t, i (i)}<text class="tick" x={left(k) + t.at} y={top(n - 1) + lay.cell.h + 14} text-anchor={t.anchor}>{t.text}</text>{/each}
						{/each}
						<text class="axis" x={(left(0) + left(n - 1) + lay.cell.w) / 2} y={lay.height - 6} text-anchor="middle">Frequency [Hz]</text>
					{/if}
				</svg>
				{#each shown as cell (`${cell.r}-${cell.c}`)}
					<button class="hit" data-cell="{cell.r}-{cell.c}" data-testid="matrix-cell" tabindex={cell.r === at.r && cell.c === at.c ? 0 : -1} aria-label="{cell.words}. Open large" title={cell.words} style:left="{left(cell.c)}px" style:top="{top(cell.r)}px" style:width="{lay.cell.w}px" style:height="{lay.cell.h}px" onfocus={() => (at = { r: cell.r, c: cell.c })} onkeydown={(e) => onKey(e, cell.r, cell.c)} onclick={() => (open = { r: cell.r, c: cell.c })}></button>
				{/each}
			</div>
		</div>
		<p class="caption" data-testid="matrix-caption">
			{#if lay.curves}
				Diagonal: each channel's level{scales.length > 1 ? ', each unit on a scale of its own, as listed above' : `${matrix.units[0] ? `, in ${matrix.units[0]}` : ''}, all on one scale`}. Above it: the coherence of the row's and the column's channels, 0 to 1. Below it: their phase, −180° to 180°, where the coherence is {PHASE_COHERENCE} or more.
			{:else}
				Above the diagonal: each pair's coherence averaged over {bandWords}. On it and below it: sketches of each channel's level{scales.length > 1 ? ' on the scale of its unit' : ''} and each pair's phase where the coherence is {PHASE_COHERENCE} or more, without axes. Open a cell to read it.
			{/if}
			The matrix holds conj(X<sub>row</sub>) X<sub>column</sub>, so where the phase is positive the column's channel leads the row's.
			{#if lay.curves}A triangle marks where a phase passes 180° and comes in again at the other edge. Press a cell to open it large.{/if}
		</p>
	{/if}
</div>

<style>
	.matrix {
		min-width: 0;
	}
	.choice {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px;
		margin-bottom: var(--sp-2);
	}
	.choice [role='status'] {
		margin-right: var(--sp-2);
		color: var(--text-2);
		font-size: var(--text-xs);
	}
	.choice .btn[aria-pressed='true'] {
		border-color: var(--text-2);
		font-weight: var(--weight-strong);
		text-decoration: underline;
	}
	/* a tall matrix scrolls here, under its headings and its key */
	.scroller {
		overflow: auto;
		max-height: max(340px, calc(100vh - 330px));
	}
	.heads {
		position: sticky;
		top: 0;
		z-index: 1;
		background: var(--bg-1);
	}
	.band {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 6px;
		margin-bottom: var(--sp-2);
		font-size: var(--text-xs);
	}
	.band .field {
		width: 5.5em;
		height: 26px;
	}
	.grid {
		position: relative;
	}
	svg {
		display: block;
	}
	.cell {
		fill: var(--bg-plot);
		stroke: var(--line-2);
	}
	.cell.level {
		stroke: var(--text-3);
	}
	.rule {
		stroke: var(--plot-grid);
	}
	.curve {
		fill: none;
		stroke: var(--series-measured);
		stroke-width: 1.4;
		stroke-linejoin: round;
	}
	.numbers .curve {
		stroke-width: 1;
	}
	.wrap,
	.fill {
		fill: var(--text-2);
	}
	.ink {
		fill: none;
		stroke: var(--text-3);
		stroke-width: 0.9;
	}
	.chip {
		fill: var(--bg-plot);
	}
	text {
		fill: var(--text-2);
		font-size: 10.5px;
	}
	.name {
		fill: var(--text-1);
		font-family: var(--font-mono);
		font-size: 11px;
		font-weight: var(--weight-strong);
	}
	.tick,
	.number {
		font-family: var(--font-mono);
	}
	/* read over the curve it stands on */
	.end {
		paint-order: stroke;
		stroke: var(--bg-plot);
		stroke-width: 3px;
	}
	.number {
		fill: var(--text-1);
		font-size: 11px;
	}
	.small .number {
		font-size: 10px;
	}
	.hit {
		position: absolute;
		padding: 0;
		background: none;
		border: 0;
		cursor: zoom-in;
	}
	.hit:hover {
		box-shadow: inset 0 0 0 1px var(--text-2);
	}
	.hit:focus-visible {
		outline: 2px solid var(--blue-2);
		outline-offset: 0;
	}
	.large {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: var(--sp-2);
	}
	.pane {
		display: flex;
		flex-direction: column;
		width: 100%;
		height: 380px;
	}
	.pane.half {
		height: 260px;
	}
	.pane > :global(*) {
		flex: 1;
		min-height: 0;
	}
	.key {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 14px;
		margin: 0 0 var(--sp-2);
		padding: 0;
		color: var(--text-2);
		font-size: var(--text-xs);
		list-style: none;
	}
	.key li {
		display: flex;
		align-items: center;
		gap: 5px;
	}
	.caption {
		max-width: 90ch;
		margin: var(--sp-2) 0 0;
		color: var(--text-2);
		font-size: var(--text-xs);
	}
</style>
