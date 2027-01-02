/**
 * The limits of a review after identification: each channel's mark in a word beside its symbol and
 * the service's sentence, and the same from the example data.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import LimitReview from './acquire/screen/LimitReview.svelte';
import { limitRow } from './protocol/mock/controlError';
import type { LimitRow } from './protocol/types';

const body = (limits: LimitRow[] | undefined) => render(LimitReview, { props: { limits } }).body;
const text = (html: string) => html.replace(/<[^>]*>/g, '').replace(/\s+/g, ' ').trim();

describe('the limits of a review', () => {
	it('names each channel and says in words whether its limit will be active', () => {
		const html = body([
			{ channel: 5, description: 'Bracket', mark: 'limiting', words: 'Limit will be active at 440 Hz: it holds the drive down on 1 line, by up to 0.5 dB' },
			{ channel: 6, description: '', mark: 'plain', words: 'Limit will not be active' },
			{ channel: null, description: 'Tip sum', mark: 'check', words: 'Not known whether its limit will be active' }
		]);
		const rows = html.split('<li').slice(1).map((r) => text(`<li${r}`));
		expect(rows[0]).toBe('Channel 5, Bracket Limit Active Limit will be active at 440 Hz: it holds the drive down on 1 line, by up to 0.5 dB.');
		expect(rows[1]).toBe('Channel 6 Limit will not be active.');
		expect(rows[2]).toMatch(/^Tip sum \S.* Not known whether its limit will be active\.$/);
		expect(html).toContain('<svg');
	});

	it('draws nothing where there are no limits, or a service that does not say', () => {
		expect(text(body([]))).toBe('');
		expect(text(body(undefined))).toBe('');
	});

	it("is in the service's words in the example data", () => {
		expect(limitRow(3, '', [[300, 1], [310, -2], [320, -6]])).toMatchObject({ mark: 'limiting', words: 'Limit will be active from 310 to 320 Hz: it holds the drive down on 2 lines, by up to 6.0 dB' });
		expect(limitRow(3, '', [[300, 9], [440, 4.2]])).toMatchObject({ mark: 'plain', words: 'Limit will not be active: 4.2 dB under it at the nearest, 440 Hz' });
	});
});
