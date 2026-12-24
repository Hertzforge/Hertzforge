<script lang="ts">
	/**
	 * The channels of a Model Finder run: the shared channel table, each drive's ceilings and shaker,
	 * and the response limit of each monitor that has one. Every other enabled input is measured.
	 */
	import ChannelTable from '../ChannelTable.svelte';
	import Findings from '../Findings.svelte';
	import { rowName } from '../mimo/mimoSetup';
	import NumberField from '../NumberField.svelte';
	import { under } from '../setup';
	import { driveIsExample, driveOf } from './finderSetup';
	import { percentWords } from './finderSetup';
	import type { ModelFinderStore } from './finderStore.svelte';

	interface Props {
		finder: ModelFinderStore;
	}
	let { finder }: Props = $props();

	const d = $derived(finder.setup);
	const ch = $derived(finder.channels);
	const locked = $derived(finder.locked);
	const E = $derived(finder.fieldErrors);
	const W = $derived(finder.fieldWarnings);
	const at = (k: string) => E[k] ?? [];
	const said = (k: string) => [...under(E, k).map((message) => ({ level: 'error' as const, message })), ...under(W, k).map((message) => ({ level: 'warning' as const, message }))];
	const FIELDS = ['ceiling_vrms', 'peak_v', 'abort_vrms', 'moving_mass_lb'];
	/** What a drive's fields do not show themselves. */
	const rest = (i: number) => {
		const shown = new Set(FIELDS.flatMap((f) => at(`drive.${i}.${f}`)));
		return said(`drive.${i}`).filter((f) => !shown.has(f.message) && !(W[`drive.${i}.example`] ?? []).includes(f.message));
	};
	const general = $derived([...at('channels'), ...at('setup')].map((message) => ({ level: 'error' as const, message })));
	const inputs = $derived(finder.rows.filter((r) => r.enabled && r.role === 'monitor'));

	/** Set one of a drive's settings; its record is made at the first edit. */
	function set(channel: number, patch: Record<string, unknown>) {
		d.drives[String(channel)] = { ...driveOf(d, channel), ...patch };
	}
	function limit(channel: number, on: boolean) {
		// no value of its own is offered: a limit protects the article, so a person gives it
		if (on) d.limits[String(channel)] = NaN;
		else delete d.limits[String(channel)];
	}
</script>

