/**
 * An identification review as the screen words it (PROTOCOL.md, "Identification Review"): each
 * row's mark and the two tables' rows. The service made every number and judged every mark.
 */

import type { IdentificationReview, ReviewMark, ReviewRow } from '$lib/protocol/types';

/** What each mark says; a channel with nothing to say has no word. */
export const MARK_WORDS: Record<ReviewMark, string> = {
	dead: 'Dead',
	abort: 'Abort',
	alarm: 'Alarm',
	check: 'Check',
	limiting: 'Limit Active',
	ok: 'OK',
	plain: ''
};

/** The control and limit channels, in the order the service puts them: problems first. */
export function controlRows(r: IdentificationReview): ReviewRow[] {
	return r.controls.flatMap((i) => r.rows.find((x) => x.channel === i) ?? []);
}

/** The worst thing the review found, for the count line's own mark. */
export function worstMark(r: IdentificationReview): ReviewMark {
	const order: ReviewMark[] = ['dead', 'abort', 'alarm', 'check'];
	const drive = r.drive?.mark;
	return order.find((m) => r.counts[m] > 0 || drive === m) ?? 'ok';
}
