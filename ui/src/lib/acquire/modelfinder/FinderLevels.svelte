<script lang="ts">
	/**
	 * How high the climb goes and what it costs the article, before anything is driven: the ladder
	 * and its ceiling, the plan against time, each row's response, time and exposure against the
	 * budget, and the three protections. Every number of the plan is the service's. A ceiling over
	 * 75 percent is raised on the applied setup by a person, with a reason.
	 */
	import SpectrumPane from '$lib/viz/SpectrumPane.svelte';
	import { timeWords } from '$lib/model/modelWords';
	import Findings from '../Findings.svelte';
	import NumberField from '../NumberField.svelte';
	import { under } from '../setup';
	import { db } from '../words';
	import FinderProtections from './FinderProtections.svelte';
	import FinderTypedCeiling from './FinderTypedCeiling.svelte';
	import { parseLadder, SETUP_CEILING_MAX } from './finderSetup';
	import type { ModelFinderStore } from './finderStore.svelte';
	import { controlTable, planView } from './finderViews';
	import { budgetFrom, dateWords, FINDER_PART_WORDS } from './finderWords';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();

	const l = $derived(finder.setup.levels);
	const locked = $derived(finder.locked);
	const E = $derived(finder.fieldErrors);
	const plan = $derived(finder.plan);
	const drawn = $derived(plan ? planView(plan) : null);
	const over = $derived(!!plan && plan.budget_s !== null && plan.ceiling_s > plan.budget_s);
	const raised = $derived(finder.setupStatus === 'applied' ? (finder.now?.ceiling ?? null) : null);
	/** The ceiling in force: one a person set on the applied setup, else the draft's. */
	const inForce = $derived(raised?.changed ? raised.percent : l.ceiling_percent);
	const offered = $derived([...new Set([50, SETUP_CEILING_MAX, ...(raised?.changed ? [raised.percent] : [])])].sort((a, b) => a - b));
	function pick(c: number) {
		// the draft already says this one and a person set another: only a person's word sets it back
		if (raised?.changed && c === l.ceiling_percent) [percent, raising] = [c, true];
		else if (c <= SETUP_CEILING_MAX) l.ceiling_percent = c;
	}
	const gate = $derived(finder.setting);
	const shown = $derived(new Set(['ceiling_percent', 'ladder_db', 'burst_frames', 'growth_cap_db', 'gauge_drop_db', 'exposure_budget_s'].flatMap((f) => E[`levels.${f}`] ?? [])));
	const said = $derived([...under(E, 'levels').filter((m) => !shown.has(m)).map((message) => ({ level: 'error' as const, message })), ...under(finder.fieldWarnings, 'levels').filter((m) => !(finder.fieldWarnings['levels.ladder_db'] ?? []).includes(m)).map((message) => ({ level: 'warning' as const, message }))]);
	const controls = $derived(plan ? controlTable(plan) : null);

	let typed = $state<string | null>(null);
	const ladder = $derived(typed ?? l.ladder_db.join(', '));

	/** This station is armed only with a ceiling a person typed for the article. */
	const typing = $derived(!!finder.now?.ceiling.needed && finder.runsHere?.allowed !== false);
	let raising = $state(false);
	let percent = $state(100);
	let reason = $state('');
	async function raise() {
		if (await finder.setCeiling(percent, reason)) {
			raising = false;
			reason = '';
		}
	}
</script>

