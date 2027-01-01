<script lang="ts">
	/**
	 * The run in numbers, in the dock: the tone's frequency, direction and sweep rate, the passes or
	 * steps done, the level, the notch (the reference held down, the drive vector cut) and whether the run is held; the readings across the
	 * shakers (shown, never judged); then per control its amplitude against its reference, its error
	 * and its phase error and any notch depth; per limit channel its margin to its bound; per drive
	 * its amplitude and phase as played. After the run, how it ended, what tripped, and per limit
	 * channel its worst margin and the time the notch was in. Every number
	 * is the service's.
	 */
	import type { MimoSineLiveHead, MimoSineReport, MimoSineState } from '$lib/protocol/mimoSine';
	import { formatNumber } from '$lib/viz/format';
	import { NUMBERS, type ChannelNames } from '../controlNames';
	import { clock, db } from '../words';
	import { armingWords } from '$lib/acquire/stationNow.svelte';
	import { hz, MSINE_OUTCOME_WORDS, MSINE_PHASE_WORDS, MSINE_TRIP_WORDS, msineTripFacts, notchWords, readingsWords } from './msineWords';

	interface Props {
		status: MimoSineState | null;
		live: MimoSineLiveHead | null;
		/** The finished run's report: each limit channel's worst margin and the time the notch was in. */
		report?: MimoSineReport | null;
		/** The table's names beside the channels' numbers. */
		names?: ChannelNames;
		compact?: boolean;
	}
	let { status, live, names = NUMBERS, report = null, compact = false }: Props = $props();

	const n = (v: number | null | undefined, sig = 4) => (v === null || v === undefined || !Number.isFinite(v) ? '-' : formatNumber(v, sig));
	const rate = $derived.by(() => {
		const oct = live?.sweep_rate_oct_per_min;
		if (typeof oct === 'number') return `${n(Math.abs(oct), 3)} oct/min`;
		const lin = live?.sweep_rate_hz_per_s;
		if (typeof lin === 'number') return `${n(Math.abs(lin), 3)} Hz/s`;
		return null;
	});
	const progress = $derived.by(() => {
		const s = live ?? status;
		if (s?.sweeps) return `Sweep ${s.sweeps.done}${s.sweeps.of !== null ? ` of ${s.sweeps.of}` : ''}`;
		if (s?.steps) return `Step ${s.steps.done} of ${s.steps.of}`;
		return null;
	});
	const holdWords = $derived.by(() => {
		if (live?.held ?? status?.held) return 'Held on command';
		if (live?.request_held ?? status?.request_held) return 'Held or slowed at the law\'s request';
		if (live?.request && !live.request.granted) return `The law asks to ${live.request.kind === 'hold' ? 'hold' : 'slow'} the sweep; not acted on`;
		return null;
	});
	const notchIn = $derived(live?.notch ?? status?.notch ?? false);
	const depth = $derived(Math.max(0, ...(live?.controls ?? []).map((c) => c.notch_depth_db)));
	const notch = $derived(notchWords(notchIn, live?.notch_scale ?? status?.notch_scale, depth));
	const readings = $derived(readingsWords(live?.readings));
	const end = $derived(status?.state === 'finished' ? status.end : null);
	/** What the run is doing before the tone drives at the schedule (identification, the coherence check): the card read only dashes there. */
	const before = $derived.by(() => {
		const waits = armingWords(status?.state);
		if (waits) return waits;
		if (!status || !(status.state === 'running' || status.state === 'armed') || status.phase === 'engaged' || status.phase === 'full_level') return null;
		const word = MSINE_PHASE_WORDS[status.phase] ?? status.phase;
		// The time at the rate the station runs: the setup's estimate is at the rate asked (HMI pass, 2026-12-14).
		const at = status.grid?.actual ? ` at ${hz(status.grid.fs_hz)}` : '';
		return status.phase === 'sysid' && status.identification_s ? `${word}: about ${clock(status.identification_s)}${at}` : word;
	});
	/** The unit every row shares, said once in the heading; null where the rows' units differ. */
	const shared = (rows: { unit: string }[] | undefined) => (rows?.length && rows.every((r) => r.unit === rows[0].unit) ? rows[0].unit : null);
	const ctlUnit = $derived(shared(live?.controls));
	const limUnit = $derived(shared(live?.limits));
