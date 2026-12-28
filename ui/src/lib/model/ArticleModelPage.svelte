<script lang="ts">
	/**
	 * A stored article model: what it is of, its response at every level over each other, how each
	 * resonance moved with level, the checks made of it, and what making it cost the article. A
	 * model is never edited, so nothing here changes it. One that is not what was written is shown
	 * as refused, with the reason and nothing else.
	 */
	import { untrack } from 'svelte';
	import FinderMark from '$lib/acquire/modelfinder/FinderMark.svelte';
	import ModelMark from '$lib/acquire/model/ModelMark.svelte';
	import { VERDICT_WORDS } from '$lib/acquire/model/model';
	import Icon from '$lib/shell/Icon.svelte';
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import { markerSvgPath } from '$lib/viz/paneDraw';
	import type { MarkerShape } from '$lib/viz/roles';
	import type { SpectrumView } from '$lib/protocol/types';
	import type { ArticleModelStore } from './articleModelStore.svelte';
	import ModelDirections from './ModelDirections.svelte';
	import ModelLedger from './ModelLedger.svelte';
	import { askedWords, changeWords, curveLook, DAMPING_AS_READ, dbWords, fromZero, levelKind, notFoundWords, padded, testWords, timeWords, trackLook, trackView, wholeWords, type TrackOf } from './modelWords';

	interface Props {
		store: ArticleModelStore;
		/** The project object shown. */
		name: string;
		/** Changes when the project does, so the page reads the model again. */
		revision?: unknown;
		onclose?: () => void;
		/** Make the model's report, to print or save. */
		onreport?: () => void;
	}
	let { store, name, revision = null, onclose, onreport }: Props = $props();

	$effect(() => {
		void revision;
		const object = name;
		untrack(() => void store.open(object));
	});

	const parts = $derived(store.object === name && !store.refused ? store.parts : null);
	const summary = $derived(parts?.summary);
	const gauges = $derived(summary?.channels.filter((c) => c.role !== 'drive') ?? []);
	const drives = $derived(summary?.channels.filter((c) => c.role === 'drive') ?? []);
	const channelWords = (c: { channel: number; label: string }) => `${c.channel}, ${c.label}`;

	const overlay = $derived(parts ? store.overlay : null);
	const plots = $derived((overlay?.views ?? []).filter((v): v is SpectrumView => v.view === 'spectrum'));
	const looks = $derived((overlay?.levels ?? []).map((l, i) => ({ ...curveLook(i), visible: !store.hidden.includes(l.level) })));

	let of = $state<TrackOf>('frequency');
	const tracks = $derived(parts ? trackView(parts.resonances, of) : null);
	const unread = $derived(parts?.resonances.levels.filter((l) => l.state === 'not_made') ?? []);
	const empty = $derived(parts?.resonances.levels.filter((l) => l.state === 'none_found') ?? []);
	const levelList = (rows: { level: number }[]) => `${rows.length === 1 ? 'level' : 'levels'} ${rows.map((r) => r.level).sort((a, b) => a - b).join(', ')}`;

	const identity = $derived.by((): [string, string][] => {
		if (!summary) return [];
		const { design, unit, declared, station, provenance, grid } = summary;
		const m = declared?.mounting;
		const df = grid.df_hz;
		return [
			['Design', [design.name, design.part_number, design.revision && `revision ${design.revision}`].filter(Boolean).join(', ')],
			['Unit', unit?.serial ?? 'Not stated'],
			['Fixture', declared?.fixture ? [declared.fixture.name, declared.fixture.part_number, declared.fixture.serial].filter(Boolean).join(', ') : 'Not stated'],
			['Mounting', m ? [m.fasteners, m.torque, m.orientation, m.notes].filter(Boolean).join(', ') : 'Not stated'],
			['Amplifiers', declared?.amplifier_gains?.map((g) => `channel ${g.channel} at ${g.setting}`).join(', ') ?? 'Not stated'],
			['Station', [station.kind === 'sim' ? 'Simulator' : station.kind, ...station.devices.map((d) => [d.model, d.serial].filter(Boolean).join(' '))].join(', ')],
			['Channels', `${gauges.length} ${gauges.length === 1 ? 'gauge' : 'gauges'}, ${drives.length} ${drives.length === 1 ? 'drive' : 'drives'}`],
			['Made', summary.made_words],
			['Measured', summary.measured_words],
			...(provenance.run ? [['Run', `${testWords(provenance.run.test)}, ${provenance.run.run_uid}`] as [string, string]] : []),
			['Band', `${Number((grid.band[0] * df).toPrecision(5))} to ${Number(((grid.band[1] - 1) * df).toPrecision(5))} Hz, a line every ${Number(df.toPrecision(4))} Hz`],
			['Levels Against', summary.level_reference.description],
			...(provenance.parent_model ? [['Made From', provenance.parent_model] as [string, string]] : [])
		];
	});
	const SURVEYS = { opening: 'Opening survey, repeated', burst: 'Burst cut or not kept', closing: 'Closing survey' } as const;
	const climb = $derived(summary?.climb);
	/** What the level reached, after what it was asked for: three figures of one level, each by its name. */
	const reachedAt = (level: number | null) => { const db = parts?.exposure.rows.find((r) => r.what === 'level' && r.level === level)?.reached_db; return typeof db === 'number' ? `, reached ${dbWords(db)}` : ''; };
	const missingAt = (levels: number[]) => parts?.resonances.levels.filter((l) => levels.includes(l.level)) ?? [];
