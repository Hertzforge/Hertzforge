import { describe, expect, it } from 'vitest';
import { checksLogText, mockChecks } from './prerun';

/**
 * The mock's findings read as the controller's: each sentence below is the controller's own for
 * the same values (crates/sds-control/src/prerun), so a screen built on the mock shows what a run
 * will show.
 */
describe('mock pre-run checks', () => {
	it('words the drive headroom as the controller does', () => {
		expect(mockChecks('random')[1].message).toBe('The identification predicts a full-level drive of 1.82 V rms, 8.8 dB under the drive ceiling of 5.00 V rms.');
		expect(mockChecks('sine')[1].message).toBe('The identification predicts a full-level drive of 0.438 V pk (at 353.5 Hz), 21.2 dB under the drive ceiling of 5.00 V pk.');
		const over = mockChecks('random', 1)[1];
		expect(over.severity).toBe('warning');
		expect(over.message).toBe(
			'The identification predicts a full-level drive of 1.82 V rms, over the drive ceiling of 1.00 V rms: the drive will be held at the ceiling, and the response will fall about 5.2 dB short of the reference at full level.'
		);
	});

	it('words the pulse and band coverage as the controller does', () => {
		expect(mockChecks('shock')[0].message).toBe("The lines the identification can be trusted on cover 100.0 % of the pulse's energy.");
		const srs = mockChecks('srs')[0];
		expect(srs.message).toBe('The identification covers all 14 SRS bands with coherence at or over 0.80, the value its mean coherence must reach for the run to go on.');
		expect(srs.values).toHaveProperty('mean_coherence_hold', 0.8);
	});

	it("gives Mixed Mode's products at the assumed level, past the alarm band or not", () => {
		const [c] = mockChecks('mixed');
		expect(c.severity).toBe('warning');
		expect(c.message).not.toMatch(/-\d+(\.\d)? dB/);
		const past = (c.values.products as { hz: number; past_alarm: boolean }[]).filter((p) => p.past_alarm).map((p) => p.hz);
		expect(past).toEqual([60, 200, 260, 320]);
		expect(checksLogText([c])).toBe(`pre-run checks: 1 warning. ${c.message}`);
	});
});