<div class="stack" data-testid="mf-channels">
	<p class="does" data-testid="mf-does"><strong>The Model Finder shakes the article.</strong> It plays two quiet surveys, then short random bursts that rise step by step toward {percentWords(d.levels.ceiling_percent)} of the highest test you enter. From them it stores a model of how the article responds at each level.</p>
	<p class="aq-small aq-muted aq-lead">Every enabled control row is a control gauge and every enabled drive row a drive. An enabled monitor row is measured, and watched against a limit when it has one.</p>
	<Findings items={general} />
	<ChannelTable acq={finder.acq} />

	<section class="aq-panel" aria-labelledby="mf-drives-t">
		<div class="aq-head"><h2 id="mf-drives-t">Drives</h2><span class="aq-sub">No burst goes over a drive's ceiling. One that would is not played.</span></div>
		{#each ch.drives as r (r.index)}
			{@const s = driveOf(d, r.index)}
			<div class="aq-group">
				<h3>{r.index}, {rowName(r)}{#if driveIsExample(d, r.index)} <span class="example" data-testid="mf-drive-{r.index}-example">Example, Not Yet Set</span>{/if}</h3>
				{#if driveIsExample(d, r.index)}<p class="aq-small">Set these for your amplifier and shaker. <button class="btn sm" disabled={locked} onclick={() => set(r.index, {})}>These Are My Values</button></p>{/if}
				<div class="aq-fields">
					<NumberField id="mf-d{r.index}-c" label="Ceiling" unit="V rms" value={s.ceiling_vrms} onchange={(v) => set(r.index, { ceiling_vrms: v })} errors={at(`drive.${r.index}.ceiling_vrms`)} disabled={locked} testid="mf-drive-{r.index}-ceiling" />
					<NumberField id="mf-d{r.index}-p" label="Peak" unit="V" value={s.peak_v} onchange={(v) => set(r.index, { peak_v: v })} errors={at(`drive.${r.index}.peak_v`)} disabled={locked} />
					<NumberField id="mf-d{r.index}-a" label="Abort" unit="V rms" value={s.abort_vrms} nullable="No abort" fallback={2 * s.ceiling_vrms} onchange={(v) => set(r.index, { abort_vrms: v })} errors={at(`drive.${r.index}.abort_vrms`)} disabled={locked} />
					<NumberField id="mf-d{r.index}-m"  label="Moving mass" unit="lb" help={s.moving_mass_lb ? undefined : '0 is not stated.'} value={s.moving_mass_lb} onchange={(v) => set(r.index, { moving_mass_lb: v })} errors={at(`drive.${r.index}.moving_mass_lb`)} disabled={locked} />
				</div>
				<details>
					<summary>Shaker Record{s.shaker_text.trim() ? '' : ': None, So Force, Velocity and Stroke Are Not Checked'}</summary>
					<textarea class="field" rows="4" aria-label="Shaker record of drive {r.index}, as JSON" value={s.shaker_text} oninput={(e) => set(r.index, { shaker_text: e.currentTarget.value })} disabled={locked}></textarea>
				</details>
				<Findings items={rest(r.index)} />
			</div>
		{:else}<p class="aq-small aq-muted">No drive row is on.</p>{/each}
		<div class="aq-fields mass"><NumberField id="mf-mass" label="Test article mass" unit="lb" bind:value={d.article_mass_lb} errors={at('channels.article_mass_lb')} disabled={locked} help={d.article_mass_lb ? 'Shared across the shakers for their ratings.' : '0 is not stated. Shared across the shakers for their ratings.'} /></div>
	</section>

	<section class="aq-panel" aria-labelledby="mf-limits-t" data-testid="mf-limits">
		<div class="aq-head"><h2 id="mf-limits-t">Response Limits</h2><span class="aq-sub">A PSD ceiling at full level. The controls are watched against the tests themselves.</span></div>
		{#each inputs as r (r.index)}
			{@const on = String(r.index) in d.limits}
			<div class="lim">
				<label class="aq-switch" for="mf-l{r.index}-on">
					<input id="mf-l{r.index}-on" type="checkbox" role="switch" checked={on} disabled={locked} onchange={(e) => limit(r.index, e.currentTarget.checked)} data-testid="mf-limit-{r.index}-on" />
					<span class="track" aria-hidden="true"><span class="thumb"></span></span>
					<span>{r.index}, {rowName(r)}</span>
					<span class="word">{on ? 'Limited' : 'Measured Only'}</span>
				</label>
				{#if on}<NumberField id="mf-l{r.index}" label="Ceiling" unit="{r.units}²/Hz" bind:value={d.limits[String(r.index)]} errors={at(`limit.${r.index}.ceiling`)} warnings={under(W, `limit.${r.index}.ceiling`)} disabled={locked} testid="mf-limit-{r.index}" />{/if}
			</div>
		{:else}<p class="aq-small aq-muted">No monitor row is on.</p>{/each}
	</section>
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	p {
		margin: 0;
	}

	.does {
		padding: var(--sp-2) var(--sp-3);
		font-size: var(--text-sm);
		color: var(--text-1);
		background: var(--bg-2);
		border: 1px solid var(--line-2);
		border-radius: var(--radius-md);
	}

	.example {
		padding: 1px 6px;
		font-size: var(--text-2xs);
		color: var(--text-1);
		border: 1px dashed var(--line-3);
		border-radius: var(--radius-sm);
	}

	details {
		margin-top: var(--sp-2);
		font-size: var(--text-sm);
		color: var(--text-2);
	}

	textarea {
		width: 100%;
		height: auto;
		margin-top: var(--sp-1);
		font-family: var(--font-mono);
		font-size: var(--text-xs);
	}

	.mass {
		margin-top: var(--sp-3);
	}

	.lim {
		display: flex;
		flex-wrap: wrap;
		gap: var(--sp-3);
		align-items: center;
		min-height: 44px;
	}
</style>
