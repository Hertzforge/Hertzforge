<script lang="ts">
	/**
	 * The test's channels. The channel table (shared by every test type) holds the rows; here each
	 * enabled row has its part in the run: a control row is a control with its weight in the error
	 * and its own gate (or the run's), or is taken out of the controls; a drive row is a drive with its
	 * ceiling in volts peak (no default: it is the amplifier input); a monitor row, and a control row
	 * taken out, is a monitor (measured, with a reference if given one), a limit channel (bounded by
	 * a peak, a running rms, or both) or nothing. Then the run's record.
	 */
	import ChannelTable from '../ChannelTable.svelte';
	import Findings from '../Findings.svelte';
	import NumberField from '../NumberField.svelte';
	import RunRecordEditor from '../RunRecordEditor.svelte';
	import { MAX_CONTROLS, MAX_DRIVES, MAX_LIMITS, setControl, setInputRole, type MtwrInputRole } from './mtwrSetup';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
	}
	let { mt }: Props = $props();

	const d = $derived(mt.setup);
	const locked = $derived(mt.locked);
	const E = $derived(mt.fieldErrors);
	const errs = (k: string) => E[k] ?? [];
	const found = (keys: string[], head: string) => keys.flatMap((k) => errs(k)).map((message) => ({ level: 'error' as const, message: `${head}: ${message}` }));
	const rows = $derived(mt.rows.filter((r) => r.enabled));
	const controlRows = $derived(rows.filter((r) => r.role === 'control'));
	const name = (i: number) => {
		const r = mt.rows.find((x) => x.index === i);
		return r?.description ? `${i}, ${r.description}` : String(i);
	};
	const unit = (i: number) => mt.rows.find((x) => x.index === i)?.units ?? '';
	const ROLE_WORDS: Record<MtwrInputRole, string> = { monitor: 'Monitor', limit: 'Limit', none: 'Not used' };
</script>

