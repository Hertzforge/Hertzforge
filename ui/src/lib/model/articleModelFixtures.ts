/** The golden article model's answers (schema/golden/), for the tests of its page and store. */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { decodeFrame } from '$lib/protocol/codec';
import type { ArticleModelLevels } from '$lib/protocol/articleModel';
import type { ResponseOk, SpectrumView } from '$lib/protocol/types';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function goldenAnswer(what: string): any {
	const file = fileURLToPath(new URL(`../../../../schema/golden/response_article_model_${what}.json`, import.meta.url));
	return (decodeFrame(readFileSync(file, 'utf-8')) as ResponseOk).result;
}

/** The levels over each other: a binary answer, so it has no golden file; two short curves a plot. */
export function overlay({ gauge = 1, drive = 4, plots = 3 }: { gauge?: number; drive?: number; plots?: number } = {}): ArticleModelLevels {
	const x = Float64Array.of(24, 96, 176);
	const plot = (title: string, unit: string | null): SpectrumView => ({
		view: 'spectrum',
		title,
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		y: { label: title, unit, scale: 'linear' },
		series: ['Level 0, -13.7 dB', 'Level 1, -5.7 dB'].map((name, i) => ({ name, role: 'measured', x, y: Float64Array.of(1, 2 + i, 1) }))
	});
	return {
		gauge,
		drive,
		levels: [
			{ level: 0, name: 'Level 0, -13.7 dB', reached_db: -13.7, asked_db: null, lines: 20, not_formed: 0, carried: 0 },
			{ level: 1, name: 'Level 1, -5.7 dB', reached_db: -5.7, asked_db: -6, lines: 20, not_formed: 0, carried: 20 }
		],
		others: [],
		valid_hz: [24, 176],
		views: [plot('Frequency Response', 'g/V'), plot('Phase', 'deg'), plot('Multiple Coherence', null)].slice(0, plots)
	};
}
