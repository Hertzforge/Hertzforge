<script lang="ts">
	/**
	 * Every control's error on every play at a glance: controls down, plays across, the rung named
	 * over its first play. A cell is the rms error in percent with a check within the gate or an
	 * octagon over it, so the mark and the number say it, not the color.
	 */
	import type { MimoTwrPlayRow } from '$lib/protocol/mimoTwr';
	import { db } from '../words';
	import { errorGrid } from './mtwrGrid';

	interface Props {
		rows: MimoTwrPlayRow[];
		controls: string[];
	}
	let { rows, controls }: Props = $props();

	const grid = $derived(errorGrid(rows, controls));
</script>

<div class="eg" data-testid="mtwr-error-grid">
	{#if !grid.columns.length}
		<p class="aq-small aq-muted">Each control's rms error on each play appears here once a play has been judged.</p>
	{:else}
		{#if grid.hidden}<p class="aq-small aq-muted">The latest {grid.columns.length} plays; {grid.hidden} earlier.</p>{/if}
		<div class="scroll">
			<table aria-label="Rms error by control and play, in percent">
				<thead>
					<tr>
						<th scope="col" rowspan="2">Control</th>
						{#each grid.columns as c (c.index)}
							<th scope="col" class="rung" class:first={c.firstOfRung}>{c.firstOfRung ? (c.kind === 'repeat' ? 'Repeats' : db(c.rung_db, 1)) : ''}</th>
						{/each}
					</tr>
					<tr>
						{#each grid.columns as c (c.index)}
							<th scope="col" class:first={c.firstOfRung} title="Play {c.index + 1}{c.kind === 'repeat' ? ', a repeat' : ''} at {db(c.rung_db)}: {c.passed ? 'every control within its gate' : 'not every control within its gate'}">
								<span class="pn num">{c.index + 1}</span>
								<span class="jv" data-joint={c.passed ? 'pass' : 'fail'}>{c.passed ? 'Pass' : 'Miss'}</span>
							</th>
						{/each}
					</tr>
				</thead>
				<tbody>
					{#each grid.controls as ch, r (ch)}
						<tr>
							<th scope="row">{ch}</th>
							{#each grid.cells[r] as cell, k (k)}
								<td class:first={grid.columns[k].firstOfRung}>
									{#if cell}
										<span class="cell" class:pass={cell.passed} class:fail={!cell.passed} title={cell.label} aria-label={cell.label} data-testid="mtwr-cell-{ch}-{cell.play}" data-verdict={cell.passed ? 'pass' : 'fail'}>
											<svg viewBox="0 0 14 14" width="11" height="11" aria-hidden="true">
												{#if cell.passed}
													<path d="M2.5 7.3l2.8 2.8 6-6.3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
												{:else}
													<path d="M4.5 1h5L13 4.5v5L9.5 13h-5L1 9.5v-5z" fill="currentColor" /><path d="M5 5l4 4M9 5l-4 4" stroke="var(--bg-1)" stroke-width="1.6" stroke-linecap="round" />
												{/if}
											</svg>
											<span class="t num">{cell.text}</span>
										</span>
									{:else}
										<span class="aq-muted">-</span>
									{/if}
								</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
		<p class="key aq-small aq-muted">Rms error, % of the reference's rms. A check is within the control's gate; an octagon is over it.</p>
	{/if}
</div>

<style>
	.eg {
		min-width: 0;
	}

	.scroll {
		overflow-x: auto;
	}

	table {
		border-collapse: collapse;
		font-size: var(--text-xs);
	}

	th,
	td {
		padding: 3px 5px;
		border-bottom: 1px solid var(--line-1);
		text-align: left;
		white-space: nowrap;
	}

	.first {
		border-left: 1px solid var(--line-2);
	}

	th[scope='row'] {
		font-weight: var(--weight-strong);
	}

	.rung {
		font-size: var(--text-2xs);
		color: var(--text-2);
		border-bottom: 0;
	}

	.pn {
		display: block;
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.jv {
		font-size: var(--text-2xs);
		color: var(--text-2);
	}

	.jv[data-joint='fail'] {
		text-decoration: underline dotted;
	}

	.cell {
		display: inline-flex;
		align-items: center;
		gap: 3px;
	}

	.cell.pass {
		color: var(--blue-1);
	}

	.cell.fail {
		color: var(--amber-1);
		font-weight: var(--weight-strong);
	}

	.key {
		margin: var(--sp-1) 0 0;
	}

	p {
		margin: 0;
	}
</style>
