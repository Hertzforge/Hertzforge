/**
 * The mock services' pre-run checks: what each module's run state carries in
 * `feasibility.checks` once its identification is done, shaped as the controller's, and the run
 * log's line for them. The numbers are believable, not computed.
 */
import type { FeasibilityVerdict, PreRunCheck } from '../types';

/** The module a mock run belongs to. */
export type PreRunModule = 'random' | 'sine' | 'shock' | 'srs' | 'mixed' | 'twr';

const headroom = (predicted: number, ceiling: number, unit: string): PreRunCheck => ({
	code: 'drive_headroom',
	severity: predicted > ceiling ? 'warning' : 'info',
	message: `The identification predicts a full-level drive of ${predicted} ${unit} against the ceiling of ${ceiling} ${unit}: ${(20 * Math.log10(ceiling / predicted)).toFixed(1)} dB of headroom.`,
	values: { predicted, ceiling, unit, headroom_db: Number((20 * Math.log10(ceiling / predicted)).toFixed(1)) }
});

/** A module's checks on a smooth simulated plant: what a mock run shows at its review hold. */
export function mockChecks(module: PreRunModule, ceiling = 5): PreRunCheck[] {
	switch (module) {
		case 'random':
			return [
				{
					code: 'uncorrected_lines',
					severity: 'info',
					message: 'The control loop can correct all 397 control lines: the trust gate has no gain floor, and every control line has a measured gain.',
					values: { control_lines: 397, lines: 0, bands_hz: [], shortfall_db: null, no_gain_lines: 0, gain_floor_frac: 0, coherence_held_lines: 0, trust_coherence: 0.5 }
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
				{ ...headroom(0.44, ceiling, 'V pk'), values: { ...headroom(0.44, ceiling, 'V pk').values, at_hz: 353.5 } }
			];
		case 'shock':
			return [
				{
					code: 'pulse_coverage',
					severity: 'info',
					message: "100.0 % of the pulse's energy lies on lines the identification trusts (the run holds under 90.0 %).",
					values: { coverage: 1, min_band_energy: 0.9, uncovered: [], below_band_share: 0, above_band_share: 0, identification_band_hz: [5, 5000], line_spacing_hz: 5, identification_spacing_hz: 10 }
				}
			];
		case 'srs':
			return [
				{
					code: 'band_coverage',
					severity: 'info',
					message: 'Every one of the 14 SRS bands lies on lines the identification measured coherently.',
					values: { bands: 14, uncovered_bands: 0, bands_hz: [], uncovered: [], coherence_floor: 0.8 }
				}
			];
		case 'mixed':
			return [
				{
					code: 'tone_products',
					severity: 'warning',
					message:
						"2 sums or differences of the tones land on the floor's controlled lines, where the floor law cannot take out what distortion puts there: 60.00 Hz (160.00 - 100.00 Hz), 260.00 Hz (100.00 + 160.00 Hz). At 260.00 Hz a distortion product 27.0 dB under the weaker tone would already equal the floor's reference.",
					values: {
						products: [
							{ hz: 60, of_hz: [160, 100], kind: 'difference', tone_over_floor_db: 27 },
							{ hz: 260, of_hz: [100, 160], kind: 'sum', tone_over_floor_db: 27 }
						],
						moving_pairs: 0,
						line_spacing_hz: 0.5
					}
				}
			];
		case 'twr':
			return [{ code: 'none_apply', severity: 'info', message: 'No pre-run check applies to time waveform replication.', values: {} }];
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
