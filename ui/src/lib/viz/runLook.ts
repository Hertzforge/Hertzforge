/**
 * How a run's plots look: the report's way of drawing a channel against its reference. The
 * reference is drawn thin and gray and the measurement bold in teal over it, both solid; the alarm
 * limits are dashed and the abort limits dotted, each named in the legend, and the zones they
 * bound are shaded behind the curves: warm between an alarm line and its abort line, red above the
 * high abort line and blue below the low one. The shade alone would be a meaning told by color.
 * The lines past abort are marked by the service (`regions` of kind `over` and `under`).
 *
 * Presentation only: every edge of a zone is a value of a limit curve the service sent.
 */

import type { Series, SpectrumView } from '$lib/protocol/types';
import type { SeriesOverride } from './paneOptions';
import { snappedRange } from './axes';
import { limitSide, MARKER_ORDER, NAMED_DASHES } from './roles';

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
export const RUN_REFERENCE: SeriesOverride = { width: 1.25, dash: [], dashName: 'thin solid', colorVar: '--series-run-reference', z: 4 };
/**
 * The limits' looks, the patterns the report's captions name: alarm dashed, abort dotted. The colors
 * stay their roles', which tell an upper abort from a lower.
 */
export const LIMIT_LOOKS = {
	tolerance: { width: 1.25, dash: NAMED_DASHES.dashed, dashName: 'dashed' },
	abort: { width: 1.4, dash: NAMED_DASHES.dotted, dashName: 'dotted' }
} as const satisfies Partial<Record<Series['role'], SeriesOverride>>;
const LIMIT_WORDS = { tolerance: 'Alarm limits', abort: 'Abort limits' } as const;

/**
 * Which line is the alarm and which the abort, in words, for a plot whose legend does not say it: one
 * entry for each look of each that is drawn. Neither the color nor the dashes alone tell them apart.
 */
export function limitKey<E extends { series: Pick<Series, 'role'>; styleWords: string; shown: boolean }>(entries: readonly E[]): { words: string; entry: E }[] {
	const out = new Map<string, { words: string; entry: E }>();
	for (const role of ['tolerance', 'abort'] as const)
		for (const entry of entries) if (entry.shown && entry.series.role === role && !out.has(`${role} ${entry.styleWords}`)) out.set(`${role} ${entry.styleWords}`, { words: LIMIT_WORDS[role], entry });
	return [...out.values()];
}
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

/**
 * The runs of points a zone is shaded over, each of two or more: where every edge the zone has is
 * a number, and one a log axis can place.
 */
export function zoneRuns(zone: Zone, logX: boolean, logY: boolean): number[][] {
	const usable = (edge: (number | null)[] | null, i: number) => {
		if (!edge) return true;
		const v = edge[i];
		return v !== null && Number.isFinite(v) && (!logY || v > 0);
	};
	const runs: number[][] = [];
	let run: number[] = [];
	zone.x.forEach((x, i) => {
		if (x !== null && (!logX || x > 0) && usable(zone.upper, i) && usable(zone.lower, i)) run.push(i);
		else if (run.length) (runs.push(run), (run = []));
	});
	if (run.length) runs.push(run);
	return runs.filter((r) => r.length > 1);
}

const sameX = (a: number[], b: number[]) => a.length === b.length && a.every((v, i) => v === b[i]);

/**
 * The zones a view's alarm (`tolerance`) and abort lines bound, and the indices of the lines
 * that bound them. Each record's limits are paired among themselves: a plot of several
 * records names each limit after its record ("101X+/101X+: Alarm, upper"), and the part before
 * the last ": " says whose it is. `limitSide` says which of them are high, which low and which
 * no limit. The alarm zones run from each alarm line to its abort line, or to the plot's edge where
 * there is no abort line; the abort zones from each abort line to the plot's edge. A line whose
 * points do not match the other edge of its zone, or that its record has two of, bounds none.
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
 * A run's view in the report's look: the zones its alarm and abort lines bound shaded (a view that
 * brings its own zones keeps them), and each line's look: the reference thin and gray, the alarm
 * limits dashed, the abort limits dotted. The limits of several records are listed once a role.
 */
export function runLook(view: SpectrumView): { view: SpectrumView; styles: (SeriesOverride | undefined)[] } {
	const zones = view.bands?.length ? [] : limitZones(view.series).zones;
	const shown = zones.length ? { ...view, bands: zones } : view;
	// one measurement (with any line that follows it) is the run's teal; several keep their own
	// colors, so each can be told apart
	const one = shown.series.filter((s) => s.role === 'measured' && s.follows === undefined).length === 1;
	const lines = (role: Series['role']) => shown.series.filter((s) => s.role === role).length;
	const styles = shown.series.map((s): SeriesOverride | undefined => {
		if ((s.role === 'tolerance' || s.role === 'abort') && s.follows === undefined) {
			const look = s.dash ? undefined : LIMIT_LOOKS[s.role];
			return lines(s.role) > 2 ? { ...look, crowd: LIMIT_WORDS[s.role] } : look;
		}
		// a series sent with a dash of its own keeps it
		return s.dash ? undefined : s.role === 'reference' ? RUN_REFERENCE : s.role === 'measured' && one ? RUN_MEASURED : SOLID;
	});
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

/** The level of a specification drawn with no measurement over it: it is what the plot is of. */
export const SPEC_LEVEL: SeriesOverride = { width: 2, dash: [], dashName: 'solid', colorVar: '--text-1', z: 4 };

/**
 * A report's plot of a specification alone: its level is the darkest line there, and not the thin
 * gray that keeps a run's reference under the measurement.
 */
export function levelLook<T extends { view: SpectrumView; styles: (SeriesOverride | undefined)[] }>(looked: T): T {
	if (looked.view.series.some((s) => s.role !== 'reference' && s.role !== 'tolerance' && s.role !== 'abort')) return looked;
	return { ...looked, styles: looked.styles.map((s) => (s === RUN_REFERENCE ? SPEC_LEVEL : s)) };
}

/** A person's looks laid over the run's: what they chose for a line wins. */
export function overRunLook(run: (SeriesOverride | undefined)[], own: (SeriesOverride | undefined)[]): (SeriesOverride | undefined)[] {
	return run.map((r, i) => (own[i] ? { ...r, ...own[i] } : r));
}

/**
 * Several measured curves of one plot, each after the first with a marker of its own: their colors
 * alone would tell them apart only to some. Past the markers there are, the pane's list names them.
 */
export function marksApart<T extends { view: SpectrumView; styles: (SeriesOverride | undefined)[] }>(looked: T): T {
	const curves = looked.view.series.map((s, i) => ({ s, i })).filter(({ s }) => s.role === 'measured' && s.follows === undefined && !s.dash);
	if (curves.length < 2) return looked;
	const styles = looked.view.series.map((_, i) => looked.styles[i]);
	curves.slice(1, MARKER_ORDER.length + 1).forEach(({ i }, k) => (styles[i] = { marker: MARKER_ORDER[k], ...styles[i] }));
	return { ...looked, styles };
}
