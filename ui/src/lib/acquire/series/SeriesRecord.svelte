<script lang="ts">
	/** Every decision, the newest first: its number and time, the rule that made it, who acted, what was done and why. */
	import type { SeriesDecision } from '$lib/protocol/series';
	import { sentence } from '../mimo/mimoModel';
	import SeriesFound from './SeriesFound.svelte';
	import { actorWords, decisionTitle, STEP_WORDS } from './seriesWords';

	interface Props {
		entries: SeriesDecision[];
		folder: string | null;
	}
	let { entries, folder }: Props = $props();

	const newest = $derived([...entries].reverse());
	const time = (unix: number) => new Date(unix * 1000).toLocaleTimeString();
	/** What the step answered has something to show beyond its words. */
	const has = (e: SeriesDecision) => ['checked', 'completed', 'predicted', 'tailored', 'model'].includes(String(e.saw?.outcome));
</script>

<section class="aq-panel" aria-labelledby="sr-title" data-testid="series-record">
	<div class="aq-head">
		<h2 id="sr-title">Record of Decisions</h2>
		<span class="aq-sub">{entries.length} {entries.length === 1 ? 'entry' : 'entries'}, the newest first{folder ? `. Kept in series/${folder}` : ''}</span>
	</div>
	{#if newest.length}
		<div class="aq-scroll">
			<table class="aq-table">
				<thead><tr><th class="num">No.</th><th>Time</th><th>Step</th><th>Rule or Act</th><th>By</th><th>What Was Done</th></tr></thead>
				<tbody>
					{#each newest as e (e.seq)}
						<tr data-testid="record-{e.seq}" data-rule={e.rule}>
							<td class="num">{e.seq}</td>
							<td class="time">{time(e.at_unix)}</td>
							<td>{e.kind ? (STEP_WORDS[e.kind as keyof typeof STEP_WORDS] ?? e.kind) : 'Series'}{#if e.test}<div class="aq-small">{e.test}</div>{/if}</td>
							<td>{decisionTitle(e.rule)}<div class="rule">{e.rule}</div></td>
							<td>{actorWords(e.by)}</td>
							<td class="did">
								{sentence(e.did)}
								{#if e.reason}<div class="aq-small">Reason given: {e.reason}</div>{/if}
								{#if has(e)}<details><summary>What it saw</summary><SeriesFound saw={e.saw} /></details>{/if}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{:else}
		<p class="aq-muted">Nothing is decided yet.</p>
	{/if}
</section>

<style>
	td {
		vertical-align: top;
		padding-block: 6px;
	}

	.time {
		white-space: nowrap;
	}

	.rule {
		font-family: var(--font-mono);
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	.did {
		min-width: 240px;
		overflow-wrap: anywhere;
	}

	summary {
		cursor: pointer;
		font-size: var(--text-xs);
		color: var(--text-2);
	}
</style>
