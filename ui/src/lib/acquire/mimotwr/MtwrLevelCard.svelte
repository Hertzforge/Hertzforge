<script lang="ts">
	/**
	 * Where the run is: its phase, the ladder with each rung's plays and whether it passed (the rung
	 * in play marked), the repeats at full level, identification's verdict in a line, and the law in
	 * force. While identification runs, how long it has run against how long the service said it
	 * takes (the NI loopback, 2026-12-13: two and a half minutes passed with nothing moving). When the
	 * run has ended on a trip, what stopped it in plain words, naming the channel.
	 */
	import type { MimoTwrPlayRow, MimoTwrState } from '$lib/protocol/mimoTwr';
	import { formatNumber } from '$lib/viz/format';
	import { db } from '../words';
	import { armingWords } from '$lib/acquire/stationNow.svelte';
	import { endWords, identificationWords, ladderRungs, phaseWords, repeatWords, rungVerdict } from './mtwrWords';

	interface Props {
		status: MimoTwrState | null;
		rows: MimoTwrPlayRow[];
		maxPlays: number | null;
		fsHz: number | null;
		/** How long identification takes, s, as the service stated it at configure. */
		identificationS?: number | null;
	}
	let { status, rows, maxPlays, fsHz, identificationS = null }: Props = $props();

	// The station time identification started at: the first time this card saw the phase.
	let idFrom = $state<{ run: string | null; t: number } | null>(null);
	$effect(() => {
		const s = status;
		if (s?.phase !== 'sysid' || s.t_s === null) return;
		if (!idFrom || idFrom.run !== s.run_id) idFrom = { run: s.run_id, t: s.t_s };
	});
	const identifying = $derived(status?.phase === 'sysid' && idFrom && status.t_s !== null ? identificationWords(status.t_s - idFrom.t, identificationS) : null);

	const rungs = $derived(status ? ladderRungs(status.levels_db, rows, status.rung) : []);
	const id = $derived(status?.identification ?? null);
	const stopped = $derived(status?.end?.trip ? endWords(status.end, fsHz) : null);
</script>

<div class="lc" data-testid="mtwr-level-card">
	<dl class="facts">
		<div><dt>Phase</dt><dd data-testid="mtwr-phase">{armingWords(status?.state) ?? (status ? phaseWords(status) : '-')}</dd></div>
		<div><dt>Repeats</dt><dd class="num" data-testid="mtwr-repeats-done">{repeatWords(status)}</dd></div>
		{#if identifying}<div><dt>Identification</dt><dd class="num" data-testid="mtwr-id-progress">{identifying}</dd></div>{/if}
		{#if id}<div><dt>Identification</dt><dd>{id.passed ? 'Passed' : 'Not passed'}, {id.grid_points} points, {formatNumber(id.grid_df_hz, 3)} Hz</dd></div>{/if}
		{#if status?.alarm}<div><dt>Envelope</dt><dd class="alarm" data-testid="mtwr-alarm">A control is outside its alarm band</dd></div>{/if}
	</dl>

	{#if stopped}
		<p class="stopped" role="alert" data-testid="mtwr-stopped">
			<svg viewBox="0 0 14 14" width="13" height="13" aria-hidden="true"><path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--bg-1)" stroke-width="1.6" stroke-linecap="round" /></svg>
			<span>{stopped}</span>
		</p>
	{:else if status?.end}
		<p class="aq-small" data-testid="mtwr-stopped">{status.end.message}</p>
	{/if}

	{#if rungs.length}
		<table class="ladder" aria-label="The ladder" data-testid="mtwr-ladder-card">
			<thead><tr><th>Step</th><th class="num">Level</th><th class="num">Plays</th><th>Verdict</th></tr></thead>
			<tbody>
				{#each rungs as r, i (i)}
					<tr class:now={r.now} aria-current={r.now ? 'step' : undefined}>
						<td><span class="here" aria-hidden="true">{r.now ? '▶' : ''}</span>{i + 1}</td>
						<td class="num">{db(r.db)}</td>
						<td class="num">{r.plays}{maxPlays ? `/${maxPlays}` : ''}</td>
						<td>{rungVerdict(r, !!status?.end)}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	{/if}
</div>

<style>
	.lc {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		min-width: 0;
	}

	.facts {
		display: grid;
		grid-template-columns: repeat(2, minmax(0, 1fr));
		gap: 4px var(--sp-3);
		margin: 0;
	}

	.facts div {
		display: flex;
		flex-direction: column;
		min-width: 0;
	}

	dt {
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	dd {
		margin: 0;
		font-size: var(--text-xs);
	}

	.alarm {
		font-weight: var(--weight-strong);
		color: var(--amber-1);
	}

	.stopped {
		display: flex;
		align-items: flex-start;
		gap: 6px;
		margin: 0;
		padding: 4px 6px;
		font-size: var(--text-sm);
		color: var(--text-1);
		border: 1px solid var(--amber-2);
		border-radius: var(--radius-md);
	}

	.stopped svg {
		flex: none;
		margin-top: 3px;
		color: var(--amber-1);
	}

	.ladder {
		width: 100%;
		border-collapse: collapse;
		font-size: var(--text-xs);
	}

	.here {
		display: inline-block;
		width: 1.1em;
		font-size: var(--text-2xs);
	}

	.ladder th,
	.ladder td {
		padding: 2px 6px;
		border-bottom: 1px solid var(--line-1);
		text-align: left;
		white-space: nowrap;
	}

	.ladder .num {
		text-align: right;
	}

	tr.now td {
		font-weight: var(--weight-strong);
		background: var(--bg-2);
	}
</style>
