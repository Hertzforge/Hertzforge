/** Number formatting for readouts and ticks. Display only: no numerics beyond rounding. */

const SUBNORMAL = 1e-5;

/** Compact, significant-figure formatting with no trailing zeros ("0.0412", "1250", "3.2e-6"). */
export function formatNumber(v: number, sig = 4): string {
	if (!Number.isFinite(v)) return v > 0 ? 'inf' : v < 0 ? '-inf' : '-';
	if (v === 0) return '0';
	const a = Math.abs(v);
	if (a < SUBNORMAL || a >= 1e7) return v.toExponential(Math.max(0, sig - 2)).replace('e+', 'e');
	const decimals = Math.max(0, sig - 1 - Math.floor(Math.log10(a)));
	return trimZeros(v.toFixed(Math.min(decimals, 8)));
}

/** Fixed significant figures, keeping trailing zeros, for readouts that must not jitter in width. */
export function formatFixed(v: number, sig = 4): string {
	if (!Number.isFinite(v)) return '-';
	if (v === 0) return '0';
	const a = Math.abs(v);
	if (a < SUBNORMAL || a >= 1e7) return v.toExponential(Math.max(0, sig - 1)).replace('e+', 'e');
	const decimals = Math.max(0, sig - 1 - Math.floor(Math.log10(a)));
	return v.toFixed(Math.min(decimals, 8));
}

/** The least tick written as a plain decimal: under it the zeros are hard to count. */
const PLAIN_TICK = 1e-4;

/** Tick label: plain decimals between 1e-4 and 1e6, exponent form outside ("5e-5", "1.25e-6"). */
export function formatTick(v: number): string {
	if (v === 0) return '0';
	const a = Math.abs(v);
	const v6 = Number(v.toPrecision(6));
	if (Math.abs(v6) < PLAIN_TICK || a >= 1e6) return v6.toExponential().replace('e+', 'e');
	if (a >= 10000) return v.toFixed(0).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
	if (a >= 1000) return v.toFixed(0);
	return String(v6);
}

export function trimZeros(s: string): string {
	return s.includes('.') ? s.replace(/\.?0+$/, '') : s;
}

/** Thousands separators for counts ("16,261"). */
export function formatCount(n: number): string {
	return Math.round(n).toLocaleString('en-US');
}

/** A count with its noun, singular for one: `1 record`, `4,096 points`. */
export function counted(n: number, one: string, many = `${one}s`): string {
	return `${formatCount(n)} ${Math.round(n) === 1 ? one : many}`;
}

export function withUnit(text: string, unit: string | null | undefined): string {
	return unit ? `${text} ${unit}` : text;
}

/** An axis or a table heading with its unit: "Frequency (Hz)", the same in 2-D and 3-D. */
export function titled(name: string, unit: string | null | undefined): string {
	return unit ? `${name} (${unit})` : name;
}

/** A signed level in dB: "+2.4 dB", "-0.8 dB", "0.0 dB"; "-" for no value. */
export function formatDb(v: number | null | undefined, digits = 1): string {
	if (v === null || v === undefined || !Number.isFinite(v)) return '-';
	const s = Math.abs(v).toFixed(digits);
	const sign = Number(s) === 0 ? '' : v > 0 ? '+' : '-';
	return `${sign}${s} dB`;
}
