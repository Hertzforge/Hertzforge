/**
 * The mock services' pre-run checks: what each module's run state carries in
 * `feasibility.checks` once its identification is done, shaped and worded as the controller's
 * (the messages are the controller's own sentences for these values), and the run log's line for
 * them. The numbers are believable, not computed.
 */
import type { TwrHighpassFacts } from '../twr';
import type { FeasibilityVerdict, PreRunCheck } from '../types';

/** The module a mock run belongs to. */
export type PreRunModule = 'random' | 'sine' | 'shock' | 'srs' | 'mixed' | 'twr';

/** Three significant digits, as the controller writes a drive in a sentence. */
function sig(x: number): string {
	if (!Number.isFinite(x) || x === 0) return String(x);
	return x.toFixed(Math.max(0, 2 - Math.floor(Math.log10(Math.abs(x)))));
}

/** The controller's `drive_headroom` finding for a predicted drive, word for word. */
function headroom(predicted: number, ceiling: number, unit: string, atHz?: number): PreRunCheck {
	const headroomDb = 20 * Math.log10(ceiling / predicted);
	const at = atHz === undefined ? '' : ` (at ${atHz.toFixed(1)} Hz)`;
	const message =
		predicted > ceiling
			? `The identification predicts a full-level drive of ${sig(predicted)} ${unit}${at}, over the drive ceiling of ${sig(ceiling)} ${unit}: the drive will be held at the ceiling, and the response will fall about ${(-headroomDb).toFixed(1)} dB short of the reference at full level.`
			: `The identification predicts a full-level drive of ${sig(predicted)} ${unit}${at}, ${headroomDb.toFixed(1)} dB under the drive ceiling of ${sig(ceiling)} ${unit}.`;
	return {
		code: 'drive_headroom',
		severity: predicted > ceiling ? 'warning' : 'info',
		message,
		values: {
			predicted,
			ceiling,
			unit,
			headroom_db: Number(headroomDb.toFixed(1)),
			...(atHz === undefined ? {} : { at_hz: atHz })
		}
	};
}

/** What the controller says of TWR's usual high-pass on a waveform with nothing under it. */
export const MOCK_HIGHPASS: TwrHighpassFacts = {
	corner_hz: 5,
	peak: [0.2, 0.2],
	rms: [0.058, 0.058],
	already_hz: null,
	message: "TWR's high-pass at 5 Hz is applied to the waveform before it is played and changes neither its peak, 0.2 g, nor its rms, 0.058 g, by as much as 0.5 %. Clearing the drift high-pass, under Reference, plays the waveform as it was issued or imported, though TWR still removes its mean and tapers its ends."
};

/** A module's checks on a smooth simulated plant: what a mock run shows at its review hold. */
export function mockChecks(module: PreRunModule, ceiling = 5): PreRunCheck[] {
	switch (module) {
		case 'random':
			return [
				{
					code: 'uncorrected_lines',
					severity: 'info',
					message: 'The control loop can correct all 397 control lines: the trust gate has no gain floor, and every control line has a measured gain.',
					values: {
						control_lines: 397,
						lines: 0,
						bands_hz: [],
						shortfall_db: null,
						no_gain_lines: 0,
						gain_floor_frac: 0,
						coherence_held_lines: 0,
						trust_coherence: 0.5
					}
				},
				headroom(1.82, ceiling, 'V rms')
			];
		case 'sine':
			return [
				{
					code: 'target_jump',
					severity: 'info',
					message: 'The target changes by no more than 1.0 dB between any two frequencies the test moves between.',
					values: { jump_threshold_db: 1, jumps: [] }
				},
				headroom(0.4378, ceiling, 'V pk', 353.5)
			];
		case 'shock':
			return [
				{
					code: 'pulse_coverage',
					severity: 'info',
					message: "The lines the identification can be trusted on cover 100.0 % of the pulse's energy.",
					values: {
						coverage: 1,
						min_band_energy: 0.9,
						uncovered: [],
						below_band_share: 0,
						above_band_share: 0,
						identification_band_hz: [5, 5000],
						line_spacing_hz: 5,
						identification_spacing_hz: 10
					}
				}
			];
		case 'srs':
			return [
				{
					code: 'band_coverage',
					severity: 'info',
					message: 'The identification covers all 14 SRS bands with coherence at or over 0.80, the value its mean coherence must reach for the run to go on.',
					values: {
						bands: 14,
						uncovered_bands: 0,
						bands_hz: [],
						uncovered: [],
						mean_coherence_hold: 0.8
					}
				}
			];
		case 'mixed': {
			const product = (hz: number, of_hz: number[], kind: string, over: number) => ({
				hz,
				line_hz: hz,
				of_hz,
				kind,
				tone_over_floor_db: 27,
				product_over_floor_db: over,
				past_alarm: over > 3
			});
			return [
				{
					code: 'tone_products',
					severity: 'warning',
					message:
						"Tone distortion could set off the floor's alarm. If the shaker distorts 20 dB under each tone (30 dB for a third-order product), 4 products would pass the floor's alarm band of +3.0 dB, and the floor law cannot remove distortion: 60.00 Hz (160.00 - 100.00 Hz), 7.0 dB over the reference; 200.00 Hz (2 x 100.00 Hz), 7.0 dB over the reference; 260.00 Hz (100.00 + 160.00 Hz), 7.0 dB over the reference; 320.00 Hz (2 x 160.00 Hz), 7.0 dB over the reference. 2 more products land on the floor's lines within the alarm band.",
					values: {
						products: [
							product(40, [100, 160], 'third_order', -3),
							product(60, [160, 100], 'difference', 7),
							product(200, [100], 'harmonic', 7),
							product(220, [160, 100], 'third_order', -3),
							product(260, [100, 160], 'sum', 7),
							product(320, [160], 'harmonic', 7)
						],
						assumed_db: { second_order: 20, third_order: 30 },
						alarm_db: 3,
						moving_pairs: 0,
						line_spacing_hz: 0.5
					}
				}
			];
		}
		case 'twr':
			return [
				{
					code: 'error_floor',
					severity: 'info',
					message: "The run corrects 99.9 % of the reference's energy, so the error can go down to 3.2 %, under the gate of 10.0 %.",
					values: { error_floor_pct: 3.16, gate_pct: 10, coverage: 0.999, band_hz: [20, 2000] }
				},
				{
					code: 'reference_highpass',
					severity: 'info',
					message: MOCK_HIGHPASS.message,
					values: { corner_hz: 5, peak: [0.2, 0.2], rms: [0.058, 0.058], already_hz: null }
				}
			];
	}
}

/** The verdict from arm with the checks beside it; null stays null (a run not armed). */
export function withChecks(verdict: FeasibilityVerdict | null, checks: PreRunCheck[]): FeasibilityVerdict | null {
	return verdict ? { ...verdict, checks } : null;
}

/** The run log's line for the checks, as the controller words it. */
export function checksLogText(checks: PreRunCheck[]): string {
	const warnings = checks.filter((c) => c.severity === 'warning');
	if (warnings.length === 0) return 'pre-run checks: no warnings';
	return `pre-run checks: ${warnings.length} warning${warnings.length === 1 ? '' : 's'}. ${warnings.map((c) => c.message).join(' ')}`;
}