<div class="stack">
	<ChannelTable acq={mt.acq} />

	<section class="aq-panel" aria-labelledby="mtwr-ch-title" data-testid="mtwr-channels">
		<div class="aq-head"><h2 id="mtwr-ch-title">The Run's Channels</h2><span class="aq-sub">From the channel table's enabled rows: up to {MAX_CONTROLS} controls, {MAX_DRIVES} drives and {MAX_LIMITS} limit channels.</span></div>

		<div class="aq-group">
			<h3>Controls</h3>
			<p class="aq-lead aq-small">Each control follows its own reference column and is judged on its own rms error against its gate. The weight is its share in the error the law reduces; a gate left on the run's uses the one in Tolerances.</p>
			{#if controlRows.length}
				<table class="aq-table" data-testid="mtwr-controls">
					<thead><tr><th>Channel</th><th>Part</th><th class="num">Weight</th><th class="num">Gate</th></tr></thead>
					<tbody>
						{#each controlRows as r (r.index)}
							{@const ci = d.controls.findIndex((c) => c.channel === r.index)}
							<tr>
								<td>Channel {name(r.index)}</td>
								<td>
									<label class="aq-switch">
										<input type="checkbox" role="switch" aria-checked={ci >= 0} checked={ci >= 0} disabled={locked} onchange={(e) => setControl(d, mt.rows, r.index, e.currentTarget.checked)} data-testid="mtwr-control-{r.index}" aria-label="Channel {r.index} is a control" />
										<span class="track" aria-hidden="true"><span class="thumb"></span></span>
										<span class="word">{ci >= 0 ? 'Control' : 'Not a control'}</span>
									</label>
								</td>
								<td>{#if ci >= 0}<NumberField compact id="mtwr-weight-{ci}" label="Control {r.index} weight" step={0.1} min={0} bind:value={d.controls[ci].weight} errors={errs(`controls.${ci}.weight`)} disabled={locked} testid="mtwr-weight-{r.index}" />{/if}</td>
								<td>
									{#if ci >= 0}
										{@const own = d.controls[ci].gate_pct !== null}
										<div class="cellpair">
											<label class="own"><input type="checkbox" checked={own} disabled={locked} onchange={(e) => (d.controls[ci].gate_pct = e.currentTarget.checked ? d.tolerances.gate_pct : null)} data-testid="mtwr-gate-own-{r.index}" /> Own</label>
											{#if own}
												<NumberField compact id="mtwr-gate-{ci}" label="Control {r.index} gate" unit="%" step={1} min={0} max={100} value={d.controls[ci].gate_pct ?? NaN} onchange={(v) => (d.controls[ci].gate_pct = v ?? NaN)} errors={errs(`controls.${ci}.gate_pct`)} disabled={locked} testid="mtwr-gate-{r.index}" />
											{:else}
												<span class="aq-small aq-muted">The run's, {d.tolerances.gate_pct} %</span>
											{/if}
										</div>
									{/if}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
				{#each d.controls as c, i (c.channel)}
					<Findings items={found([`controls.${i}.weight`, `controls.${i}.gate_pct`], `Control ${c.channel}`)} />
				{/each}
			{/if}
			<Findings items={errs('channels.controls').map((message) => ({ level: 'error' as const, message }))} />
		</div>

		<div class="aq-group">
			<h3>Drives</h3>
			<p class="aq-lead aq-small">Every enabled drive row drives the run, in the table's order. A drive over its ceiling is scaled down to it, and the prediction says beforehand which would be.</p>
			{#if d.drives.length}
				<table class="aq-table" data-testid="mtwr-drives">
					<thead><tr><th>Drive</th><th class="num">Ceiling</th></tr></thead>
					<tbody>
						{#each d.drives as x, i (x.channel)}
							<tr>
								<td>Channel {name(x.channel)}</td>
								<td><NumberField compact id="mtwr-drive-ceil-{i}" label="Drive {x.channel} ceiling" unit="V pk" step={0.5} min={0} max={10} bind:value={x.ceiling_vpk} errors={errs(`drives.${i}.ceiling_vpk`)} disabled={locked} testid="mtwr-drive-ceiling-{i}" /></td>
							</tr>
						{/each}
					</tbody>
				</table>
				{#each d.drives as x, i (x.channel)}
					<Findings items={found([`drives.${i}.ceiling_vpk`], `Drive ${x.channel}`)} />
				{/each}
			{/if}
			<Findings items={errs('channels.drives').map((message) => ({ level: 'error' as const, message }))} />
		</div>

		<div class="aq-group">
			<h3>Monitors and Limits</h3>
			<p class="aq-lead aq-small">A monitor is measured and reported, and judged against a reference column if it has one, but not controlled. A limit channel is watched: over its peak or its running rms bound, the run aborts.</p>
			{#if d.inputs.length}
				<table class="aq-table" data-testid="mtwr-inputs">
					<thead><tr><th>Channel</th><th>Part</th><th class="num">Peak bound</th><th class="num">Running rms bound</th><th class="num">Rms window</th></tr></thead>
					<tbody>
						{#each d.inputs as x (x.channel)}
							<tr>
								<td>Channel {name(x.channel)}</td>
								<td>
									<select class="field sm" aria-label="Channel {x.channel}'s part" value={x.role} disabled={locked} onchange={(e) => setInputRole(d, x.channel, e.currentTarget.value as MtwrInputRole)} data-testid="mtwr-role-{x.channel}">
										{#each ['monitor', 'limit', 'none'] as const as r (r)}<option value={r}>{ROLE_WORDS[r]}</option>{/each}
									</select>
								</td>
								{#if x.role === 'limit'}
									<td>
										<div class="cellpair">
											<label class="own"><input type="checkbox" checked={x.peak !== null} disabled={locked} onchange={(e) => (x.peak = e.currentTarget.checked ? NaN : null)} aria-label="Channel {x.channel} has a peak bound" data-testid="mtwr-limit-peak-on-{x.channel}" /> On</label>
											{#if x.peak !== null}
												<NumberField compact id="mtwr-lim-peak-{x.channel}" label="Channel {x.channel} peak bound" unit={unit(x.channel)} step={1} min={0} value={x.peak} onchange={(v) => (x.peak = v ?? NaN)} errors={errs(`inputs.${x.channel}.peak`)} disabled={locked} testid="mtwr-limit-peak-{x.channel}" />
											{:else}
												<span class="aq-small aq-muted">None</span>
											{/if}
										</div>
									</td>
									<td>
										<div class="cellpair">
											<label class="own"><input type="checkbox" checked={x.running_rms !== null} disabled={locked} onchange={(e) => (x.running_rms = e.currentTarget.checked ? NaN : null)} aria-label="Channel {x.channel} has a running rms bound" data-testid="mtwr-limit-rms-on-{x.channel}" /> On</label>
											{#if x.running_rms !== null}
												<NumberField compact id="mtwr-lim-rms-{x.channel}" label="Channel {x.channel} running rms bound" unit={unit(x.channel)} step={1} min={0} value={x.running_rms} onchange={(v) => (x.running_rms = v ?? NaN)} errors={errs(`inputs.${x.channel}.running_rms`)} disabled={locked} testid="mtwr-limit-rms-{x.channel}" />
											{:else}
												<span class="aq-small aq-muted">None</span>
											{/if}
										</div>
									</td>
									<td><NumberField compact id="mtwr-lim-win-{x.channel}" label="Channel {x.channel} rms window" unit="s" step={0.05} min={0} bind:value={x.rms_window_s} errors={errs(`inputs.${x.channel}.rms_window_s`)} disabled={locked} testid="mtwr-limit-window-{x.channel}" /></td>
								{:else}
									<td colspan="3" class="aq-muted aq-small">{x.role === 'monitor' ? 'Measured; no bound.' : 'Not in the run.'}</td>
								{/if}
							</tr>
						{/each}
					</tbody>
				</table>
				{#each d.inputs.filter((x) => x.role === 'limit') as x (x.channel)}
					<Findings items={found([`inputs.${x.channel}.peak`, `inputs.${x.channel}.running_rms`, `inputs.${x.channel}.rms_window_s`], `Limit channel ${x.channel}`)} />
				{/each}
			{:else}
				<p class="aq-small aq-muted">No row can be a monitor or a limit: switch on a monitor row in the table, or take a control row out of the controls.</p>
			{/if}
			<Findings items={errs('channels.limits').map((message) => ({ level: 'error' as const, message }))} />
		</div>
		<Findings items={errs('channels').map((message) => ({ level: 'error' as const, message }))} />
	</section>
	<RunRecordEditor acq={mt} kept="The setup, the channel table, the log, the reference set's digest, the identification, the prediction, every play's results and the law's calls are still kept." />
</div>

<style>
	.cellpair {
		display: flex;
		align-items: center;
		gap: var(--sp-2);
	}

	.cellpair > :global(.nf) {
		flex: 1;
		min-width: 5rem;
	}

	.own {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		font-size: var(--text-xs);
		white-space: nowrap;
	}

	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}
</style>
