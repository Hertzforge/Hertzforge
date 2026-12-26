<script lang="ts">
	/**
	 * The reference set and how it is conditioned. A set is made on the analysis side (the drive
	 * converter's reference mode writes it in engineering units) and imported here by its path: the
	 * control service reads and checks it, and keeps it by its digest. The screen shows its rate, its
	 * length and each column's unit, peak and rms; each column goes to a control, a monitor or
	 * nothing, offered by name and never by its place in the set. The run's rate is the set's. The conditioning
	 * the service applies before the first play: the mean removed, an optional high-pass, the ends
	 * fixed at rest, and the quiet lead-in and lead-out around the record.
	 */
	import { formatNumber } from '$lib/viz/format';
	import Findings from '../Findings.svelte';
	import NumberField from '../NumberField.svelte';
	import { assignColumn, feeds, rowPlace } from './mtwrSetup';
	import type { MimoTwrStore } from './mtwrStore.svelte';

	interface Props {
		mt: MimoTwrStore;
	}
	let { mt }: Props = $props();

	const d = $derived(mt.setup);
	const set = $derived(mt.reference);
	const locked = $derived(mt.locked);
	const E = $derived(mt.fieldErrors);
	const errs = (k: string) => E[k] ?? [];
	const list = (k: string) => errs(k).map((message) => ({ level: 'error' as const, message }));
	let path = $state('');

	const name = (i: number) => {
		const r = mt.rows.find((x) => x.index === i);
		const place = rowPlace(r);
		return [String(i), r?.description, place && place !== r?.description?.trim() ? `at ${place}` : ''].filter(Boolean).join(', ');
	};
	const fed = $derived(feeds(d, mt.rows));
	const targets = $derived([...d.controls.map((c) => ({ channel: c.channel, words: `Control ${name(c.channel)}` })), ...d.inputs.filter((x) => x.role === 'monitor').map((x) => ({ channel: x.channel, words: `Monitor ${name(x.channel)}` }))]);
	const seconds = $derived(set ? set.frames / set.rate_hz : null);

	async function bring() {
		if (!path.trim()) return;
		if (await mt.importReference(path)) path = '';
	}
</script>

