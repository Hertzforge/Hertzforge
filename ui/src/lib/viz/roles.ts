/**
 * Series roles: line style first, color second, so no meaning rests on hue alone.
 * measured solid, reference dashed, limit dash-dot-dot (a ceiling the controller holds a
 * channel under; it never aborts), drive thin solid, alarm limits dashed and abort limits dotted
 * over the zones they bound (runLook.ts), in their zone's color: alarm yellow, an upper abort red,
 * a lower one blue. A broken line is drawn over a solid one: under it, it cannot be seen at all.
 */

import type { Role, Series } from '$lib/protocol/types';
import { colormap } from './colormap';

export interface RoleStyle {
	/** Canvas dash pattern in CSS pixels; empty for solid. */
	dash: number[];
	width: number;
	/** CSS custom property holding the color. */
	colorVar: string;
	/** Short words for the legend, naming the line style. */
	styleName: string;
	/** Draw order: higher draws later (on top). */
	z: number;
}

/** The patterns limits are told apart by, by name, in CSS pixels: the analysis service sends the same ones (`report.views.DASHES`). */
export const NAMED_DASHES: Record<'dashed' | 'dotted' | 'dash-dot', number[]> = { dashed: [8, 5], dotted: [2, 3], 'dash-dot': [9, 3, 2, 3] };

export const ROLE_STYLES: Record<Role, RoleStyle> = {
	measured: { dash: [], width: 1.6, colorVar: '--series-measured', styleName: 'solid', z: 5 },
	reference: { dash: [7, 4], width: 1.6, colorVar: '--series-reference', styleName: 'dashed', z: 6 },
	tolerance: { dash: NAMED_DASHES.dashed, width: 1.25, colorVar: '--series-tolerance', styleName: 'dashed', z: 2 },
	abort: { dash: NAMED_DASHES.dotted, width: 1.4, colorVar: '--series-abort', styleName: 'dotted', z: 3 },
	limit: { dash: [10, 3, 1.5, 3, 1.5, 3], width: 1.7, colorVar: '--series-limit', styleName: 'dash-dot-dot', z: 5.5 },
	drive: { dash: [], width: 1, colorVar: '--series-drive', styleName: 'thin solid', z: 1 },
	other: { dash: [], width: 1.4, colorVar: '--series-other', styleName: 'solid', z: 1 }
};

/** Extra measured series in one pane step through the blue family, then gray. */
const MEASURED_VARIANTS = ['--series-measured', '--series-measured-2', '--series-measured-3'];

/**
 * Which side of its line a limit is: what the service says (`limit_side`), else what its name
 * does: the control service names its lines "... high" and "... low", the analysis service
 * "..., upper" and "..., lower", and a level crossed downward "... below". Null for a line said to
 * be no limit, and when the name says neither.
 */
export function limitSide(s: Pick<Series, 'name' | 'limit_side'>): 'high' | 'low' | null {
	if (s.limit_side) return s.limit_side === 'upper' ? 'high' : s.limit_side === 'lower' ? 'low' : null;
	const name = s.name.trim().toLowerCase();
	if (['high', 'upper', 'above'].some((w) => name.endsWith(` ${w}`))) return 'high';
	return ['low', 'lower', 'below'].some((w) => name.endsWith(` ${w}`)) ? 'low' : null;
}

/** A lower abort line is drawn in the color of the zone below it, as the zone is shaded. */
function limitColorVar(s: Pick<Series, 'role' | 'limit_side'> & { name?: string }, nth: number): string {
	return s.role === 'abort' && limitSide({ ...s, name: s.name ?? '' }) === 'low' ? '--series-abort-low' : roleColorVar(s.role, nth);
}

/** What a line is, in words: its role, or for one no role is known for, only that it is a line. */
export const roleWords = (role: Role): string => (role in ROLE_STYLES && role !== 'other' ? `${role} line` : 'line');

export function roleColorVar(role: Role, nthOfRole: number): string {
	if (role === 'measured' || role === 'other') return MEASURED_VARIANTS[nthOfRole % MEASURED_VARIANTS.length];
	// a role this shell does not know is drawn plainly, as its style is, and never stops the plot
	return (ROLE_STYLES[role] ?? ROLE_STYLES.other).colorVar;
}

/** How one series of a view is drawn. */
export interface SeriesLook {
	style: RoleStyle;
	colorVar: string;
	/** A color of its own, in place of `colorVar`: a curve of a plot of more records than the role has colors. */
	color?: string;
	/** A follower: drawn, but not listed in the legend. */
	follows: boolean;
}

/** The part of viridis a curve is drawn from, short of the yellow end that washes out on a light background. */
const VIRIDIS_SPAN = 0.85;

/** The `n`th of `count` curves' color, spaced evenly along viridis. */
export function viridisColor(n: number, count: number): string {
	const [r, g, b] = colormap(count > 1 ? (n / (count - 1)) * VIRIDIS_SPAN : 0);
	return `rgb(${Math.round(r * 255)} ${Math.round(g * 255)} ${Math.round(b * 255)})`;
}

/** A follower's dash: the reference role's, so it reads as dashed beside its solid measurement. */
const FOLLOWER_DASH = ROLE_STYLES.reference.dash;

function stopColor(t: number): string {
	const [r, g, b] = colormap(t, [0, 0, 0], 0);
	return `#${[r, g, b].map((c) => Math.round(c * 255).toString(16).padStart(2, '0')).join('')}`;
}

