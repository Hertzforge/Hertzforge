/**
 * Looks that tell every curve of a plot from every other without its color: a dash pattern, then a
 * marker, then a width, and the words of all three in the legend. What a source is (field, lab,
 * model or table) has a pattern of its own, the same on the plot and on its tag, and its class and
 * whether it is simulated are written after its name. Presentation only: no value is changed.
 */

import type { Series, SourceClass, SpectrumView } from '$lib/protocol/types';
import type { SeriesOverride } from './paneOptions';
import { limitSide, MARKER_ORDER, ROLE_STYLES } from './roles';

/** What a source curve is of. */
export interface SourceMark {
	class: SourceClass;
	/** Simulated data, not hardware. */
	simulated: boolean;
	/** The routes of the map it came by, where it was mapped. */
	reached?: string;
	/** Said in place of the class, for one a map to a component gave. */
	tag?: 'mapped';
}

interface Pattern {
	dash: readonly number[];
	name: string;
}

const SOLID: Pattern = { dash: [], name: 'solid' };
const LONG: Pattern = { dash: [15, 5], name: 'long dashes' };
const DOTTED: Pattern = { dash: [2, 3], name: 'dotted' };
const DASH_DOT: Pattern = { dash: [9, 3, 2, 3], name: 'dash-dot' };
const SHORT: Pattern = { dash: [4, 3], name: 'short dashes' };
const DASHED: Pattern = { dash: ROLE_STYLES.reference.dash, name: ROLE_STYLES.reference.styleName };
const DASH_DOT_DOT: Pattern = { dash: ROLE_STYLES.limit.dash, name: `heavy ${ROLE_STYLES.limit.styleName}` };

/** The pattern of each class of source: on its tag and on its curves. */
export const CLASS_PATTERNS: Record<SourceClass, Pattern> = { field: SOLID, lab: LONG, model: DOTTED, table: DASH_DOT };

/** The color of each class, a second cue: tokens that read on the plot's ground in either theme. */
const CLASS_COLORS: Record<SourceClass, string> = { field: '--series-run-measured', lab: '--series-measured', model: '--series-other', table: '--series-measured-3' };

/** What a source is in words, as they follow its name on a plot. */
export function markWords(mark: SourceMark): string {
	return `${(mark.tag ?? mark.class).toUpperCase()}${mark.class === 'model' && !mark.tag ? ' prediction' : ''}${mark.simulated ? ', simulated' : ''}${mark.reached ? `, ${mark.reached}` : ''}`;
}

const MARKERS = [null, ...MARKER_ORDER] as const;
/** Factors on a line's width, once every marker is taken, with their words. */
const WIDTHS = [
	{ times: 1, word: '' },
	{ times: 2, word: 'bold ' },
	{ times: 0.55, word: 'thin ' }
];

/** The patterns a curve that is not a source may take: its role's own first. */
function patternsOf(role: Series['role']): Pattern[] {
	if (role === 'reference') return [DASHED, SOLID, LONG, DASH_DOT, DOTTED];
	if (role === 'limit') return [DASH_DOT_DOT];
	if (role === 'tolerance' || role === 'abort') return [SHORT];
	return [SOLID, LONG, DOTTED, DASH_DOT, DASHED];
}

/** The looks one pattern gives, with every marker and width. */
const LOOKS = MARKERS.length * WIDTHS.length;

/** Two limits of one role and one name: which is the upper and which the lower, added to their names. */
function sided(series: Series[]): Series[] {
	const middle = (s: Series) => s.y[Math.floor(s.y.length / 2)];
	return series.map((s, i) => {
		if (!['limit', 'tolerance', 'abort'].includes(s.role) || limitSide(s)) return s;
		const pair = series.filter((o, k) => k !== i && o.role === s.role && o.name === s.name);
		if (pair.length !== 1 || !(middle(s) !== middle(pair[0]))) return s;
		return { ...s, name: `${s.name}, ${middle(s) > middle(pair[0]) ? 'upper' : 'lower'}` };
	});
}

/**
 * The view with what each source is written after its name, and a look per curve that no other curve
 * of it has. Where a class has more curves than its pattern has looks, they all take the plain one
 * and are marked a `crowd`, which the pane lists as one and names under the pointer. `markOf` says what the source a curve is of is, from the curve's name; null for a curve
 * of no source. A curve that follows another keeps the look the pane gives it.
 */
export function apartLook(view: SpectrumView, markOf: (series: Series, view: SpectrumView) => SourceMark | null): { view: SpectrumView; styles: (SeriesOverride | undefined)[] } {
	const taken = new Set<string>();
	const styles: (SeriesOverride | undefined)[] = [];
	const marks = view.series.map((s) => (s.follows === undefined && (s.role === 'measured' || s.role === 'other') ? markOf(s, view) : null));
	// one class on the plot: its color would tell nothing apart, so its curves take the measurements' own
	const classes = new Set(marks.filter((m) => m).map((m) => m!.class)).size;
	const several = classes === 1 && marks.filter((m) => m).length > 1;
	const crowded = (mark: SourceMark) => marks.filter((m) => m?.class === mark.class).length > LOOKS;
	const series = sided(view.series).map((s, i) => {
		if (s.follows !== undefined) {
			styles.push(undefined);
			return s;
		}
		const mark = marks[i];
		const patterns = mark ? [CLASS_PATTERNS[mark.class]] : patternsOf(s.role);
		// a limit is drawn heavier than the sources it is over, whose dash-dot is near its own pattern
		const heavy = s.role === 'limit' ? 1.5 : 1;
		const base = (ROLE_STYLES[s.role] ?? ROLE_STYLES.other).width * heavy;
		const crowd = mark && crowded(mark) ? markWords(mark) : undefined;
		const look: SeriesOverride = crowd ? { dash: patterns[0].dash, dashName: patterns[0].name, marker: null, width: base, crowd } : untaken(patterns, base, taken);
		styles.push({ ...look, ...(mark && (crowd || !several) ? { colorVar: CLASS_COLORS[mark.class], offRamp: true } : {}) });
		return mark ? { ...s, color: undefined, name: `${s.name}: ${markWords(mark)}` } : s;
	});
	return { view: { ...view, series }, styles };
}

function untaken(patterns: Pattern[], base: number, taken: Set<string>): SeriesOverride {
	for (const width of WIDTHS) {
		for (const pattern of patterns) {
			for (const marker of MARKERS) {
				const key = [pattern.name, marker, width.times].join();
				if (taken.has(key)) continue;
				taken.add(key);
				return { dash: pattern.dash, dashName: width.word + pattern.name, marker, width: base * width.times };
			}
		}
	}
	// past every look there is, the curve is told by its name under the cursor
	return { dash: patterns[0].dash, dashName: patterns[0].name, marker: null, width: base };
}
