/**
 * The limits a run holds, as rows of words: the limit channels and the virtual limits as the
 * control service resolved them (`validation.limits`, `validation.virtual_limits`), whichever
 * client sent the setup. Pure: nothing here decides a limit, it only says what the service holds.
 */

import type { MimoValidation, MimoVirtualLimitInForce } from '$lib/protocol/mimo';
import { formatNumber } from '$lib/viz/format';

export interface LimitLine {
	key: string;
	label: string;
	kind: 'Limit channel' | 'Virtual limit';
	/** What the limit is on: its channel, or the controls it combines with their weights. */
	combines: string;
	ceiling: string;
	margin: string;
	/** Where it came from: the setup, or the file beside the reference with its hash. */
	from: string;
	/** The whole hash of that file, or null. */
	sha256: string | null;
}

/** A unit squared per hertz: `g²/Hz`, and a compound unit in parentheses. */
export const density = (unit: string) => (!unit ? 'per Hz' : /^[\p{L}]+$/u.test(unit) ? `${unit}²/Hz` : `(${unit})²/Hz`);

/** `0.5 Front - 0.5 Rear`: every control with a weight, in their order. */
export function combinationWords(controls: string[], weights: number[], weightsIm?: number[]): string {
	// A weight left by the rounding of a fit is no part of the combination a reader checks.
	const size = weights.map((w, i) => Math.hypot(w, weightsIm?.[i] ?? 0));
	const floor = 1e-9 * Math.max(...size, 0);
	const out: string[] = [];
	weights.forEach((re, i) => {
		if (!(size[i] > floor)) return;
		const im = weightsIm?.[i] ?? 0;
		const name = controls[i] ?? `Control ${i + 1}`;
		if (Math.abs(im) > floor) {
			const value = `(${formatNumber(re, 4)} ${im < 0 ? '-' : '+'} ${formatNumber(Math.abs(im), 4)}i)`;
			out.push(`${out.length ? '+ ' : ''}${value} ${name}`);
		} else {
			const sign = out.length ? (re < 0 ? '- ' : '+ ') : re < 0 ? '-' : '';
			out.push(`${sign}${formatNumber(Math.abs(re), 4)} ${name}`);
		}
	});
	return out.join(' ');
}

export function limitLines(v: MimoValidation | null): LimitLine[] {
	if (!v) return [];
	const margin = (db: number) => `${formatNumber(db, 4)} dB`;
	const channels = (v.limits ?? []).map(
		(l): LimitLine => ({
			key: `channel-${l.channel}`,
			label: l.label,
			kind: 'Limit channel',
			combines: `Channel ${l.channel}`,
			ceiling: `${formatNumber(l.ceiling, 4)} ${density(l.unit)}`,
			margin: margin(l.abort_margin_db),
			from: 'The setup',
			sha256: null
		})
	);
	const virtual = (v.virtual_limits ?? []).map((l): LimitLine => {
		const sha256 = l.source === 'reference' ? (v.reference_motions?.sha256 ?? null) : null;
		const range = l.ceiling_low === l.ceiling_high ? formatNumber(l.ceiling_low, 4) : `${formatNumber(l.ceiling_low, 4)} to ${formatNumber(l.ceiling_high, 4)}`;
		return {
			key: `virtual-${l.label}`,
			label: l.label,
			kind: 'Virtual limit',
			combines: combinationWords(l.controls, l.weights, l.weights_im),
			ceiling: `${range} ${density(l.unit)}`,
			margin: margin(l.abort_margin_db),
			from: l.source === 'reference' ? `The reference's file${sha256 ? `, SHA-256 ${sha256.slice(0, 12)}` : ''}` : 'The setup',
			sha256
		};
	});
	return [...channels, ...virtual];
}

/** How far a virtual limit's ceiling is over the reference's own level, as the service worked it out. */
export function headroomWords(l: Pick<MimoVirtualLimitInForce, 'headroom_low_db' | 'headroom_high_db'>): string {
	const { headroom_low_db: low, headroom_high_db: high } = l;
	if (low === null || high === null) return 'Headroom not known before the run: the reference does not say the level of this combination.';
	const [a, b] = [formatNumber(low, 3), formatNumber(high, 3)];
	const range = `Headroom at full level: ${a === b ? a : `${a} to ${b}`} dB`;
	return low < 0
		? `${range}. The reference itself is over the ceiling, by up to ${formatNumber(-low, 3)} dB, so the limit holds the drive down from the start.`
		: `${range}, the ceiling over the level the reference gives this combination.`;
}

/** The limited motions the reference carries and the setup leaves alone, in words, or null. */
export function notHeldWords(v: MimoValidation | null): string | null {
	const m = v?.reference_motions;
	return m && !m.held ? `Carried by the reference, not held in this run: ${m.motions.join(', ')}.` : null;
}