/**
 * The two colors a plot of two lines compares them in: viridis' fifth and ninth of its eleven
 * stops, far apart in lightness as well as hue, so they read apart with any color vision and in
 * grayscale. The fifth stop, not the fourth: the fourth's dark blue was lost on the dark theme's
 * background. The same on either theme, so a comparison looks the same wherever it is read.
 */
export const PAIR_COLORS: readonly [string, string] = [stopColor(0.4), stopColor(0.8)];

/**
 * The look of each of a view's series. Series step through their role's colors in order; a
 * follower (`follows`, an earlier series that is not itself a follower) takes its measurement's
 * color dashed and draws just above it. A plot of two lines alone, one following the other, is
 * a comparison of the two: both are drawn solid, in `PAIR_COLORS`, and both are listed. A
 * `follows` that names no such series is ignored. A `color` the service sends replaces the role's,
 * and a `dash` its line style. `behind` says which are drawn faint behind the others (a density's
 * own lines behind its bands): one of those is the measurement again, and no comparison.
 */
export function seriesLooks(series: (Pick<Series, 'role' | 'follows' | 'color' | 'dash' | 'dash_name' | 'limit_side'> & { name?: string })[], behind: (index: number) => boolean = () => false): SeriesLook[] {
	const counts: Partial<Record<Role, number>> = {};
	const looks: SeriesLook[] = [];
	// more measured curves than the blue family has colors: each its own, along viridis, since
	// ordinary curves never share a color
	const isFollower = (s: Pick<Series, 'follows'>, i: number) => s.follows !== undefined && s.follows < i;
	if (series.length === 2 && series[1].follows === 0 && !behind(1) && !series[0].color && !series[1].color) {
		const style = ROLE_STYLES[series[0].role] ?? ROLE_STYLES.other;
		return [
			{ style, colorVar: roleColorVar(series[0].role, 0), color: PAIR_COLORS[0], follows: false },
			{ style: { ...style, z: style.z + 0.5 }, colorVar: roleColorVar(series[0].role, 1), color: PAIR_COLORS[1], follows: false }
		];
	}
	const measured = series.filter((s, i) => s.role === 'measured' && !isFollower(s, i)).length;
	const spread = measured > MEASURED_VARIANTS.length;
	series.forEach((s, i) => {
		const followed = isFollower(s, i) ? looks[s.follows as number] : undefined;
		if (followed && !followed.follows) {
			const style = { ...followed.style, dash: FOLLOWER_DASH, styleName: 'dashed', z: followed.style.z + 0.5 };
			looks.push({ style, colorVar: followed.colorVar, color: followed.color, follows: true });
			return;
		}
		const nth = (counts[s.role] = (counts[s.role] ?? -1) + 1);
		const color = s.color ?? (spread && s.role === 'measured' ? viridisColor(nth, measured) : undefined);
		const own = ROLE_STYLES[s.role] ?? ROLE_STYLES.other;
		const style = s.dash ? { ...own, dash: s.dash, styleName: s.dash_name ?? 'dashed' } : own;
		looks.push({ style, colorVar: limitColorVar(s, nth), color, follows: false });
	});
	return looks;
}

/** What is picked or dragged on a plot, where it is drawn on a canvas: `--series-picked`. */
export const PICKED = '#e69f00';

/**
 * Colors a person may give a line: the Okabe and Ito set, chosen to stay apart under the common
 * color-vision deficiencies. Each has a name for the menu and the legend, and a line given one
 * keeps its dash and its marker, so color is never the only cue.
 */
export const TRACE_COLORS: readonly { id: string; words: string; hex: string }[] = [
	{ id: 'orange', words: 'Orange', hex: '#e69f00' },
	{ id: 'sky', words: 'Sky Blue', hex: '#56b4e9' },
	{ id: 'green', words: 'Bluish Green', hex: '#009e73' },
	{ id: 'yellow', words: 'Yellow', hex: '#f0e442' },
	{ id: 'blue', words: 'Blue', hex: '#0072b2' },
	{ id: 'vermillion', words: 'Vermillion', hex: '#d55e00' },
	{ id: 'purple', words: 'Reddish Purple', hex: '#cc79a7' },
	{ id: 'gray', words: 'Gray', hex: '#999999' }
];

/** The palette entry for a color, matched without regard to case; undefined when it is not one. */
export function traceColor(hex: string | null | undefined): { id: string; words: string; hex: string } | undefined {
	const h = hex?.toLowerCase();
	return h ? TRACE_COLORS.find((c) => c.hex === h) : undefined;
}

/**
 * The dash patterns a line may be given, with their words. Dotted and dash-dot are the
 * named patterns, whichever role is drawn in them.
 */
export const DASH_STYLES = {
	solid: { dash: ROLE_STYLES.measured.dash, words: 'solid' },
	dashed: { dash: ROLE_STYLES.reference.dash, words: 'dashed' },
	dotted: { dash: NAMED_DASHES.dotted, words: 'dotted' },
	dashdot: { dash: NAMED_DASHES['dash-dot'], words: 'dash-dot' }
} as const satisfies Record<string, { dash: readonly number[]; words: string }>;

export type MarkerShape = 'circle' | 'square' | 'triangle' | 'diamond' | 'cross';

/** Markers in the order a plot hands them out, with their words for the legend. */
export const MARKER_WORDS: Record<MarkerShape, string> = {
	circle: 'circles',
	square: 'squares',
	triangle: 'triangles',
	diamond: 'diamonds',
	cross: 'crosses'
};
export const MARKER_ORDER: MarkerShape[] = ['circle', 'square', 'triangle', 'diamond', 'cross'];
