/**
 * The part of a play that holds the waveform. The service plays and measures a record padded to a
 * power of two samples, so a plot of all of it stands mostly empty beside a short waveform. A time
 * plot opens on the waveform and as much of what follows it as leads it in; View All, a zoom and a
 * range typed in still work on the plot as ever, and nothing sent is left out.
 */

import type { TwrGrid } from '$lib/protocol/twr';
import type { SpectrumView, View } from '$lib/protocol/types';

export type RecordGrid = Pick<TwrGrid, 'fs_hz' | 'record_len' | 'section_start' | 'section_len'>;

/** The seconds of a record a time plot opens on, or null where the grid gives none. */
export function waveformHome(g: RecordGrid | null | undefined): [number, number] | null {
	if (!g || !(g.fs_hz > 0) || !(g.section_len > 0)) return null;
	return [0, Math.min(g.record_len, 2 * g.section_start + g.section_len) / g.fs_hz];
}

const PER_SECOND: Record<string, number> = { s: 1, ms: 1000 };

/** A view of a whole record opened on its waveform; any other view, and one no longer than that, as it came. */
export function atWaveform<V extends View>(view: V, home: readonly [number, number] | null): V {
	if (!home || view.view !== 'spectrum' || view.x_home) return view;
	const unit = PER_SECOND[view.x.unit ?? ''];
	if (!unit) return view;
	const end = home[1] * unit;
	// a play in flight that has not reached the waveform's end is drawn on what has come
	if (!(view as SpectrumView).series.some((s) => s.x.length > 0 && s.x[s.x.length - 1] > end)) return view;
	return { ...view, x_home: [home[0] * unit, end] };
}
