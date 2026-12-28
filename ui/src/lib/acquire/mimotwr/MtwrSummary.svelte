<script lang="ts">
	/**
	 * The MIMO TWR setup in a few lines, beside every section: the channels and their shape, the
	 * reference set, identification, the prediction's choice, the gate, the ladder and the law; the
	 * service's verdict on the setup (the record, the grid, how long identification takes); and what
	 * is left to fix, each a click from its section, with all that holds Start.
	 */
	import { formatNumber } from '$lib/viz/format';
	import { clock, db, nothingMissing } from '../words';
	import MtwrStartWaits from './MtwrStartWaits.svelte';
	import { MTWR_SECTIONS, shapeOf, SHAPE_WORDS, type MtwrSection } from './mtwrSetup';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
		onopen: (s: MtwrSection) => void;
	}
	let { mt, onopen }: Props = $props();

	const d = $derived(mt.setup);
	const set = $derived(mt.reference);
	const dry = $derived(mt.check && mt.checkedKey === mt.key ? mt.check.derived : null);
	const todo = $derived(MTWR_SECTIONS.filter((s) => mt.counts[s.id].errors > 0));
	const warned = $derived(MTWR_SECTIONS.some((s) => mt.counts[s.id].warnings > 0));
	const limits = $derived(d.inputs.filter((x) => x.role === 'limit').length);
	const monitors = $derived(d.inputs.filter((x) => x.role === 'monitor').length);
	const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
	const rungs = $derived(d.ladder.rungs_db.filter(Number.isFinite));
	const repeats = $derived(d.ladder.repeats.kind === 'once' ? 'once' : d.ladder.repeats.kind === 'count' ? `${d.ladder.repeats.count} times` : `for ${clock(d.ladder.repeats.duration_s)}`);
</script>

<aside class="aq-panel summary" aria-label="Setup summary" data-testid="mtwr-summary">
	<h2>Summary</h2>
	<!-- First: under the numbers it was below the window. -->
	{#if mt.startNeeds.length}<div class="waits"><MtwrStartWaits waits={mt.startNeeds} /></div>{/if}
	<dl>
		<div><dt>Channels</dt><dd>{plural(d.controls.length, 'control', 'controls')}, {plural(d.drives.length, 'drive', 'drives')}{monitors ? `, ${plural(monitors, 'monitor', 'monitors')}` : ''}{limits ? `, ${plural(limits, 'limit', 'limits')}` : ''}</dd></div>
		{#if d.controls.length && d.drives.length}<div><dt>Shape</dt><dd data-testid="mtwr-summary-shape">{SHAPE_WORDS[shapeOf(d.controls.length, d.drives.length)]}</dd></div>{/if}
		<div><dt>Reference</dt><dd data-testid="mtwr-summary-reference">{set ? `${set.columns.length} columns at ${formatNumber(set.rate_hz, 6)} Hz, ${formatNumber(set.frames / set.rate_hz, 4)} s` : d.reference.sha256 ? 'Named, not imported here' : 'None yet'}</dd></div>
		<div><dt>Identification</dt><dd>At {db(d.identification.level_db)}, coherence floor {formatNumber(d.identification.coherence_floor, 3)}</dd></div>
		<div><dt>Out of reach</dt><dd>{d.prediction.judge_reachable ? 'Judged against the reachable reference' : 'Hold and ask'}</dd></div>
		<div><dt>Gate</dt><dd class="num">{formatNumber(d.tolerances.gate_pct, 3)} % rms</dd></div>
		<div><dt>Ladder</dt><dd>{rungs.length} {rungs.length === 1 ? 'level' : 'levels'}{rungs.length ? ` from ${db(rungs[0])}` : ''}, {d.ladder.mode === 'auto' ? 'automatic' : 'manual'}; repeats {repeats}</dd></div>
		<div><dt>Control law</dt><dd data-testid="mtwr-summary-law">{mt.law ? `${mt.law.name} ${mt.law.version}` : '-'}</dd></div>
	</dl>

	{#if dry}
		<h3>From the Control Service</h3>
		<dl data-testid="mtwr-summary-derived">
			<div><dt>Record</dt><dd class="num">{dry.grid.record_len} frames at {formatNumber(dry.grid.fs_hz, 6)} Hz, {formatNumber(dry.grid.record_s, 4)} s{dry.grid.actual ? '' : ', until the station arms'}</dd></div>
			<div><dt>Grid</dt><dd class="num">{dry.grid_points} points, {formatNumber(dry.grid_df_hz, 4)} Hz</dd></div>
			<div><dt>Identification</dt><dd class="num">At most {clock(dry.identification_s)}</dd></div>
			{#if dry.segmenting}<div><dt>Law calls</dt><dd class="num">{dry.segmenting.count} segments of {dry.segmenting.segment_len} frames</dd></div>{/if}
		</dl>
	{:else if mt.checking}
		<p class="aq-muted aq-small">Checking the setup.</p>
	{/if}

	<div class="ready" data-testid="mtwr-ready" data-ready={todo.length === 0 && !!dry}>
		{#if todo.length}
			<h3>Left to Fix</h3>
			<ul>
				{#each todo as s (s.id)}
					<li><button class="btn ghost sm" onclick={() => onopen(s.id)}>{s.label}: {mt.counts[s.id].errors} {mt.counts[s.id].errors === 1 ? 'error' : 'errors'}</button></li>
				{/each}
			</ul>
		{:else if dry && !mt.startNeeds.length}
			<p class="aq-small" class:ok={!warned}>
				{#if !warned}<svg viewBox="0 0 14 14" width="12" height="12" aria-hidden="true"><path d="M2.5 7.3l2.8 2.8 6-6.3" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" /></svg>{/if}
				{nothingMissing(MTWR_SECTIONS.map((s) => ({ label: s.label, warnings: mt.counts[s.id].warnings })))}
			</p>
		{/if}
	</div>
</aside>

<style>
	.summary {
		position: sticky;
		top: 0;
	}

	h2 {
		margin-bottom: var(--sp-2);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	h3 {
		margin: var(--sp-3) 0 var(--sp-2);
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		color: var(--text-2);
	}

	.waits {
		margin-bottom: var(--sp-3);
	}

	dl {
		display: flex;
		flex-direction: column;
		gap: 6px;
		margin: 0;
	}

	dl div {
		display: grid;
		grid-template-columns: 110px minmax(0, 1fr);
		gap: var(--sp-2);
		font-size: var(--text-xs);
	}

	dt {
		color: var(--text-3);
	}

	dd {
		margin: 0;
		color: var(--text-1);
	}

	ul {
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.ok {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		color: var(--blue-1);
	}
</style>