</script>

<div class="card" class:compact data-testid="msine-level-card">
	{#if before}<p class="before" role="status" data-testid="msine-phase-now">{before}</p>{/if}
	<dl class="head">
		<div><dt>Frequency</dt><dd class="num big" data-testid="msine-frequency">{hz(live?.frequency_hz ?? status?.frequency_hz)}</dd></div>
		<div><dt>Level</dt><dd class="num">{db(live?.level_db ?? status?.level_db ?? null)}</dd></div>
		{#if (live?.direction ?? status?.direction) && rate && !end}<div><dt>Sweep</dt><dd class="num">{live?.direction ?? status?.direction}, {rate}</dd></div>{/if}
		{#if progress}<div><dt>Progress</dt><dd class="num">{progress}</dd></div>{/if}
		<div><dt>Notch</dt><dd class="num" class:warn={notchIn} data-testid="msine-notch">{notch}</dd></div>
		{#if holdWords}<div><dt>Hold</dt><dd data-testid="msine-hold">{holdWords}</dd></div>{/if}
		{#if live?.alarm ?? status?.alarm}<div><dt>Alarm</dt><dd class="warn">A control is outside its alarm band</dd></div>{/if}
	</dl>

	{#if readings.length && live}
		<dl class="readings" data-testid="msine-readings">
			{#each readings as r (r.label)}<div title={r.help}><dt>{r.label}</dt><dd class="num">{r.value}</dd></div>{/each}
		</dl>
	{/if}

	{#if live?.controls.length && !compact}
		<!-- Units sit under each heading so a number never wraps away from its unit; where the
		     channels' units differ, each value carries its own. A narrow dock puts each control's
		     phase error and notch on a second line, under the headings that say so. -->
		<div class="tables">
			<table class="lt ctl" data-testid="msine-controls-table">
				<thead>
					<tr>
						<th class="c-id">Control</th>
						<th class="num c-m">Measured{#if ctlUnit}<span class="u">{ctlUnit} pk</span>{/if}</th>
						<th class="num c-r">Reference{#if ctlUnit}<span class="u">{ctlUnit} pk</span>{/if}</th>
						<th class="num c-e">Error<span class="u">dB</span></th>
						<th class="num c-p">Phase Error<span class="u">deg</span></th>
						<th class="num c-n">Notch<span class="u">dB</span></th>
					</tr>
				</thead>
				<tbody>
					{#each live.controls as c (c.channel)}
						<tr>
							<td class="c-id" title={c.description}>{names.of(c.channel)}</td>
							<td class="num c-m">{n(c.amplitude)}{#if !ctlUnit}&nbsp;{c.unit}{/if}</td>
							<td class="num c-r">{n(c.reference)}{#if !ctlUnit}&nbsp;{c.unit}{/if}</td>
							<td class="num c-e">{c.error_db === null ? '-' : n(c.error_db, 3)}</td>
							<td class="num c-p">{c.phase_error_deg === null ? '-' : n(c.phase_error_deg, 3)}</td>
							<td class="num c-n">{c.notch_depth_db > 0 ? n(c.notch_depth_db, 3) : '-'}</td>
						</tr>
					{/each}
				</tbody>
			</table>
			{#if live.limits.length}
				<table class="lt" data-testid="msine-limits-table">
					<thead><tr><th>Limit</th><th class="num">Measured{#if limUnit}<span class="u">{limUnit} pk</span>{/if}</th><th class="num">Bound{#if limUnit}<span class="u">{limUnit} pk</span>{/if}</th><th class="num">Margin<span class="u">dB</span></th></tr></thead>
					<tbody>
						{#each live.limits as l (l.channel)}
							<tr><td title={l.description}>{names.of(l.channel)}</td><td class="num">{n(l.amplitude)}{#if !limUnit}&nbsp;{l.unit}{/if}</td><td class="num">{n(l.bound)}{#if !limUnit}&nbsp;{l.unit}{/if}</td><td class="num">{l.margin_db === null ? '-' : n(l.margin_db, 3)}</td></tr>
						{/each}
					</tbody>
				</table>
			{/if}
			<table class="lt" data-testid="msine-drives-table">
				<thead><tr><th>Drive</th><th class="num">Amplitude<span class="u">V pk</span></th><th class="num">Phase<span class="u">deg</span></th><th class="num">Ceiling<span class="u">V pk</span></th></tr></thead>
				<tbody>
					{#each live.drives as x (x.channel)}
						<tr><td>{names.of(x.channel)}</td><td class="num">{n(x.vpk)}</td><td class="num">{n(x.phase_deg, 3)}</td><td class="num">{n(x.ceiling_vpk, 3)}</td></tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}

	{#if end}
		<div class="end" data-testid="msine-end">
			<p><strong>{MSINE_OUTCOME_WORDS[end.outcome] ?? end.outcome}</strong>{end.trip ? `: ${MSINE_TRIP_WORDS[end.trip.kind]}` : ''}</p>
			{#if end.trip}
				<dl>
					{#each msineTripFacts(end.trip, names.of) as f (f.label)}<div><dt>{f.label}</dt><dd class="num">{f.value}</dd></div>{/each}
				</dl>
			{/if}
			{#if report?.run_id === status?.run_id && report?.limits.length}
				<dl data-testid="msine-report-limits">
					{#each report.limits as l (l.channel)}
						<div>
							<dt>Limit {names.of(l.channel)}</dt>
							<dd class="num">{l.worst_margin_db === null ? '-' : `${n(l.worst_margin_db, 3)} dB${l.worst_margin_hz === null ? '' : ` at ${hz(l.worst_margin_hz)}`}`}, notch in {n(l.notched_s, 3)} s</dd>
						</div>
					{/each}
				</dl>
			{/if}
		</div>
	{/if}
</div>

<style>
	.card {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		font-size: var(--text-xs);
	}

	dl {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 4px var(--sp-3);
		margin: 0;
	}

	dt {
		font-size: var(--text-2xs);
		color: var(--text-3);
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}

	dd {
		margin: 0;
	}

	.big {
		font-size: var(--text-md, var(--text-sm));
		font-weight: var(--weight-strong);
	}

	.warn {
		color: var(--amber-1);
	}

	.tables {
		container-type: inline-size;
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
	}

	.lt {
		width: 100%;
		border-collapse: collapse;
		font-size: var(--text-xs);
		font-variant-numeric: tabular-nums;
	}

	.lt th {
		padding: 4px 3px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		letter-spacing: 0.02em;
		text-transform: uppercase;
		text-align: left;
		vertical-align: bottom;
		color: var(--text-3);
		border-bottom: 1px solid var(--line-2);
	}

	.lt th .u {
		display: block;
		font-weight: normal;
		letter-spacing: 0;
		text-transform: none;
	}

	.lt td {
		padding: 3px;
		white-space: nowrap;
		border-bottom: 1px solid var(--line-1);
	}

	.lt .num {
		text-align: right;
	}

	/* A narrow dock: each control on two lines of three, its amplitudes on the first and its
	   error, phase error and notch on the second, under headings laid out the same way. */
	@container (max-width: 359px) {
		.ctl,
		.ctl thead,
		.ctl tbody {
			display: block;
		}

		.ctl tr {
			display: grid;
			grid-template-columns: repeat(3, minmax(0, 1fr));
			border-bottom: 1px solid var(--line-1);
		}

		.ctl thead tr {
			border-bottom-color: var(--line-2);
		}

		.ctl th,
		.ctl td {
			border-bottom: none;
		}

		.ctl .c-e {
			grid-row: 2;
			grid-column: 1;
		}

		.ctl .c-p {
			grid-row: 2;
			grid-column: 2;
		}

		.ctl .c-n {
			grid-row: 2;
			grid-column: 3;
		}
	}
	.before {
		margin: 0;
		font-weight: 600;
		color: var(--text-1);
	}
</style>
