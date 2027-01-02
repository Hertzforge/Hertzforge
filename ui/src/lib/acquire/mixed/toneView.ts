/** The Tone Amplitudes preview: the service's tone view, with room around a tone that stands still. */
import type { SpectrumView, View } from '$lib/protocol/types';

/** The room left past the outermost tone, as a factor: a marker at the plot's edge is cut off by it. */
const X_ROOM = 1.15;
const Y_ROOM = 1.5;

export interface ToneView {
	view: SpectrumView;
	/** The amplitudes the plot spans, where a tone stands still; null lets the plot range itself. */
	y: [number, number] | null;
}

/**
 * The service sends a tone that stands still as one point. It is repeated, so its marker is drawn,
 * and the plot opens wider than the tones, so that marker is whole.
 */
export function toneView(views: readonly View[]): ToneView | null {
	const v = views.find((x): x is SpectrumView => x.view === 'spectrum' && x.title === 'Tones' && x.series.length > 0);
	if (!v) return null;
	if (!v.series.some((s) => s.x.length === 1)) return { view: v, y: null };
	const series = v.series.map((s) => (s.x.length === 1 ? { ...s, x: Float64Array.of(s.x[0], s.x[0]), y: Float64Array.of(s.y[0], s.y[0]) } : s));
	const over = (pick: 'x' | 'y', room: number): [number, number] | null => {
		const all = series.flatMap((s) => Array.from(s[pick])).filter((n) => Number.isFinite(n) && n > 0);
		return all.length ? [Math.min(...all) / room, Math.max(...all) * room] : null;
	};
	const x = over('x', X_ROOM);
	return { view: { ...v, series, ...(x ? { x_home: x } : {}) }, y: over('y', Y_ROOM) };
}
