<script lang="ts">
	/**
	 * Each play's readings in a table that sorts by any column: the run-wide error, how much the
	 * drives work against each other, the largest drive's share, the worst condition number, the
	 * largest drive peak, the unseen drive's share and largest peak (the drive outside the band alone on a setup with as many controls as drives or more), whether a drive was scaled to its
	 * ceiling, and the verdict in words.
	 */
	import type { MimoTwrPlayRow } from '$lib/protocol/mimoTwr';
	import { formatNumber } from '$lib/viz/format';
	import { db } from '../words';
	import { readingRows, sortReadings, type ReadingKey } from './mtwrGrid';

	interface Props {
		rows: MimoTwrPlayRow[];
		/** The run has more drives than controls: the guard reads in-band drive the controls do not see as well as drive outside the band. */
		wide?: boolean;
	}
	let { rows, wide = true }: Props = $props();

	let key = $state<ReadingKey>('play');
	let ascending = $state(true);
	const sorted = $derived(sortReadings(readingRows(rows), key, ascending));

	const COLUMNS: { key: ReadingKey; words: string; help: string; num: boolean }[] = $derived([
		{ key: 'play', words: 'Play', help: 'The play, in order.', num: true },
		{ key: 'rung_db', words: 'Level', help: 'The level it played at.', num: true },
		{ key: 'global_rms_error_pct', words: 'Error', help: "The run-wide rms error, % of the references' rms.", num: true },
		{ key: 'opposition_ratio', words: 'Opposition', help: 'How much the drives work against each other: 0 is none.', num: true },
		{ key: 'max_drive_share_pct', words: 'Largest share', help: "The largest drive's share of the drives' total.", num: true },
		{ key: 'condition_max', words: 'Condition', help: 'The worst condition number in the band.', num: true },
		{ key: 'max_drive_vpk', words: 'Drive peak', help: 'The largest drive peak, V.', num: true },
		wide
			? { key: 'unseen_share_pct', words: 'Unseen share', help: "The unseen drive (the part the controls do not see): its share of the drive's energy (all drive outside the band, DC included, counts as unseen), read before the play.", num: true }
			: { key: 'unseen_share_pct', words: 'Outside band share', help: "The drive outside the band (DC included): its share of the drive's energy, read before the play. With as many controls as drives or more, nothing in the band is judged.", num: true },
		wide
			? { key: 'unseen_peak_pct', words: 'Unseen peak', help: "The unseen drive's largest peak on any drive, % of that drive's ceiling, read before the play.", num: true }
			: { key: 'unseen_peak_pct', words: 'Outside band peak', help: "The drive outside the band's largest peak on any drive, % of that drive's ceiling, read before the play.", num: true },
		{ key: 'limited', words: 'Scaled', help: 'A drive was scaled down to its ceiling.', num: false },
		{ key: 'passed', words: 'Verdict', help: 'Every control within its gate.', num: false }
	]);

	function sortBy(k: ReadingKey) {
		if (key === k) ascending = !ascending;
		else {
			key = k;
			ascending = true;
		}
	}
</script>

<div class="rd" data-testid="mtwr-readings">
	{#if !sorted.length}
		<p class="aq-small aq-muted">Each play's readings appear here once it has been judged.</p>
	{:else}
		<div class="scroll">
			<table class="aq-table">
				<thead>
					<tr>
						{#each COLUMNS as c (c.key)}
							<th scope="col" class:num={c.num} aria-sort={key === c.key ? (ascending ? 'ascending' : 'descending') : 'none'}>
								<button class="sort" title={c.help} onclick={() => sortBy(c.key)} data-testid="mtwr-sort-{c.key}">
									{c.words}
									<span class="dir" aria-hidden="true">{key === c.key ? (ascending ? '▲' : '▼') : ''}</span>
								</button>
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each sorted as r (r.play)}
						<tr>
							<td class="num">{r.play}{r.kind === 'repeat' ? ' (repeat)' : ''}</td>
							<td class="num">{db(r.rung_db)}</td>
							<td class="num">{r.global_rms_error_pct === null ? '-' : `${formatNumber(r.global_rms_error_pct, 3)} %`}</td>
							<td class="num">{formatNumber(r.opposition_ratio, 3)}</td>
							<td class="num">{formatNumber(r.max_drive_share_pct, 3)} %</td>
							<td class="num">{formatNumber(r.condition_max, 3)}</td>
							<td class="num">{formatNumber(r.max_drive_vpk, 3)} V</td>
							<td class="num">{r.unseen_share_pct === null ? '—' : `${formatNumber(r.unseen_share_pct, 3)} %`}</td>
							<td class="num">{r.unseen_peak_pct === null ? '—' : `${formatNumber(r.unseen_peak_pct, 3)} %`}</td>
							<td>{r.limited ? 'Scaled' : 'No'}</td>
							<td data-verdict={r.passed ? 'pass' : 'fail'}>{r.passed ? 'Pass' : 'Miss'}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</div>

<style>
	.rd {
		min-width: 0;
	}

	.scroll {
		overflow-x: auto;
	}

	.sort {
		display: inline-flex;
		align-items: center;
		gap: 3px;
		padding: 0;
		font: inherit;
		font-weight: var(--weight-strong);
		color: inherit;
		background: none;
		border: 0;
		cursor: pointer;
	}

	.dir {
		display: inline-block;
		width: 0.8em;
		font-size: var(--text-2xs);
	}

	td[data-verdict='fail'] {
		font-weight: var(--weight-strong);
		text-decoration: underline dotted;
	}

	p {
		margin: 0;
	}
</style>
