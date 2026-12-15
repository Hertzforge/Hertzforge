/**
 * A run's spectrum on octave bands: what a plot shows when the person picks Bands over Lines.
 * Every density the service banded (`octave`) is drawn on the view's bands, flat across each, and
 * each measured density is drawn again on its own lines, translucent behind the bands, so a
 * narrow peak the bands average out still shows. The marks of lines past abort stay the lines'.
 *
 * Presentation only: every value drawn is one the service sent.
 */

import type { Series, SpectrumView } from '$lib/protocol/types';

/** How strongly the lines are drawn behind the bands. */
export const LINES_ALPHA = 0.35;

/** Whether a view can be drawn on bands: the service sent its bands and a density on them. */
export function hasBands(view: SpectrumView): boolean {
	return !!view.octave && view.series.some((s) => s.octave);
}

function withoutOctave(s: Series): Series {
	const out = { ...s };
	delete out.octave;
	return out;
}

/**
 * `view` on its octave bands, and how many lines it gains: each measured density on its own
 * lines, added after every other series as a follower of its banded self (so it takes that
 * series' color), to be drawn at `LINES_ALPHA`. A view without bands is returned as it is.
 */
export function bandedView(view: SpectrumView): { view: SpectrumView; lines: number } {
	const o = view.octave;
	if (!o || !hasBands(view)) return { view, lines: 0 };
	const banded = view.series.map((s): Series => {
		if (!s.octave) return withoutOctave(s);
		const out: Series = { ...s, x: o.x, y: s.octave, edges: o.edges, shape: 'steps' };
		delete out.octave;
		delete out.y_min;
		return out;
	});
	const lines = view.series.flatMap((s, i): Series[] =>
		s.role === 'measured' && s.octave && s.follows === undefined ? [{ ...withoutOctave(s), name: `${s.name} (lines)`, follows: i }] : []
	);
	return { view: { ...view, series: [...banded, ...lines] }, lines: lines.length };
}
