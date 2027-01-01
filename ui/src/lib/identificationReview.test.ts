/**
 * An identification review drawn: the count line, the two tables in their orders, and each row's
 * mark in a word beside its symbol.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { IdentificationReview as Review, ReviewMark, ReviewRow } from '$lib/protocol/types';
import { controlRows } from './acquire/screen/identification';
import IdentificationReview from './acquire/screen/IdentificationReview.svelte';

describe('the review on the page', () => {
	const row = (channel: number, mark: ReviewMark, over: Partial<ReviewRow> = {}): ReviewRow => ({ channel, description: `Gauge ${channel}`, control: false, limited: false, unit: 'g', snr_db: 30, rms: 5, peak: 25, mark, flags: [], ...over });
	const rows = [
		row(1, 'ok', { control: true }),
		row(2, 'plain'),
		row(3, 'abort', { control: true, flags: ['12 of 317 lines predicted outside the abort band'] }),
		row(4, 'limiting', { limited: true, flags: ['Its limit holds the drive down on 4 lines'] }),
		row(5, 'dead', { snr_db: null, rms: null, peak: null, flags: ['No response to the drive'] })
	];
	const review: Review = {
		level_db: 0,
		summary: '5 channels: 1 dead, 1 predicted to abort, 1 limiting, 2 with nothing wrong',
		counts: { dead: 1, abort: 1, alarm: 0, check: 0, limiting: 1, ok: 1, plain: 1 },
		drive: { rms_v: 0.4123, ceiling_v: 2.5, mark: 'plain', flags: [] },
		controls: [3, 4, 1],
		rows,
		basis: ''
	};
	const html = render(IdentificationReview, { props: { review } }).body;
	const tableOf = (testid: string) => html.slice(html.indexOf(`data-testid="${testid}"`)).split('</table>')[0];
	const channels = (t: string) => [...t.matchAll(/data-channel="(\d+)"/g)].map((m) => Number(m[1]));

	it('has the controls and limits in the order the service gives, then every channel in channel order', () => {
		expect(controlRows(review).map((r) => r.channel)).toEqual([3, 4, 1]);
		expect(channels(tableOf('review-controls'))).toEqual([3, 4, 1]);
		expect(channels(tableOf('review-channels'))).toEqual([1, 2, 3, 4, 5]);
	});

	it('marks each with a word beside its symbol, and leaves a response channel with nothing wrong plain', () => {
		const words = [...tableOf('review-channels').matchAll(/<tr[^>]*data-channel="(\d+)"[^>]*>\s*(?:<!--[^>]*-->)*<td[^>]*>(.*?)<\/td>/gs)].map((m) => [Number(m[1]), m[2].replace(/<svg.*?<\/svg>/gs, '*').replace(/<span class="visually-hidden[^>]*>.*?<\/span>/gs, '').replace(/<[^>]+>/g, '').trim()]);
		expect(words).toEqual([[1, '* OK'], [2, ''], [3, '* Abort'], [4, '* Limit Active'], [5, '* Dead']]);
	});

	it('says how every channel stands over the tables, and never makes up a number for a dead one', () => {
		expect(html.slice(0, html.indexOf('<table'))).toContain(review.summary);
		const dead = tableOf('review-channels').split('data-channel="5"')[1];
		expect(dead).toContain('No response to the drive.');
		expect(dead).not.toMatch(/NaN|null|undefined|0 g/);
	});

	it('gives the drive in the figure its limit is in: V rms, or V peak where the service sends one', () => {
		const text = (r: Review) => render(IdentificationReview, { props: { review: r } }).body.replace(/<[^>]*>/g, '').replace(/\s+/g, ' ');
		expect(text(review)).toContain('0.412 V rms, ceiling 2.50 V rms');
		expect(text({ ...review, drive: { ...review.drive!, peak_v: 0.583 } })).toContain('0.583 V peak, ceiling 2.50 V peak');
	});

	it('says when it comes, before there is one', () => {
		expect(render(IdentificationReview, { props: { review: null } }).body).toContain('Appears when system identification is done.');
	});
});
