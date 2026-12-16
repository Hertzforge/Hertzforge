/**
 * A run's spectrum on octave bands: what a plot shows when the person picks Bands over Lines.
 * Every density the service banded (`octave`) is drawn on the view's bands of the width chosen,
 * flat across each, and each measured density is drawn again on its own lines, translucent
 * behind the bands, so a narrow peak the bands average out still shows. The marks of lines past
 * abort stay the lines'.
 *
 * Presentation only: every value drawn is one the service sent, on every width it offers; the
 * choice of width only picks among them.
 */

import type { Series, SpectrumView } from '$lib/protocol/types';

/** How strongly the lines are drawn behind the bands. */
export const LINES_ALPHA = 0.35;

/** Whether a view can be drawn on bands: the service sent its bands and a density on them. */
export function hasBands(view: SpectrumView): boolean {
	return !!view.octave?.widths.length && view.series.some((s) => s.octave);
}

/** The widths a view is offered on, bands to the octave, coarsest first. */
export function bandWidths(view: SpectrumView): number[] {
	return view.octave?.widths.map((w) => w.per_octave) ?? [];
}

/** The width a view is drawn on: the one chosen when it is offered, else the view's default. */
export function bandWidth(view: SpectrumView, chosen: number | null | undefined): number | null {
	const o = view.octave;
	if (!o?.widths.length) return null;
	if (chosen != null && o.widths.some((w) => w.per_octave === chosen)) return chosen;
	return o.widths.some((w) => w.per_octave === o.default) ? o.default : o.widths[0].per_octave;
}

/** A width as a person reads it: "1/3 octave", or "Octave" for one band to the octave. */
export function widthName(perOctave: number): string {
	return perOctave === 1 ? 'Octave' : `1/${perOctave} octave`;
}

function withoutOctave(s: Series): Series {
	const out = { ...s };
	delete out.octave;
	return out;
}

/**
 * `view` on its octave bands of width `chosen` (or the view's default when that width is not
 * offered), and how many lines it gains: each measured density on its own lines, added after
 * every other series as a follower of its banded self (so it takes that series' color), to be
 * drawn at `LINES_ALPHA`. A view without bands is returned as it is.
 */
export function bandedView(view: SpectrumView, chosen?: number | null): { view: SpectrumView; lines: number } {
	const o = view.octave;
	const width = bandWidth(view, chosen);
	if (!o || width === null || !hasBands(view)) return { view, lines: 0 };
	const k = o.widths.findIndex((w) => w.per_octave === width);
	const grid = o.widths[k];
	const banded = view.series.map((s): Series => {
		const y = s.octave?.[k];
		if (!y) return withoutOctave(s);
		const out: Series = { ...s, x: grid.x, y, edges: grid.edges, shape: 'steps' };
		delete out.octave;
		delete out.y_min;
		return out;
	});
	const lines = view.series.flatMap((s, i): Series[] =>
		s.role === 'measured' && s.octave?.[k] && s.follows === undefined ? [{ ...withoutOctave(s), name: `${s.name} (lines)`, follows: i }] : []
	);
	return { view: { ...view, series: [...banded, ...lines] }, lines: lines.length };
}
