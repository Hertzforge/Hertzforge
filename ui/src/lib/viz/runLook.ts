/**
 * How a run's plots look: the report's way of drawing a channel against its reference. Every
 * line is solid; the reference is drawn wide and gray behind the measurement; the alarm and abort
 * lines are not drawn as lines but as the zones they bound, shaded behind the curves: warm
 * between an alarm line and its abort line, red above the high abort line and blue below the low
 * one. The lines past abort are marked by the service (`regions` of kind `over` and `under`).
 *
 * Presentation only: every edge of a zone is a value of a limit curve the service sent.
 */

import type { Series, SpectrumView } from '$lib/protocol/types';
import type { SeriesOverride } from './paneOptions';

export type Zone = NonNullable<SpectrumView['bands']>[number];

/** The zones' and the past-abort marks' colors, the same on every plot that shades them. */
export const ZONE_COLORS = { warning: '#d9a441', over: '#d6453d', under: '#3d7fd6' } as const;
/** How strongly a zone is shaded, and a past-abort mark over it. */
export const ZONE_ALPHA = { warning: 0.16, over: 0.2, under: 0.2 } as const;
export const MARK_ALPHA = 0.45;

/** The reference's look on a run's plot: the report's wide gray line, behind the measurement. */
export const RUN_REFERENCE: SeriesOverride = { width: 3.2, dash: [], dashName: 'wide solid', colorVar: '--series-specification' };
const SOLID: SeriesOverride = { dash: [], dashName: 'solid' };

/** A limit curve's side, from the name it is sent under ("Abort high", "Tolerance low"). */
function sideOf(s: Pick<Series, 'name'>): 'high' | 'low' | null {
	const name = s.name.trim().toLowerCase();
	return name.endsWith(' high') ? 'high' : name.endsWith(' low') ? 'low' : null;
}

/**
 * A limit curve's points as a zone's edge: across each line's bin for a density, else at its
 * points. A decimated limit is drawn at the edge of its column that leaves the zone smallest:
 * a high line at the column's largest value, a low one at its smallest.
 */
function edgeOf(s: Series, side: 'high' | 'low'): { x: number[]; y: (number | null)[] } {
	const values = side === 'low' && s.y_min ? s.y_min : s.y;
	const n = Math.min(s.y.length, values.length);
	const finite = (v: number) => (Number.isFinite(v) ? v : null);
	const x: number[] = [];
	const y: (number | null)[] = [];
	if (s.edges && s.edges.length === s.y.length + 1) {
		for (let i = 0; i < n; i++) {
			x.push(s.edges[i], s.edges[i + 1]);
			y.push(finite(values[i]), finite(values[i]));
		}
	} else {
		for (let i = 0; i < n; i++) {
			x.push(s.x[i]);
			y.push(finite(values[i]));
		}
	}
	return { x, y };
}

const sameX = (a: number[], b: number[]) => a.length === b.length && a.every((v, i) => v === b[i]);

/**
 * The zones a view's alarm (`tolerance`) and abort lines bound, and the indices of the lines
 * turned into them. A pair is read by its names' ends, high and low. The warning zones run from
 * each alarm line to its abort line, or to the plot's edge where there is no abort line; the
 * abort zones from each abort line to the plot's edge. A line whose points do not match the
 * other edge of its zone is left drawn as a line.
 */
export function limitZones(series: readonly Series[]): { zones: Zone[]; limits: number[] } {
	const find = (role: Series['role'], side: 'high' | 'low') => {
		const matches = series.flatMap((s, i) => (s.role === role && sideOf(s) === side ? [i] : []));
		return matches.length === 1 ? matches[0] : -1;
	};
	const alarm = { high: find('tolerance', 'high'), low: find('tolerance', 'low') };
	const abort = { high: find('abort', 'high'), low: find('abort', 'low') };
	const edge = (i: number, side: 'high' | 'low') => (i < 0 ? null : edgeOf(series[i], side));
	const zones: Zone[] = [];
	const limits = new Set<number>();
	for (const side of ['high', 'low'] as const) {
		const al = edge(alarm[side], side);
		const ab = edge(abort[side], side);
		if (ab) {
			zones.push(side === 'high' ? { kind: 'over', x: ab.x, lower: ab.y, upper: null } : { kind: 'under', x: ab.x, lower: null, upper: ab.y });
			limits.add(abort[side]);
		}
		if (al && (!ab || sameX(al.x, ab.x))) {
			const far = ab ? ab.y : null;
			zones.push(side === 'high' ? { kind: 'warning', x: al.x, lower: al.y, upper: far } : { kind: 'warning', x: al.x, lower: far, upper: al.y });
			limits.add(alarm[side]);
		}
	}
	return { zones, limits: [...limits].sort((a, b) => a - b) };
}

/**
 * A run's view in the report's look: its alarm and abort lines turned into zones (a view that
 * brings its own zones keeps them), and each remaining line's look: solid, the reference wide
 * and gray. A follower's index is moved to stay on its own line.
 */
export function runLook(view: SpectrumView): { view: SpectrumView; styles: (SeriesOverride | undefined)[] } {
	let shown = view;
	if (!view.bands?.length) {
		const { zones, limits } = limitZones(view.series);
		if (zones.length) {
			const gone = new Set(limits);
			const index = new Map<number, number>();
			view.series.forEach((_, i) => {
				if (!gone.has(i)) index.set(i, index.size);
			});
			const series = view.series.flatMap((s, i) => {
				if (gone.has(i)) return [];
				if (s.follows === undefined) return [s];
				const to = index.get(s.follows);
				const out = { ...s };
				if (to === undefined) delete out.follows;
				else out.follows = to;
				return [out];
			});
			shown = { ...view, series, bands: zones };
		}
	}
	const styles = shown.series.map((s) => (s.role === 'reference' ? RUN_REFERENCE : SOLID));
	return { view: shown, styles };
}

/** A person's looks laid over the run's: what they chose for a line wins. */
export function overRunLook(run: (SeriesOverride | undefined)[], own: (SeriesOverride | undefined)[]): (SeriesOverride | undefined)[] {
	return run.map((r, i) => (own[i] ? { ...r, ...own[i] } : r));
}