</script>

{#snippet swatch(look: { dash: number[]; color: string; marker?: MarkerShape | null })}
	<svg class="swatch" viewBox="0 0 28 8" width="28" height="8" aria-hidden="true"><line x1="0" y1="4" x2="28" y2="4" stroke={look.color} stroke-width="2" stroke-dasharray={look.dash.join(' ')} />{#if look.marker}<path d={markerSvgPath(look.marker, 14, 4, 3.4)} fill={look.color} stroke={look.color} />{/if}</svg>
{/snippet}

<section class="model" data-testid="model-page" aria-label="Article model" aria-busy={store.loading}>
	<header class="head">
		<div class="names">
			<h3>{name}</h3>
			{#if summary}
				{#if summary.provenance.source === 'SIM'}<span class="tag">SIM</span>{/if}
				{#if parts?.timeline?.verdict}<span data-testid="model-verdict"><ModelMark mark={VERDICT_WORDS[parts.timeline.verdict]?.mark ?? 'unknown'} word={parts.timeline.verdict_words ?? ''} /></span>{/if}
			{/if}
			{#if summary && onreport}<button class="btn sm report" data-testid="model-report" title="Make this model's report, to print or save" onclick={onreport}>Report</button>{/if}
			{#if onclose}<button class="btn ghost icon sm close" data-testid="selection-clear" onclick={onclose} aria-label="Clear the selection" title="Clear the selection"><Icon name="close" size={14} /></button>{/if}
		</div>
		{#if summary}
			<p class="hash">
				<span class="mono" data-testid="model-hash">{summary.content_hash}</span>
				<button class="btn sm" data-testid="model-copy-hash" onclick={() => void store.copyHash()}>Copy Hash</button>
				<span class="sub">The hash names exactly this model; a test that uses it records it.</span>
				<span class="sub" role="status">{store.copied ? (store.copied.ok ? 'Copied.' : 'Could not copy. Select the hash and copy it.') : ''}</span>
			</p>
		{/if}
	</header>

	{#if store.object === name && store.refused}
		<div class="refused" role="alert" data-testid="model-refused">
			<ModelMark mark="fail" word="Refused" />
			<p>This model cannot be trusted as it stands, so nothing it holds is shown.</p>
			<p class="mono">{store.refused}</p>
		</div>
	{:else if store.object === name && store.error}
		<p class="say" role="alert" data-testid="model-error">The model could not be read. {store.error}</p>
	{:else if !parts || !summary}
		<p class="say">Reading the model.</p>
	{:else}
		<section class="card" aria-label="What this model is of">
			<h4>What This Model Is Of</h4>
			<dl data-testid="model-identity">{#each identity as [term, said] (term)}<div><dt>{term}</dt><dd>{said}</dd></div>{/each}</dl>
		</section>
		{#if climb}
			<section class="card" class:warned={climb.abrupt.length > 0} aria-label="How the climb went" data-testid="model-climb" data-abrupt={climb.abrupt.length}>
				<h4>How the Climb Went</h4>
				{#if climb.abrupt.length}
					<ModelMark mark="fail" word={climb.abrupt.length === 1 ? 'The Response Jumped at One Level' : `The Response Jumped at ${climb.abrupt.length} Levels`} />
					<p class="say strong">{climb.abrupt_words}</p>
				{/if}
				<p class="say">{climb.ended_words}</p>
				{#if climb.typed_words}<p class="say" data-testid="model-typed-ceiling">{climb.typed_words}</p>{/if}
				{#if climb.means}<p class="sub" data-testid="model-means">{climb.means}</p>{/if}
				{#if climb.left_out.length}<div class="survey" data-testid="model-left-out"><FinderMark mark="warn" word="Not Finished, Left Out" />{#each climb.left_out as words, i (i)}<p class="say">{words.replace(/^Not finished, left out: ([a-z])/, (_, c) => c.toUpperCase())}</p>{/each}<p class="sub">The model has no reading of it.</p></div>{/if}
				{#if climb.abrupt.length || climb.notes.length}
					<ul class="said">
						{#each climb.abrupt as b, i (i)}<li>{b.level === null ? 'A burst no level holds' : `Level ${b.level}`}, {askedWords(b)}{reachedAt(b.level)}: {b.reasons.length ? b.reasons.join(' ') : 'the step was abrupt.'}</li>{/each}
						{#each climb.notes as note, i (i)}<li>{note}</li>{/each}
					</ul>
				{/if}
				{#if climb.closing}<div class="survey" data-testid="model-closing" data-state={climb.closing.state}>{#if climb.again.length}<p class="sub">At the end of the run</p>{/if}<FinderMark mark={climb.closing.mark} word={climb.closing.label} /><p class="say">{climb.closing.message}</p></div>{/if}
				{#each climb.again as a, i (i)}<div class="survey" data-testid="model-again"><p class="sub">Surveyed again {a.when}{a.by ? `, by ${a.by}` : ''}</p><FinderMark mark={a.mark} word={a.label} /><p class="say">{a.message}</p></div>{/each}
			</section>
		{/if}
		<div class="cols">
			<div class="col">
				<section class="card" aria-label="Response at every level">
					<div class="cardhead">
						<h4>Response at Every Level</h4>
						<label>Gauge <select class="field" data-testid="model-gauge" value={store.picked.gauge ?? overlay?.gauge} onchange={(e) => void store.choose({ gauge: Number(e.currentTarget.value) })}>{#each gauges as c (c.channel)}<option value={c.channel}>{channelWords(c)}</option>{/each}</select></label>
						<label>Drive <select class="field" data-testid="model-drive" value={store.picked.drive ?? overlay?.drive} onchange={(e) => void store.choose({ drive: Number(e.currentTarget.value) })}>{#each drives as c (c.channel)}<option value={c.channel}>{channelWords(c)}</option>{/each}</select></label>
					</div>
					{#if overlay}
						<div class="levels" role="group" aria-label="Levels shown">
							{#each overlay.levels as l, i (l.level)}
								{@const on = !store.hidden.includes(l.level)}
								<button class="btn sm level" class:on aria-pressed={on} data-testid="model-level-{l.level}" title={on ? 'Take this level off the plots' : 'Put this level on the plots'} onclick={() => store.toggleLevel(l.level)}>{@render swatch(curveLook(i))}{l.name}<span class="sub">{on ? 'Shown' : 'Hidden'}</span></button>
							{/each}
							{#if store.hidden.length}<button class="btn ghost sm" data-testid="model-levels-all" onclick={() => store.showAll()}>Show All</button>{/if}
						</div>
						<p class="sub" data-testid="model-levels-note">Level 0 is the survey. Each level is named by the response it reached against the highest test; the run screen names the same levels by what was asked, in dB from the run's ceiling.</p>
						{#if store.overlayError}<p class="say" role="alert">{store.overlayError}</p>{/if}
						{#each plots as view, i (i)}
							<div class="plot" class:first={i === 0} style:height="{(i === 0 ? 350 : 230) + 20 * Math.max(0, Math.ceil(overlay.levels.length / 3) - 2)}px" data-testid="model-plot">{#if i === 0}<h5>{view.title}</h5>{/if}<SpectrumPane {view} styles={looks} showTitle={i > 0} minHeight={120} scaleToggle={i === 0} scaleOf="article_model" wheelNeedsKey scope="article_model" /></div>
						{/each}
						<ul class="notes">
							{#if plots.length < 3}<li>This gauge has no stored autospectrum, so its coherence is not known.</li>{/if}
							{#each overlay.levels.filter((l) => l.carried || l.not_formed) as l (l.level)}
								<li>Level {l.level}: {[l.carried ? `${l.carried} of ${l.lines} lines take a direction from another level` : '', l.not_formed ? `${l.not_formed} of ${l.lines} lines have no response, and are left out` : ''].filter(Boolean).join('; ')}.</li>
							{/each}
							{#each overlay.others as l (l.level)}<li>Level {l.level} ({levelKind(l.kind)}) has no response matrix to draw.</li>{/each}
						</ul>
					{/if}
				</section>

				<section class="card" aria-label="Resonances against level">
					<div class="cardhead">
						<h4>Resonances Against Level</h4>
						{#if tracks}
							<div class="aq-seg sm" role="radiogroup" aria-label="What is drawn">
								<button role="radio" aria-checked={of === 'frequency'} onclick={() => (of = 'frequency')}>Frequency</button>
								<button role="radio" aria-checked={of === 'damping'} data-testid="model-track-damping" onclick={() => (of = 'damping')}>Damping</button>
							</div>
						{/if}
					</div>
					{#if !parts.resonances.made}
						<p class="say" data-testid="model-no-resonances">This model has no resonance table. {summary.provenance.made_by === 'stored_from_test' ? 'A model stored from a test keeps the responses the test measured, and no resonances were found from them.' : 'Its maker did not write one.'}</p>
					{:else if !parts.resonances.tracks.length}
						<p class="say" data-testid="model-none-found">No resonance was found at any level that was searched.</p>
					{:else}
						{#if tracks}
							<div class="plot track" data-testid="model-tracks"><SpectrumPane view={tracks} styles={tracks.series.map((_, i) => trackLook(i))} xFixed={padded(tracks.series.map((t) => t.x))} yFixed={(of === 'damping' ? fromZero : padded)(tracks.series.map((t) => t.y))} minHeight={210} wheelNeedsKey scope="article_model" /></div>
							<p class="sub">Each line is one resonance, {of === 'damping' ? 'its damping as read at each level' : 'its change from the quietest level it was found at'}. The markers are the levels. {of === 'damping' ? '' : wholeWords(parts.resonances.tracks)}</p>
						{:else}<p class="say">No resonance was found at two levels, so there is nothing to draw against level.</p>{/if}
						<div class="scroll">
							<table class="mt" data-testid="model-resonances">
								<thead><tr><th>Resonance</th><th>Level</th><th>Reached</th><th class="r">Frequency (Hz)</th><th class="r">Change from the Level Before</th><th class="r">Smallest Change Told</th><th class="r">Damping (%)</th></tr></thead>
								<tbody>
									{#each parts.resonances.tracks as t (t.mode)}
										{#each t.points as p, i (p.level)}
											{@const c = changeWords(p.change)}
											<tr>{#if i === 0}<td rowspan={t.points.length + t.missing.length}>{t.mode}</td>{/if}<td>{p.level}</td><td>{dbWords(p.reached_db)}</td><td class="r">{Number(p.f_hz.toPrecision(5))}</td><td class="r">{c.f}</td><td class="r">{c.least}</td><td class="r">{(100 * p.damping_ratio).toFixed(2)}</td></tr>
										{/each}
										{#each missingAt(t.missing) as l (l.level)}<tr data-testid="model-mode-missing"><td>{l.level}</td><td>{dbWords(l.reached_db)}</td><td colspan="4">Not found at this level</td></tr>{/each}
									{/each}
								</tbody>
							</table>
						</div>
						{#if notFoundWords(parts.resonances.tracks)}<p class="sub" data-testid="model-not-found">{notFoundWords(parts.resonances.tracks)}</p>{/if}
						<p class="sub">{DAMPING_AS_READ}</p>
						{#if unread.length}<p class="sub">No resonance table was made at {levelList(unread)}.</p>{/if}
						{#if empty.length}<p class="sub">No resonance was found at {levelList(empty)}.</p>{/if}
					{/if}
				</section>
			</div>

			<div class="col">
				<section class="card" aria-label="Checks">
					<h4>Checks</h4>
					<ModelLedger timeline={parts.timeline} error={parts.timelineError} />
				</section>
				{#if parts.timeline}
					<section class="card" aria-label="Where it was used" data-testid="model-used">
						<h4>Where It Was Used</h4>
						{#each parts.timeline.used as u (u.seq)}
							<p class="say">{u.when}: {testWords(u.run.test)}, <span class="mono">{u.run.run_uid}</span>{u.person ? `, let go on by ${u.person}` : ''}.</p>
						{:else}<p class="say">No test has run from this model.</p>{/each}
					</section>
				{/if}
				<section class="card" aria-label="Time driven">
					<h4>Time Driven</h4>
					<div class="scroll">
						<table class="mt" data-testid="model-exposure">
							<thead><tr><th>Level</th><th title="From the highest test">Asked</th><th title="From the highest test">Reached</th><th>Drives (V rms)</th><th class="r">Time</th></tr></thead>
							<tbody>
								{#each parts.exposure.rows as r, i (i)}
									<tr><td>{r.what === 'level' ? `${r.level}, ${levelKind(r.kind ?? '')}` : `${SURVEYS[r.what]}${r.left_out ? ', not finished, left out' : ''}`}</td><td>{typeof r.asked_db === 'number' ? dbWords(r.asked_db) : ''}</td><td>{r.what === 'level' ? dbWords(r.reached_db) : ''}</td><td>{r.drive_rms_v?.map((v) => Number(v.toPrecision(3))).join(', ') ?? ''}</td><td class="r">{timeWords(r.time_at_level_s, r.lower_bound)}</td></tr>
								{/each}
							</tbody>
							<tfoot><tr><th colspan="4">Total</th><td class="r">{timeWords(parts.exposure.total_s, parts.exposure.lower_bound)}</td></tr></tfoot>
						</table>
					</div>
				</section>
				<section class="card" aria-label="Directions measured">
					<h4>Directions Measured</h4>
					<p class="sub">At each frequency the drives push the article in as many independent ways as there are drives. The strongest moves it most. One too weak to measure is taken from another level.</p>
					<ModelDirections directions={parts.directions} />
				</section>
			</div>
		</div>
	{/if}
</section>

<style>
	.model {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
		container-type: inline-size;
	}

	.names,
	.hash,
	.cardhead,
	.levels {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2);
		align-items: center;
	}

	.names h3 {
		font-size: var(--text-xl);
	}

	.report,
	.close {
		margin-left: auto;
	}

	.report + .close {
		margin-left: 0;
	}

	.hash {
		margin-top: var(--sp-1);
		font-size: var(--text-xs);
		color: var(--text-2);
		overflow-wrap: anywhere;
	}

	.tag {
		padding: 1px 6px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		color: var(--text-1);
		border: 1px dashed var(--line-3);
		border-radius: var(--radius-sm);
	}

	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: var(--sp-3);
		align-items: start;
	}

	@container (min-width: 900px) {
		.cols {
			grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr);
		}
	}

	.col {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.card,
	.refused {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		min-width: 0;
		padding: var(--sp-3);
		background: var(--bg-1);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-lg);
	}

	.refused {
		align-items: flex-start;
		border-color: var(--amber-line);
		overflow-wrap: anywhere;
	}

	.warned {
		border-color: var(--amber-line);
	}

	.strong {
		color: var(--text-1);
	}

	.said {
		margin: 0;
		padding-left: var(--sp-4);
		font-size: var(--text-sm);
		color: var(--text-1);
	}

	h4 {
		font-size: var(--text-md);
	}

	h5 {
		padding-left: var(--sp-1);
		font-size: var(--text-sm);
	}

	.cardhead h4 {
		margin-right: auto;
	}

	.cardhead label {
		display: inline-flex;
		gap: var(--sp-1);
		align-items: center;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.cardhead select {
		width: auto;
		height: 24px;
		font-size: var(--text-xs);
	}

	.level:not(.on) {
		background: transparent;
		border-style: dashed;
	}

	.plot {
		display: flex;
		flex-direction: column;
		height: 230px;
	}

	.plot.first {
		height: 330px;
	}

	/* as tall as its legend makes it: the plot keeps its least height, and every resonance is named */
	.plot.track {
		height: auto;
	}

	.survey {
		display: flex;
		flex-direction: column;
		gap: 2px;
		padding-top: var(--sp-2);
		border-top: 1px solid var(--line-1);
	}

	.say {
		font-size: var(--text-sm);
		color: var(--text-2);
		overflow-wrap: anywhere;
	}

	.model :global(.sub),
	.notes {
		font-size: var(--text-xs);
		font-weight: var(--weight-regular);
		color: var(--text-3);
	}

	.notes {
		margin: 0;
		padding-left: var(--sp-4);
	}

	dl {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(270px, 1fr));
		gap: 3px var(--sp-5);
		margin: 0;
		font-size: var(--text-sm);
	}

	dl div {
		display: grid;
		grid-template-columns: 96px minmax(0, 1fr);
		gap: var(--sp-2);
	}

	dt {
		color: var(--text-3);
	}

	dd {
		margin: 0;
		overflow-wrap: anywhere;
	}

	.scroll {
		overflow-x: auto;
	}

	.model :global(table.mt) {
		width: 100%;
		font-size: var(--text-sm);
		border-collapse: collapse;
	}

	.model :global(table.mt :is(th, td)) {
		padding: 4px var(--sp-2) 4px 0;
		text-align: left;
		vertical-align: top;
		border-bottom: 1px solid var(--line-1);
	}

	.model :global(table.mt th) {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-3);
	}

	.model :global(table.mt .r) {
		text-align: right;
		font-variant-numeric: tabular-nums;
	}
</style>
