/**
 * A pulse test's spec run higher or lower: the scale as the operator edits it and as it goes on
 * the wire. The spec stays as entered; the service scales it and says what it comes to.
 */
import type { ShockSpecScale } from '$lib/protocol/shock';

export interface PulseScaleDraft {
	how: 'none' | 'multiplier' | 'db';
	on: 'peak_g';
	multiplier: number;
	db: number;
}

/** What a multiplier is on, for the scale panel. */
export const ON_PEAK_G = [['peak_g', 'peak g', '+6 dB']] as const;

export const unscaled = (): PulseScaleDraft => ({ how: 'none', on: 'peak_g', multiplier: 1, db: 0 });

const wire = (x: PulseScaleDraft): ShockSpecScale => (x.how === 'db' ? { by: 'db', value: x.db } : { by: 'peak_g', value: x.multiplier });

/** `{scale}` to spread into the spec, empty where it is run as entered. */
export const scaleToWire = (x: PulseScaleDraft): { scale?: ShockSpecScale } => (x.how === 'none' ? {} : { scale: wire(x) });

export function scaleFromWire(s: ShockSpecScale | null | undefined): PulseScaleDraft {
	if (!s) return unscaled();
	return s.by === 'db' ? { ...unscaled(), how: 'db', db: s.value } : { ...unscaled(), how: 'multiplier', multiplier: s.value };
}

/** False while the scale chosen holds no number. */
export const scaleReads = (x: PulseScaleDraft): boolean => x.how === 'none' || Number.isFinite(wire(x).value);
