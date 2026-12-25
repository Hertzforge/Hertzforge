/**
 * The limits in force in words: what each is on, its ceiling and margin, and where it came from,
 * from the service's validation and nothing else.
 */
import { describe, expect, it } from 'vitest';
import type { MimoValidation } from '$lib/protocol/mimo';
import { combinationWords, headroomWords, limitLines, notHeldWords } from './limitWords';

const validation = (over: Partial<MimoValidation>): MimoValidation => ({
	ok: true,
	errors: [],
	warnings: [],
	shape: { controls: 2, drives: 2, space: 'physical', dofs: null, shape: 'square' },
	transforms: { response: null, drive: null },
	reference: null,
	feasibility: [],
	law: null,
	...over
});

describe('the limits in force', () => {
	it('writes a combination by its controls, without a weight of 0 or the rounding of a fit', () => {
		expect(combinationWords(['Front', 'Rear', 'Side'], [0.5, -0.5, 0])).toBe('0.5 Front - 0.5 Rear');
		expect(combinationWords(['Front', 'Rear'], [-2, 1e-16])).toBe('-2 Front');
		expect(combinationWords(['Front', 'Rear'], [0.5, 0], [0, -0.25])).toBe('0.5 Front + (0 - 0.25i) Rear');
	});

	it('lists limit channels and virtual limits, each with where it came from', () => {
		const sha256 = 'ab12'.repeat(16);
		const lines = limitLines(
			validation({
				limits: [{ channel: 5, label: 'Tip', unit: 'g', ceiling: 0.1, abort_margin_db: 3 }],
				virtual_limits: [
					{ label: 'Lean', source: 'setup', unit: 'g', controls: ['Front', 'Rear'], weights: [1, -1], ceiling_low: 0.01, ceiling_high: 0.04, abort_margin_db: 6, headroom_low_db: 4, headroom_high_db: 10 },
					{ label: 'RZ', source: 'reference', unit: 'rad/s²', controls: ['Front', 'Rear'], weights: [2, -2], ceiling_low: 0.2, ceiling_high: 0.2, abort_margin_db: 3, headroom_low_db: null, headroom_high_db: null }
				],
				reference_motions: { sha256, motions: ['RZ'], held: true }
			})
		);
		expect(lines.map((l) => [l.label, l.kind, l.combines, l.ceiling, l.margin, l.from])).toEqual([
			['Tip', 'Limit channel', 'Channel 5', '0.1 g²/Hz', '3 dB', 'The setup'],
			['Lean', 'Virtual limit', '1 Front - 1 Rear', '0.01 to 0.04 g²/Hz', '6 dB', 'The setup'],
			['RZ', 'Virtual limit', '2 Front - 2 Rear', '0.2 (rad/s²)²/Hz', '3 dB', "The reference's file, SHA-256 ab12ab12ab12"]
		]);
		expect(lines[2].sha256).toBe(sha256);
		expect(limitLines(null)).toEqual([]);
	});

	it('says a limit\'s headroom in words, a ceiling the reference is over and one it says nothing of included', () => {
		const words = (headroom_low_db: number | null, headroom_high_db: number | null) => headroomWords({ headroom_low_db, headroom_high_db });
		expect(words(4, 12.34)).toBe('Headroom at full level: 4 to 12.3 dB, the ceiling over the level the reference gives this combination.');
		expect(words(10, 10)).toBe('Headroom at full level: 10 dB, the ceiling over the level the reference gives this combination.');
		expect(words(-3, 10)).toBe('Headroom at full level: -3 to 10 dB. The reference itself is over the ceiling, by up to 3 dB, so the limit holds the drive down from the start.');
		expect(words(null, null)).toBe('Headroom not known before the run: the reference does not say the level of this combination.');
	});

	it('names the motions a reference carries that the setup does not hold', () => {
		const motions = { sha256: 'a'.repeat(64), motions: ['RX', 'RY'] };
		expect(notHeldWords(validation({ reference_motions: { ...motions, held: false } }))).toBe('Carried by the reference, not held in this run: RX, RY.');
		expect(notHeldWords(validation({ reference_motions: { ...motions, held: true } }))).toBeNull();
		expect(notHeldWords(validation({}))).toBeNull();
	});
});