<div class="cols" data-testid="mf-levels">
	<div class="col">
		<section class="aq-panel" aria-labelledby="mf-ladder-t">
			<div class="aq-head"><h2 id="mf-ladder-t">Levels</h2><span class="aq-sub">Short random bursts, each shaped from the one before.</span></div>
			<div class="aq-group">
				<h3>Ceiling</h3>
				<div class="row">
					<div class="aq-seg" role="radiogroup" aria-label="Ceiling, percent of the highest test">
						{#each offered as c (c)}<button role="radio" aria-checked={inForce === c} disabled={locked} onclick={() => pick(c)} data-testid="mf-ceiling-{c}">{c}%</button>{/each}
					</div>
					<NumberField id="mf-ceiling" label="Percent of the highest test" unit="%" min={1} max={SETUP_CEILING_MAX} value={inForce} onchange={(v) => (l.ceiling_percent = v)} errors={E['levels.ceiling_percent'] ?? []} disabled={locked} testid="mf-ceiling" />
				</div>
				{#if raised?.changed}
					<p class="who" data-testid="mf-ceiling-changed">The applied setup's ceiling is {raised.percent}%, set by {raised.changed.by}, {dateWords(raised.changed.at_unix)}: {raised.changed.reason}</p>
				{/if}
				{#if typing}
					<p class="aq-small aq-muted">The climb plays no higher than the ceiling typed for this article, below.</p>
				{:else if raising}
					<form class="raise" onsubmit={(e) => { e.preventDefault(); void raise(); }}>
						<NumberField id="mf-raise" label="Ceiling for this run" unit="%" min={1} max={100} bind:value={percent} testid="mf-raise-percent" />
						<div class="why"><label for="mf-raise-why">Why? Kept in the record, with the name of this seat. Give your own name here if others use it.</label><input id="mf-raise-why" class="field" bind:value={reason} autocomplete="off" data-testid="mf-raise-why" /></div>
						<div class="row"><button class="btn sm" type="submit" disabled={!reason.trim() || !gate.enabled || !Number.isFinite(percent)} data-testid="mf-raise-confirm">Set the Ceiling</button><button class="btn sm ghost" type="button" onclick={() => (raising = false)}>Leave It</button></div>
					</form>
				{:else}
					<div class="row"><button class="btn sm" class:off={!gate.enabled} aria-disabled={!gate.enabled} title={gate.reason ?? 'Set the ceiling of the applied setup, up to 100%. It asks why.'} onclick={() => { if (gate.enabled) raising = true; }} data-testid="mf-raise">Set Above {SETUP_CEILING_MAX}%</button><span class="aq-small aq-muted">{gate.enabled ? "A person's choice, for this run." : gate.reason}</span></div>
				{/if}
			</div>
			{#if typing}<FinderTypedCeiling {finder} />{/if}
			<div class="aq-group">
				<h3>Climb</h3>
				<div class="tf">
					<label for="mf-ladder">Levels, dB from the ceiling, rising</label>
					<input id="mf-ladder" class="field num" value={ladder} disabled={locked} autocomplete="off" oninput={(e) => { typed = e.currentTarget.value; l.ladder_db = parseLadder(typed); }} onblur={() => { if (l.ladder_db.every(Number.isFinite)) typed = null; }} data-testid="mf-ladder" />
					<Findings items={[...(E['levels.ladder_db'] ?? []).map((message) => ({ level: 'error' as const, message })), ...(finder.fieldWarnings['levels.ladder_db'] ?? []).map((message) => ({ level: 'warning' as const, message }))]} />
				</div>
				<div class="aq-fields">
					<NumberField id="mf-frames" label="Burst length" unit="frames" integer min={8} max={1024} bind:value={l.burst_frames} errors={E['levels.burst_frames'] ?? []} disabled={locked} testid="mf-frames" />
					<NumberField id="mf-growth"  label="Growth beyond the step" unit="dB" help="How much more than the step itself a gauge may be expected to rise before the drive is lowered for it." min={0} max={20} bind:value={l.growth_cap_db} errors={E['levels.growth_cap_db'] ?? []} disabled={locked} testid="mf-growth" />
					<NumberField id="mf-drop" label="Gauge drop" unit="dB" help="A limit gauge that has fallen off protects nothing, and a control gauge that has makes the next level too high. When either reads this far under its prediction, the run holds and climbs no higher." min={3} max={20} bind:value={l.gauge_drop_db} errors={E['levels.gauge_drop_db'] ?? []} disabled={locked} testid="mf-drop" />
					<NumberField id="mf-budget"  label="Exposure budget at the ceiling" unit="s" nullable="Three times the plan" help="Time at lower levels counts as the shorter time at the ceiling that carries the same power." fallback={120} bind:value={l.exposure_budget_s} errors={E['levels.exposure_budget_s'] ?? []} disabled={locked} testid="mf-budget" />
				</div>
				<p class="aq-small aq-muted aq-lead">After a step that depends on level, the run adds a half step by itself. After an abrupt one it holds for a person. Neither is in the plan.</p>
			</div>
			<Findings items={said} testid="mf-levels-said" />
		</section>
		<section class="aq-panel" aria-labelledby="mf-prot-t">
			<div class="aq-head"><h2 id="mf-prot-t">Protections</h2><span class="aq-sub">On for every new setup.</span></div>
			<FinderProtections {finder} edit />
		</section>
	</div>

	<div class="col">
		<section class="aq-panel" aria-labelledby="mf-does-t">
			<div class="aq-head"><h2 id="mf-does-t">What the Run Does</h2></div>
			{#if drawn && plan}
				<div class="plot" data-testid="mf-plan-plot"><SpectrumPane view={drawn.view} styles={drawn.styles} yFixed={drawn.y} showTitle={false} minHeight={210} wheelNeedsKey /></div>
				<p class="aq-small aq-muted">Against the highest test. The noise floor comes first, with the drives at zero. The climb never enters the shaded region over the ceiling.</p>
			{:else}<p class="aq-small aq-muted">{finder.checking ? 'Checking the setup.' : finder.acq.tableDirty ? 'The channel table has edits. Apply Setup sends them, and the plan is shown then.' : 'The plan is shown once the setup has no errors.'}</p>{/if}
		</section>
		<section class="aq-panel" aria-labelledby="mf-sees-t">
			<div class="aq-head"><h2 id="mf-sees-t">What the Article Sees</h2><span class="aq-sub">Response against the highest test, and the seconds at the ceiling that carry the same power.</span></div>
			{#if plan}
				<div class="scroll">
					<table class="aq-table" data-testid="mf-plan">
						<thead><tr><th>Stage</th><th class="num">Level</th><th class="num">Response</th><th class="num">Time</th><th class="num">At Ceiling</th></tr></thead>
						<tbody>
							{#each plan.rows as r, i (i)}
								<tr><td>{FINDER_PART_WORDS[r.part]}</td><td class="num">{r.level_db !== null ? db(r.level_db ?? 0, 1) : '-'}</td><td class="num">{r.response_percent.toFixed(0)}% ({db(r.response_db)})</td><td class="num">{timeWords(r.time_s)}</td><td class="num">{timeWords(r.ceiling_s)}</td></tr>
							{/each}
							<tr class="total"><td colspan="3">Total</td><td class="num" data-testid="mf-plan-time">{timeWords(plan.time_s)}</td><td class="num" data-testid="mf-plan-ceiling">{timeWords(plan.ceiling_s)}</td></tr>
						</tbody>
					</table>
				</div>
				{#if controls?.rows.length}
					<h3 id="mf-gauges-t">At Each Control Gauge, rms</h3>
					<div class="scroll">
						<table class="aq-table by-gauge" aria-labelledby="mf-gauges-t" data-testid="mf-plan-gauges">
							<thead><tr><th scope="col">Gauge</th>{#each controls.levels as l (l)}<th scope="col" class="num">{l}</th>{/each}</tr></thead>
							<tbody>{#each controls.rows as g (g.channel)}<tr><th scope="row">{g.label ? `${g.channel}, ${g.label}` : `Channel ${g.channel}`}{g.unit ? ` (${g.unit})` : ''}</th>{#each g.rms as v, i (i)}<td class="num">{v === null ? '-' : Number(v.toPrecision(3))}</td>{/each}</tr>{/each}</tbody>
						</table>
					</div>
				{/if}
				<p class="aq-small" data-testid="mf-plan-budget">{over ? `The plan needs ${timeWords(plan.ceiling_s)} at the ceiling and the budget is ${timeWords(plan.budget_s)}. The climb ends at the last level that fits.` : plan.budget_s === null ? 'The exposure budget is not known.' : `Within the budget of ${timeWords(plan.budget_s)} at the ceiling, ${budgetFrom(plan)}.`}</p>
				<p class="aq-small" data-testid="mf-plan-longest">The closing survey is taken again while the article is still coming back, so the run may drive for up to {timeWords(plan.longest_s)}.</p>
				{#if plan.monitors_without_limit.length}<p class="aq-small">Measured with no limit: {plan.monitors_without_limit.length === 1 ? 'channel' : 'channels'} {plan.monitors_without_limit.join(', ')}.</p>{/if}
			{:else}<p class="aq-small aq-muted">Nothing to show yet.</p>{/if}
		</section>
	</div>
</div>

<style>
	.cols {
		display: grid;
		grid-template-columns: minmax(300px, 1fr) minmax(0, 1.4fr);
		gap: var(--sp-3);
		align-items: start;
	}

	.col {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.row {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-3);
		align-items: center;
		margin-top: var(--sp-2);
	}

	.tf,
	.why,
	.raise {
		display: flex;
		flex-direction: column;
		gap: 4px;
	}

	.raise {
		gap: var(--sp-2);
		margin-top: var(--sp-2);
	}

	.tf {
		margin-bottom: var(--sp-3);
	}

	label {
		font-size: var(--text-xs);
		font-weight: var(--weight-medium);
		color: var(--text-2);
	}

	.btn.off {
		opacity: 0.55;
		cursor: default;
	}

	.plot {
		display: flex;
		flex-direction: column;
		height: 300px;
	}

	.scroll {
		overflow-x: auto;
	}

	/* names and units keep their own letters */
	.by-gauge th {
		text-transform: none;
	}

	h3 {
		margin: var(--sp-3) 0 var(--sp-1);
		font-size: var(--text-sm);
		font-weight: var(--weight-strong);
	}

	/* the gauge stays in view when a long climb is read across */
	.by-gauge th:first-child {
		position: sticky;
		left: 0;
		background: var(--bg-1);
	}

	.by-gauge tbody th {
		padding: 4px 6px;
		font-size: inherit;
		letter-spacing: normal;
		border-bottom-color: var(--line-1);
		font-weight: var(--weight-regular);
		color: var(--text-1);
		text-align: left;
	}

	td.num {
		white-space: nowrap;
	}

	.total td {
		font-weight: var(--weight-strong);
		border-top: 1px solid var(--line-3);
	}

	p {
		margin: var(--sp-2) 0 0;
	}

	.who {
		font-size: var(--text-xs);
		color: var(--text-1);
	}

	@container workspace (max-width: 1296px) {
		.cols {
			grid-template-columns: minmax(0, 1fr);
		}
	}
</style>
