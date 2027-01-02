<script lang="ts">
	/**
	 * The level schedule and the identification before it. Levels are relative to the profile, in
	 * dB, rising; the last is full level. The schedule alone sets how long a sweep or a dwell runs:
	 * each level its one-way sweeps and the way they go, or its seconds. In automatic the run ends with
	 * the last level; in manual a level changes only when the operator says, and the run goes on until
	 * stopped. A setup saved with an end of its own keeps it until the operator lets the schedule end
	 * the run. Before any level, the control service identifies the system with a noise burst set against
	 * the test, checks the coherence it must reach, and holds for review when asked.
	 */
	import { formatNumber } from '$lib/viz/format';
	import AboveSpecTag from '../AboveSpecTag.svelte';
	import Findings from '../Findings.svelte';
	import LevelsOffNote from '../LevelsOffNote.svelte';
	import LevelSwitchCells from '../LevelSwitchCells.svelte';
	import NumberField from '../NumberField.svelte';
	import { aboveSpec, levelAboveSpec, levelAboveWords } from '../aboveSpec';
	import { defaultLevels, levelsText } from '../defaultLevels.svelte';
	import { db } from '../words';
	import { fitHolds, savedEndOf } from './sineSetup';
	import type { SineStore } from './sineStore.svelte';
	import { fitOff } from '../levelsOff';
	import { pathWords, savedEndWords, testTimeWords } from './sineWords';

	interface Props {
		sine: SineStore;
	}
	let { sine }: Props = $props();

	const s = $derived(sine.setup.schedule);
	const id = $derived(sine.setup.identification);
	const kind = $derived(sine.setup.test.kind);
	const sw = $derived(sine.setup.test.sweep);
	const saved = $derived(savedEndOf(sine.setup));
	/** What a level's row counts: one-way sweeps, a dwell's seconds, or nothing (the test ends by itself, or as it was saved). */
	const counts = $derived(saved ? null : kind === 'sweep' ? 'sweeps' : kind === 'dwell' ? 'seconds' : null);
	const locked = $derived(sine.locked);
	const E = $derived(sine.fieldErrors);
	const errs = (k: string) => E[k] ?? [];
	const dry = $derived(sine.check && sine.checkedKey === sine.key ? sine.check.derived : null);

	const usual = $derived(levelsText(defaultLevels()));
	const asUsual = $derived(levelsText(s.levels) === usual);

	const PATHS = [
		{ id: 'up_down' as const, label: 'Up and Down' },
		{ id: 'every_up' as const, label: 'Every Sweep Up' },
		{ id: 'every_down' as const, label: 'Every Sweep Down' }
	];

	/** The ways a level's sweeps go: in up and down the next level goes on from where the last one ended. */
	function pathAt(i: number): string {
		const from = Math.max(0, s.levels.indexOf(s.start_db));
		if (i < from) return 'Not run';
		const before = s.holds.slice(from, i).reduce((n, h) => n + h.sweeps, 0);
		return pathWords(sw.path, s.holds[i]?.sweeps ?? NaN, sw.direction, before);
	}

	/** What the service says a level over 0 dB comes to, or that it is over the spec until then. */
	function aboveSaid(i: number): string[] {
		if (!aboveSpec(s.levels[i])) return [];
		const said = sine.fieldWarnings[`schedule.levels.${i}`] ?? [];
		return said.length ? said : [levelAboveWords(s.levels[i])];
	}

	function useDefaults() {
		s.levels = defaultLevels();
		s.holds = fitHolds(s.holds, s.levels.length);
		s.off = fitOff(null, s.levels.length);
		s.start_db = s.levels[0];
	}

	/** A new level goes under full level, half way from the one before it. */
	function addLevel() {
		const at = s.levels.length - 1;
		const top = s.levels[at];
		const under = at > 0 ? s.levels[at - 1] : top - 6;
		const first = s.start_db === top;
		const mid = Math.round(((top + under) / 2) * 10) / 10;
		s.levels.splice(at, 0, mid);
		s.holds.splice(at, 0, { ...(s.holds[at - 1] ?? { sweeps: 1, seconds: 30 }) });
		s.off.splice(at, 0, {});
		if (first) s.start_db = mid;
	}

	function removeLevel(i: number) {
		const was = s.levels[i];
		s.levels.splice(i, 1);
		s.holds.splice(i, 1);
		s.off.splice(i, 1);
		if (s.start_db === was) s.start_db = s.levels[0];
	}
