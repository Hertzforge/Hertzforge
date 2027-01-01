<script lang="ts">
	/**
	 * What system identification gave, before the test goes to level: how every channel stands in one
	 * line, the drive the test is predicted to need, the control and limit channels with problems
	 * first, then every channel in channel order. Any closed-loop test type's screen takes it as a
	 * card; the numbers and marks are the service's (PROTOCOL.md, "Identification Review").
	 */
	import type { IdentificationReview, ReviewRow } from '$lib/protocol/types';
	import { formatFixed } from '$lib/viz/format';
	import { db } from '../words';
	import { controlRows, worstMark } from './identification';
	import ReviewMark from './ReviewMark.svelte';

	interface Props {
		review: IdentificationReview | null | undefined;
		/** What the card says before there is a review. */
		waiting?: string;
	}
	let { review, waiting = 'Appears when system identification is done.' }: Props = $props();

	const volts = (v: number | null, peak: boolean) => (v === null ? '-' : `${formatFixed(v, 3)} V ${peak ? 'peak' : 'rms'}`);
	const value = (v: number | null, unit: string) => (v === null ? '-' : `${formatFixed(v, 3)} ${unit}`);
	const sentence = (f: string) => (/[.?]$/.test(f) ? f : `${f}.`);
	/** A test of one transient a pulse has a peak and no rms. */
	const hasRms = $derived(review?.drive?.peak_v === undefined || review.rows.some((r) => r.rms !== null));
	const role = (r: ReviewRow) => [r.control ? 'control' : '', r.limited ? 'limit' : ''].filter(Boolean).join(', ') || 'response';
</script>

{#snippet table(name: string, rows: ReviewRow[], level: number, testid: string)}
	<section aria-label={name}>
		<h4>{name}</h4>
		<table data-testid={testid}>
			<thead>
				<tr>
					<th>Result</th>
					<th class="r">#</th>
					<th>Channel</th>
					<th class="r" title="How far the response to the drive stood above the channel's noise during identification">Signal to noise</th>
					{#if hasRms}<th class="r">rms at {db(level)}</th>{/if}
					<th class="r" title="The highest peak to expect in the time at full level">Peak at {db(level)}</th>
					<th>Notes</th>
				</tr>
			</thead>
			<tbody>
				{#each rows as r (r.channel)}
					<tr class={r.mark} data-channel={r.channel} data-mark={r.mark}>
						<td><ReviewMark mark={r.mark} /></td>
						<td class="r num">{r.channel}</td>
						<td>{r.description || 'Unnamed'}<span class="role">{role(r)}</span></td>
						<td class="r num">{r.snr_db === null ? '-' : db(r.snr_db)}</td>
						{#if hasRms}<td class="r num">{value(r.rms, r.unit)}</td>{/if}
						<td class="r num">{value(r.peak, r.unit)}</td>
						<td class="notes">{#each r.flags as f, i (i)}<p>{sentence(f)}</p>{/each}</td>
					</tr>
				{/each}
			</tbody>
		</table>
	</section>
{/snippet}

{#if review}
	{@const level = review.level_db}
	<div class="review" data-testid="sysid-review">
		<p class="count" role="status" data-testid="review-count"><ReviewMark mark={worstMark(review)} word={false} /><strong>{review.summary}</strong></p>
		{#if review.drive}
			{@const peak = review.drive.peak_v !== undefined}
			<p class="drive" data-testid="review-drive">
				Drive predicted at {db(level)}: <strong class="num">{volts(review.drive.peak_v ?? review.drive.rms_v, peak)}</strong>{#if review.drive.ceiling_v !== null}, ceiling <span class="num">{volts(review.drive.ceiling_v, peak)}</span>{/if}
				<ReviewMark mark={review.drive.mark} />
				{#each review.drive.flags as f, i (i)}<span class="flag">{sentence(f)}</span>{/each}
			</p>
		{/if}
		<div class="tables">
			{@render table('Controls and Limits', controlRows(review), level, 'review-controls')}
			{@render table('All Channels', review.rows, level, 'review-channels')}
		</div>
		{#if review.basis}<p class="basis">{review.basis}</p>{/if}
	</div>
{:else}
	<p class="aq-muted">{waiting}</p>
{/if}

<style>
	.review {
		display: flex;
		flex-direction: column;
		gap: var(--sp-2);
		container-type: inline-size;
		font-size: var(--text-xs);
		color: var(--text-1);
	}

	.count,
	.drive {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px 6px;
	}

	.count {
		font-size: var(--text-sm);
	}

	.flag {
		color: var(--text-2);
	}

	.tables {
		display: grid;
		gap: var(--sp-3);
	}

	@container (min-width: 1250px) {
		.tables {
			grid-template-columns: repeat(2, minmax(0, 1fr));
		}
	}

	h4 {
		margin: 0 0 2px;
		font-size: var(--text-xs);
		font-weight: var(--weight-strong);
		color: var(--text-2);
	}

	table {
		width: 100%;
		border-collapse: collapse;
	}

	th {
		padding: 3px 6px;
		font-size: var(--text-2xs);
		font-weight: var(--weight-strong);
		color: var(--text-3);
		text-align: left;
		border-bottom: 1px solid var(--line-2);
	}

	td {
		padding: 3px 6px;
		vertical-align: top;
		border-bottom: 1px solid var(--line-1);
	}

	.r {
		text-align: right;
		white-space: nowrap;
	}

	.notes {
		width: 38%;
	}

	.role {
		margin-left: 6px;
		font-size: var(--text-2xs);
		color: var(--text-3);
	}

	/* the row's own weight, beside its mark: a problem's row stands out of a long table */
	tr.dead td,
	tr.abort td {
		background: var(--review-stop-weak);
	}

	tr.alarm td {
		background: var(--review-alarm-weak);
	}

	.basis {
		color: var(--text-3);
	}
</style>
