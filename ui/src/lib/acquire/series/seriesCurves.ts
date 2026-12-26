/**
 * A test's reference at one control gauge, as issued and as tailored, as the house plot draws it:
 * the issued one dashed, the tailored one solid over it (`viz/roles.ts`). Both are the control
 * service's numbers.
 */
import type { SeriesCurves } from '$lib/protocol/series';
import type { SpectrumView } from '$lib/protocol/types';

export function curvesView(c: SeriesCurves, gauge: number, unit: string | null): SpectrumView {
	const g = c.gauges[gauge];
	const x = Float64Array.from(g.frequency_hz);
	return {
		view: 'spectrum',
		title: `${c.test}, ${g.gauge}`,
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		y: { label: 'PSD', unit: unit === null ? null : `${unit}²/Hz`, scale: 'log' },
		series: [
			{ name: 'Issued', role: 'reference', x, y: Float64Array.from(g.issued) },
			...(g.tailored ? [{ name: c.revision ? `Tailored, revision ${c.revision}` : 'Tailored', role: 'measured' as const, x, y: Float64Array.from(g.tailored) }] : [])
		]
	};
}

/** The largest change either way over the band, in dB, for the line under the plot; null with no tailored curve. */
export function largestChange(c: SeriesCurves, gauge: number): { db: number; hz: number } | null {
	const g = c.gauges[gauge];
	let worst: { db: number; hz: number } | null = null;
	g.tailored?.forEach((t, i) => {
		const db = 10 * Math.log10(t / g.issued[i]);
		if (Number.isFinite(db) && (worst === null || Math.abs(db) > Math.abs(worst.db))) worst = { db, hz: g.frequency_hz[i] };
	});
	return worst;
}