<div class="stack">
	<section class="aq-panel" aria-labelledby="mtwr-ref-title" data-testid="mtwr-reference">
		<div class="aq-head"><h2 id="mtwr-ref-title">Reference Set</h2><span class="aq-sub">One column a channel, in engineering units, at one rate. Made on the analysis side.</span></div>
		<form
			class="import"
			onsubmit={(e) => {
				e.preventDefault();
				void bring();
			}}
		>
			<label class="lbl" for="mtwr-ref-path">The set's path on the computer that runs the test</label>
			<div class="row">
				<input id="mtwr-ref-path" class="field" type="text" placeholder="/path/to/reference" bind:value={path} disabled={locked || !mt.connected} data-testid="mtwr-ref-path" />
				<button class="btn" type="submit" disabled={locked || !mt.connected || !path.trim() || mt.busy === 'Import Reference'} data-testid="mtwr-ref-import">{d.reference.sha256 ? 'Import Another' : 'Import'}</button>
			</div>
		</form>
		<Findings items={list('reference.sha256')} testid="mtwr-ref-findings" />

		{#if set}
			<dl class="facts" data-testid="mtwr-ref-facts">
				<div><dt>Rate</dt><dd class="num">{formatNumber(set.rate_hz, 6)} Hz</dd></div>
				<div><dt>Length</dt><dd class="num">{set.frames} frames, {formatNumber(seconds ?? 0, 4)} s</dd></div>
				<div><dt>Columns</dt><dd class="num">{set.columns.length}</dd></div>
				<div><dt>Digest</dt><dd class="num" title={set.sha256}>{set.sha256.slice(0, 12)}</dd></div>
				<div class="wide"><dt>From</dt><dd class="path">{set.path}</dd></div>
			</dl>

			<div class="aq-group">
				<h3>Columns</h3>
				<p class="aq-lead aq-small">Every control needs a column; a monitor may have one. A column given to nothing is not played.</p>
				<table class="aq-table" data-testid="mtwr-columns">
					<thead><tr><th>Column</th><th>Unit</th><th class="num">Peak</th><th class="num">Rms</th><th>Channel</th></tr></thead>
					<tbody>
						{#each d.reference.columns as c (c.column)}
							{@const facts = set.columns.find((x) => x.name === c.column)}
							<tr>
								<td>{c.column}</td>
								<td>{facts?.unit ?? ''}</td>
								<td class="num">{facts ? formatNumber(facts.peak, 4) : ''}</td>
								<td class="num">{facts ? formatNumber(facts.rms, 4) : ''}</td>
								<td>
									<select class="field sm" aria-label="Column {c.column}'s channel" value={c.channel === null ? '' : String(c.channel)} disabled={locked} onchange={(e) => assignColumn(d, c.column, e.currentTarget.value === '' ? null : Number(e.currentTarget.value))} data-testid="mtwr-column-{c.column}">
										<option value="">Nothing</option>
										{#each targets as t (t.channel)}<option value={String(t.channel)}>{t.words}</option>{/each}
									</select>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
				<Findings items={list('reference.columns')} />
			</div>
			<div class="aq-group">
				<h3>What Feeds Each Control</h3>
				<table class="aq-table" data-testid="mtwr-feeds">
					<thead><tr><th>Control</th><th>Column</th></tr></thead>
					<tbody>
						{#each fed as f (f.channel)}
							<tr data-testid="mtwr-feed-{f.channel}">
								<td>{name(f.channel)}</td>
								<td>{f.column ?? 'No column'}{#if f.differs}<strong>. Check: this column is named for another place than this control.</strong>{/if}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{:else if d.reference.sha256}
			<p class="aq-small" data-testid="mtwr-ref-unknown">This setup names a reference set (digest {d.reference.sha256.slice(0, 12)}) that was not imported on this screen. Import it again to see its columns.</p>
		{/if}
		<div class="aq-fields">
			<div class="tf">
				<span class="lbl">The run's rate</span>
				<span class="num" data-testid="mtwr-rate">{Number.isFinite(d.fs_hz) ? `${formatNumber(d.fs_hz, 6)} Hz` : '-'}</span>
				<span class="aq-small aq-muted">The set's rate: a set at another rate is resampled on the analysis side.</span>
			</div>
		</div>
		<Findings items={list('fs_hz')} />
	</section>

	<section class="aq-panel" aria-labelledby="mtwr-cond-title" data-testid="mtwr-conditioning">
		<div class="aq-head"><h2 id="mtwr-cond-title">Conditioning</h2><span class="aq-sub">Applied by the control service to every column before the first play.</span></div>
		<div class="aq-fields">
			<label class="aq-switch">
				<input type="checkbox" role="switch" aria-checked={d.conditioning.remove_mean} bind:checked={d.conditioning.remove_mean} disabled={locked} data-testid="mtwr-remove-mean" />
				<span class="track" aria-hidden="true"><span class="thumb"></span></span>
				<span class="word">Remove each column's mean</span>
			</label>
			<label class="aq-switch">
				<input type="checkbox" role="switch" aria-checked={d.conditioning.fix_ends} bind:checked={d.conditioning.fix_ends} disabled={locked} data-testid="mtwr-fix-ends" />
				<span class="track" aria-hidden="true"><span class="thumb"></span></span>
				<span class="word">Fix the ends at rest</span>
			</label>
		</div>
		<div class="aq-fields">
			<NumberField id="mtwr-highpass" label="High-pass corner" unit="Hz" nullable="None" fallback={0.5} step={0.1} min={0} bind:value={d.conditioning.highpass_hz} errors={errs('conditioning.highpass_hz')} help="Takes out a drift the structure cannot follow. None keeps every frequency." disabled={locked} testid="mtwr-highpass" />
			<NumberField id="mtwr-lead-in" label="Quiet lead-in" unit="s" step={0.1} min={0} bind:value={d.conditioning.lead_in_s} errors={errs('conditioning.lead_in_s')} help="Rest before the record, so the structure starts still." disabled={locked} testid="mtwr-lead-in" />
			<NumberField id="mtwr-lead-out" label="Quiet lead-out" unit="s" step={0.1} min={0} bind:value={d.conditioning.lead_out_s} errors={errs('conditioning.lead_out_s')} help="Rest after the record, so the structure ends still." disabled={locked} testid="mtwr-lead-out" />
		</div>
	</section>
</div>

<style>
	.stack {
		display: flex;
		flex-direction: column;
		gap: var(--sp-3);
		min-width: 0;
	}

	.import {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin-bottom: var(--sp-2);
	}

	.row {
		display: flex;
		gap: var(--sp-2);
	}

	.row .field {
		flex: 1;
		min-width: 0;
	}

	.lbl {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.facts {
		display: grid;
		grid-template-columns: repeat(4, minmax(0, 1fr));
		gap: var(--sp-2) var(--sp-3);
		margin: var(--sp-2) 0;
	}

	.facts div {
		display: flex;
		flex-direction: column;
		min-width: 0;
	}

	.facts .wide {
		grid-column: 1 / -1;
	}

	.facts dt {
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.facts dd {
		margin: 0;
		font-size: var(--text-sm);
	}

	.path {
		overflow-wrap: anywhere;
	}

	.tf {
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
</style>