</script>

<div class="cols">
	<section class="aq-panel" aria-labelledby="ns-title" data-testid="sine-schedule">
		<div class="aq-head"><h2 id="ns-title">Level Schedule</h2><span class="aq-sub">Relative to the profile; the last level is full level.</span></div>
		<div class="sel">
			<span class="lbl" id="ns-mode-l">Ladder</span>
			<div class="aq-seg" role="radiogroup" aria-labelledby="ns-mode-l">
				<button type="button" role="radio" aria-checked={s.mode === 'auto'} disabled={locked} onclick={() => (s.mode = 'auto')} data-testid="sine-mode-auto">Automatic</button>
				<button type="button" role="radio" aria-checked={s.mode === 'manual'} disabled={locked} onclick={() => (s.mode = 'manual')} data-testid="sine-mode-manual">Manual</button>
			</div>
			<p class="help">{s.mode === 'auto' ? 'The ladder moves on by itself after each level.' : saved || !counts ? 'The ladder moves only when you step the level during the run.' : `The ladder moves only when you step the level, and the run goes on until you stop it. The ${counts} count if you hand the ladder to automatic during the run.`}</p>
		</div>

		{#if kind === 'sweep'}
			<div class="paths">
				<div class="sel">
					<span class="lbl" id="ns-path-l">Path</span>
					<div class="aq-seg sm" role="radiogroup" aria-labelledby="ns-path-l">
						{#each PATHS as p (p.id)}
							<button type="button" role="radio" aria-checked={sw.path === p.id} disabled={locked} onclick={() => (sw.path = p.id)} data-testid="sine-path-{p.id}">{p.label}</button>
						{/each}
					</div>
				</div>
				{#if sw.path === 'up_down'}
					<div class="sel">
						<span class="lbl" id="ns-dir-l">First sweep</span>
						<div class="aq-seg sm" role="radiogroup" aria-labelledby="ns-dir-l">
							<button type="button" role="radio" aria-checked={sw.direction === 'up'} disabled={locked} onclick={() => (sw.direction = 'up')} data-testid="sine-dir-up">Up</button>
							<button type="button" role="radio" aria-checked={sw.direction === 'down'} disabled={locked} onclick={() => (sw.direction = 'down')} data-testid="sine-dir-down">Down</button>
						</div>
					</div>
				{/if}
			</div>
			<p class="help">{sw.path === 'up_down' ? 'One sweep is one way across the band: 2 is up and down once.' : `After each sweep the drive ramps to zero, the tone goes back to the band's ${sw.path === 'every_up' ? 'low' : 'high'} edge with nothing driven, and the drive ramps up again. The way back is not counted.`}</p>
			<Findings items={[...errs('test.path'), ...errs('test.direction')].map((message) => ({ level: 'error' as const, message }))} />
		{/if}

		{#if saved}
			<div class="aq-notice aq-small saved" data-testid="sine-saved-end">
				<p>{savedEndWords(saved)} It runs as it was saved.</p>
				<button class="btn sm" disabled={locked} onclick={() => (sine.setup.test.saved_end = null)} data-testid="sine-saved-end-clear">Let the Level Schedule End It</button>
			</div>
		{/if}

		<table class="aq-table levels" aria-label="Levels">
			<thead><tr><th>Level</th><th class="num">dB</th>{#if counts}<th class="num">{counts === 'sweeps' ? 'Sweeps' : 'Time'}</th>{/if}{#if counts === 'sweeps'}<th>Path</th>{/if}<th>Alarms</th><th>Aborts</th><th aria-label="Remove"></th></tr></thead>
			<tbody>
				{#each s.levels as l, i (i)}
					{@const above = levelAboveSpec(l, sine.specScaleDb)}
					<tr data-testid="sine-level-{i}" class:above data-above={above || undefined}>
						<td><span class="step">{i === s.levels.length - 1 ? 'Full level' : `Level ${i + 1}`}{#if above}<AboveSpecTag testid="sine-level-{i}-above" />{/if}</span></td>
						<td class="num"><NumberField id="ns-l-{i}" label="Level {i + 1}" compact unit="dB" step={1} min={-60} max={12} value={s.levels[i]} onchange={(v) => (s.levels[i] = v ?? NaN)} errors={errs(`schedule.levels.${i}`)} warnings={aboveSaid(i)} disabled={locked} testid="sine-level-{i}-db" /></td>
						{#if counts && s.holds[i]}
							<td class="num"><NumberField id="ns-h-{i}" label="Level {i + 1}, {counts}" compact unit={counts === 'seconds' ? 's' : undefined} integer={counts === 'sweeps'} step={counts === 'sweeps' ? 1 : 10} min={counts === 'sweeps' ? 1 : 0} value={s.holds[i][counts]} onchange={(v) => (s.holds[i][counts] = v ?? NaN)} errors={errs(`schedule.holds.${i}`)} disabled={locked} testid="sine-level-{i}-hold" /></td>
						{/if}
						{#if counts === 'sweeps'}<td class="aq-small" data-testid="sine-level-{i}-path">{pathAt(i)}</td>{/if}
						{#if s.off[i]}<LevelSwitchCells row={s.off[i]} name={i === s.levels.length - 1 ? 'Full level' : `Level ${i + 1}`} disabled={locked} testid="sine-level-{i}" />{/if}
						<td>
							<button class="aq-icon-btn" aria-label="Remove level {i + 1}" disabled={locked || s.levels.length <= 1} onclick={() => removeLevel(i)}>
								<svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true"><path d="M3 3l6 6M9 3l-6 6" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" /></svg>
							</button>
						</td>
					</tr>
				{/each}
			</tbody>
		</table>
		<LevelsOffNote levels={s.levels} rows={s.off} />
		<button class="btn sm ghost" disabled={locked} onclick={addLevel} data-testid="sine-level-add">Add Level</button>
		{#if !asUsual}<button class="btn sm ghost" disabled={locked} title="{usual} dB, as set in Configure" onclick={useDefaults} data-testid="use-default-levels">Use Default Levels</button>{/if}
		<Findings items={[...errs('schedule.levels'), ...errs('schedule.holds'), ...(kind === 'sweep' || kind === 'dwell' ? [...errs('schedule.per_level'), ...errs('schedule.full_level')] : []), ...['test.end', 'test.end.sweeps', 'test.end.duration_s', 'test.end.seconds', 'test.end.cycles'].flatMap(errs)].map((message) => ({ level: 'error' as const, message }))} />

		<div class="aq-fields spaced">
			<div class="sel">
				<label for="ns-start" class="lbl">Engage at</label>
				<select id="ns-start" class="field num" value={s.start_db} onchange={(e) => (s.start_db = Number(e.currentTarget.value))} disabled={locked} data-testid="sine-start-level">
					{#if !s.levels.includes(s.start_db)}<option value={s.start_db}>{db(s.start_db)}</option>{/if}
					{#each s.levels as l, i (i)}<option value={l}>{db(l)}</option>{/each}
				</select>
				<Findings items={errs('schedule.start_db').map((message) => ({ level: 'error' as const, message }))} />
			</div>
		</div>

		{#if s.mode === 'auto' && (kind === 'step' || kind === 'rstd')}
			<div class="aq-group sep">
				<h3>How Long Each Level Holds</h3>
				<div class="aq-fields">
					<NumberField id="ns-per" label="Each level but the last" unit="s" step={10} min={0} bind:value={s.per_level_s} errors={errs('schedule.per_level')} disabled={locked} testid="sine-per-level-s" />
					<NumberField id="ns-full" label="Full level, at least" unit="s" step={10} min={0} bind:value={s.full_level_s} errors={errs('schedule.full_level')} disabled={locked} testid="sine-full-level-s" />
				</div>
				<p class="aq-small aq-muted">The run ends with the test's last step. An end that would come before full level has held is refused.</p>
			</div>
		{/if}
		{#if dry}
			<dl class="totals" data-testid="sine-schedule-totals">
				{#if dry.total_sweeps !== null}<div><dt>Total sweeps</dt><dd class="num" data-testid="sine-total-sweeps">{dry.total_sweeps}</dd></div>{/if}
				<div><dt>Test time</dt><dd class="num" data-testid="sine-schedule-time">{testTimeWords(dry.test_s, s.mode)}{#if dry.test_s !== null}<span class="aq-muted">, holds and ways back not counted</span>{/if}</dd></div>
			</dl>
		{/if}
	</section>

	<section class="aq-panel" aria-labelledby="ns-id" data-testid="sine-identification">
		<div class="aq-head"><h2 id="ns-id">Identification</h2><span class="aq-sub">Before any level, at a level of its own.</span></div>
		<p class="aq-lead aq-small lead">The control service plays a noise burst on the test band and measures how each control channel answers, and the delay between the drive and the response. Short steps from a very low drive find the drive for the burst first; none of it passes the drive ceiling. The control law's first drive comes from that gain at the start frequency. Nothing is driven at test level until identification is done.</p>
		<div class="aq-fields">
			<NumberField id="ns-lv" label="Level against the test" unit="dB" step={1} max={0} min={-60} bind:value={id.level_db} errors={errs('identification.level_db')} disabled={locked} testid="sine-id-level" help="The response in the band, g rms, against the test's own. From -60 to 0 dB. Usual: -20 dB." />
			<NumberField id="ns-gate" label="Coherence it must reach" step={0.05} min={0} max={1} bind:value={id.gate_coherence} errors={errs('identification.gate_coherence')} disabled={locked} testid="sine-id-gate" help="Over the band. Under it the run is held and never drives at test level. Usual: 0.5." />
		</div>
		<label class="aq-switch tog" for="ns-rev">
			<input id="ns-rev" type="checkbox" role="switch" checked={id.review} disabled={locked} onchange={(e) => (id.review = e.currentTarget.checked)} data-testid="sine-id-review" />
			<span class="track" aria-hidden="true"><span class="thumb"></span></span>
			<span>Hold for review after identification</span>
			<span class="word">{id.review ? 'On' : 'Off'}</span>
		</label>
		<p class="help">On: the run holds with the identified gain and its coherence on screen, and nothing drives until you proceed. Off: the tone engages as soon as the coherence check passes.</p>
		{#if dry}
			<p class="aq-small derived" data-testid="sine-id-length">The burst lasts about {formatNumber(dry.identification_s, 3)} s at this band's low edge{dry.test_s !== null && dry.identification_s > dry.test_s ? `, longer than the test itself (${formatNumber(dry.test_s, 3)} s)` : ''}. The steps that find its level take a few seconds each before it.{dry.identification_g_rms === null ? '' : ` The control response is about ${formatNumber(dry.identification_g_rms, 3)} g rms in the band; if that is near the sensor's noise the coherence will be low, and a higher level reads better.`}</p>
		{/if}
	</section>
</div>

<style>
	.cols {
		display: grid;
		grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		gap: var(--sp-3);
		align-items: start;
	}

	.sel {
		display: flex;
		flex-direction: column;
		gap: 4px;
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

	.step {
		display: inline-flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px 6px;
	}

	.above td {
		background: var(--above-stripes);
	}

	.levels {
		margin: var(--sp-3) 0 var(--sp-2);
		max-width: 560px;
	}

	.spaced {
		margin-top: var(--sp-3);
	}

	.paths {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-3);
		margin-top: var(--sp-3);
	}

	.saved {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--sp-2) var(--sp-3);
		margin-top: var(--sp-3);
	}

	.saved p {
		flex: 1 1 260px;
		margin: 0;
	}

	.totals {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-2) var(--sp-4);
		margin: var(--sp-3) 0 0;
	}

	.totals dt {
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	.totals dd {
		margin: 0;
		font-size: var(--text-sm);
	}

	.tog {
		margin-top: var(--sp-3);
	}

	.derived {
		margin: var(--sp-3) 0 0;
		color: var(--text-2);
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

	.lead {
		margin: 0 0 var(--sp-3);
	}
</style>
