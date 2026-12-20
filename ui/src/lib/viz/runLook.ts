/**
 * How a run's plots look: the report's way of drawing a channel against its reference. Every
 * line is solid; the reference is drawn thin and gray, the measurement bold in teal over it; the alarm and abort
 * lines are not drawn as lines but as the zones they bound, shaded behind the curves: warm
 * between an alarm line and its abort line, red above the high abort line and blue below the low
 * one. The lines past abort are marked by the service (`regions` of kind `over` and `under`).
 *
 * Presentation only: every edge of a zone is a value of a limit curve the service sent.
 */

import type { Series, SpectrumView } from '$lib/protocol/types';
import type { SeriesOverride } from './paneOptions';
import { snappedRange } from './axes';
import { limitSide } from './roles';

export type Zone = NonNullable<SpectrumView['bands']>[number];

/** The zones' and the past-abort marks' colors, the same on every plot that shades them. */
export const ZONE_COLORS = { warning: '#d9a441', over: '#d6453d', under: '#3d7fd6' } as const;
/** How strongly a zone is shaded, and a past-abort mark over it. */
export const ZONE_ALPHA = { warning: 0.16, over: 0.2, under: 0.2 } as const;
export const MARK_ALPHA = 0.45;

/**
 * How strongly each of a plot's zones is shaded when several records' zones lie over one
 * another: the shade that `count` zones laid over each other add up to `ZONE_ALPHA`, so a
 * plot of many records reads as one of a single record where all of them agree, and fainter
 * where only some do. `count` is the records whose zones are drawn.
 */
export function stackedAlpha(kind: keyof typeof ZONE_ALPHA, count: number): number {
	return 1 - (1 - ZONE_ALPHA[kind]) ** (1 / Math.max(1, count));
}

/** The records whose zones a view's bands hold: each has at most one zone a side past abort. */
export function zoneCount(bands: readonly Zone[]): number {
	const of = (kind: Zone['kind']) => bands.filter((b) => b.kind === kind).length;
	return Math.max(1, of('over'), of('under'), Math.ceil(of('warning') / 2));
}

/**
 * The reference's look on a run's plot: a thin gray line, so the measurement over it and the
 * zones behind it stay readable.
 */
export const RUN_REFERENCE: SeriesOverride = { width: 1.25, dash: [], dashName: 'thin solid', colorVar: '--series-run-reference' };
/**
 * The measurement's look on a run's plot: the boldest line, in teal, a hue none of the zones
 * use, with a thin gap in the background color parting it from the reference under it.
 */
export const RUN_MEASURED: SeriesOverride = { width: 2, dash: [], dashName: 'solid', colorVar: '--series-run-measured', halo: true };
const SOLID: SeriesOverride = { dash: [], dashName: 'solid' };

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
 * turned into them. Each record's limits are paired among themselves: a plot of several
 * records names each limit after its record ("101X+/101X+: Alarm, upper"), and the part before
 * the last ": " says whose it is. A pair is read by its names' ends, high and low. The alarm
 * zones run from each alarm line to its abort line, or to the plot's edge where there is no
 * abort line; the abort zones from each abort line to the plot's edge. A line whose points do
 * not match the other edge of its zone, or that its record has two of, is left drawn as a line.
 */
export function limitZones(series: readonly Series[]): { zones: Zone[]; limits: number[] } {
	const owners = new Map<string, number[]>();
	series.forEach((s, i) => {
		if (s.role !== 'tolerance' && s.role !== 'abort') return;
		const cut = s.name.lastIndexOf(': ');
		const owner = cut < 0 ? '' : s.name.slice(0, cut);
		owners.set(owner, [...(owners.get(owner) ?? []), i]);
	});
	const zones: Zone[] = [];
	const limits = new Set<number>();
	for (const own of owners.values()) {
		const find = (role: Series['role'], side: 'high' | 'low') => {
			const matches = own.filter((i) => series[i].role === role && limitSide(series[i]) === side);
			return matches.length === 1 ? matches[0] : -1;
		};
		const alarm = { high: find('tolerance', 'high'), low: find('tolerance', 'low') };
		const abort = { high: find('abort', 'high'), low: find('abort', 'low') };
		const edge = (i: number, side: 'high' | 'low') => (i < 0 ? null : edgeOf(series[i], side));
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
	// one measurement (with any line that follows it) is the run's teal; several keep their own
	// colors, so each can be told apart
	const one = shown.series.filter((s) => s.role === 'measured' && s.follows === undefined).length === 1;
	const styles = shown.series.map((s) => (s.role === 'reference' ? RUN_REFERENCE : s.role === 'measured' && one ? RUN_MEASURED : SOLID));
	return { view: shown, styles };
}

/**
 * A view in the run look where it has limits to shade (its own zones, or each record's alarm
 * and abort lines), else as it was sent: a plot with no limits keeps its own lines.
 */
export function limitLook(view: SpectrumView): { view: SpectrumView; styles: (SeriesOverride | undefined)[] } {
	const looked = runLook(view);
	return looked.view.bands?.length ? looked : { view, styles: [] };
}

/**
 * The looks of the shares outside tolerance, in the colors of the limits they are outside of:
 * amber for alarm, which stops nothing, red for abort. The worst control's share, the one that
 * reaches the zone when the run aborts, is the boldest; all controls' is dashed beside it.
 */
export const SHARE_LOOKS: Record<'measured' | 'reference' | 'other', SeriesOverride> = {
	measured: { width: 1.5, dash: [], dashName: 'solid', colorVar: '--series-tolerance' },
	reference: { width: 1.25, dash: [4, 3], dashName: 'dashed', colorVar: '--series-abort' },
	other: { width: 2.5, dash: [], dashName: 'bold', colorVar: '--series-abort' }
};

/**
 * The y range of shares in percent: from zero to past the largest share and the level a limit
 * trips at, at most 100, so the room left before the limit can be read even while the shares
 * are far under it. The limit is drawn as a zone, which the plot's own range does not count.
 */
export function shareRange(view: Pick<SpectrumView, 'series'>): [number, number] {
	let top = 0;
	for (const s of view.series) for (const y of s.y) if (Number.isFinite(y) && y > top) top = y;
	return [0, top > 0 ? Math.min(100, snappedRange(0, top)[1]) : 1];
}

/**
 * Whether a live view's x axis grows with the run (its x is run time, not frequency), so the
 * pane must range it anew on each update instead of keeping the range it first drew.
 */
export function growsWithRun(view: Pick<SpectrumView, 'x'>): boolean {
	return view.x.unit === 's';
}

/** A person's looks laid over the run's: what they chose for a line wins. */
export function overRunLook(run: (SeriesOverride | undefined)[], own: (SeriesOverride | undefined)[]): (SeriesOverride | undefined)[] {
	return run.map((r, i) => (own[i] ? { ...r, ...own[i] } : r));
}
