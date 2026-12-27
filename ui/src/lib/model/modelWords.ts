/**
 * What an article model's page draws and says of the service's answers: each level's line style,
 * the resonance tracks as a plot, and numbers in words. Presentation only.
 */

import type { ArticleModelChange, ArticleModelResonances } from '$lib/protocol/articleModel';
import type { Series, SpectrumView } from '$lib/protocol/types';
import type { SeriesOverride } from '$lib/viz/paneOptions';
import { MARKER_ORDER } from '$lib/viz/roles';

/** Line styles in the order they are handed out. The style and, past the sixth, a marker tell the curves apart; color only follows. */
const DASHES: { dash: number[]; name: string }[] = [
	{ dash: [], name: 'solid' },
	{ dash: [8, 4], name: 'dashed' },
	{ dash: [2, 3], name: 'dotted' },
	{ dash: [9, 3, 2, 3], name: 'dash-dot' },
	{ dash: [16, 5], name: 'long dash' },
	{ dash: [10, 3, 2, 3, 2, 3], name: 'dash-dot-dot' }
];
/** Hues that part under each kind of color vision and hold on both themes' backgrounds. */
const COLORS = ['#3d8fd1', '#d98a00', '#0f9b78', '#d0602a', '#bf6a9c', '#8290a0', '#7c6fd0'];

/** The look of the `i`th curve: no two of the first thirty share both a line style and a marker. */
export function curveLook(i: number): SeriesOverride & { dash: number[]; dashName: string; color: string } {
	const { dash, name } = DASHES[i % DASHES.length];
	const round = Math.floor(i / DASHES.length) % (MARKER_ORDER.length + 1);
	return { width: 1.8, dash, dashName: name, color: COLORS[i % COLORS.length], ...(round ? { marker: MARKER_ORDER[round - 1] } : {}) };
}

export const signed = (v: number, digits: number): string => `${v < 0 ? '-' : '+'}${Math.abs(v).toFixed(digits)}`;

export const dbWords = (db: number | null | undefined): string => (typeof db === 'number' ? `${signed(db, 1)} dB` : 'Not stated');

/** A time driven, in words: seconds under two minutes, then minutes and seconds. */
export function timeWords(s: number | null, lowerBound = false): string {
	if (s === null) return 'an unknown time';
	const words = s < 120 ? `${Number(s.toFixed(1))} s` : `${Math.floor(Math.round(s) / 60)} min ${Math.round(s) % 60} s`;
	return lowerBound ? `at least ${words}` : words;
}

export const KIND_WORDS: Record<string, string> = {
	random_survey: 'Random, Survey',
	random_shaped: 'Random, Shaped',
	sine_detail: 'Sine Detail',
	pulse: 'Pulse'
};
export const levelKind = (kind: string): string => KIND_WORDS[kind] ?? kind.replaceAll('_', ' ');

/** Each test's name; one this shell does not know reads as itself. */
export const testWords = (test: string): string =>
	test === 'model_finder' ? 'Model Finder' : test.replace(/^mimo_/, 'MIMO ').replaceAll('_', ' ').replace(/\b[a-z]/g, (c) => c.toUpperCase()).replace(/\b(Twr|Srs)\b/g, (w) => w.toUpperCase());

export const changeWords = (c: ArticleModelChange | null): { f: string; least: string } =>
	c
		? {
				f: c.changed === false ? 'None told' : `${signed(c.f_hz, 2)} Hz (${signed(c.f_percent, 2)}%)`,
				least: c.told_percent === null ? 'Not stated' : `${Number(c.told_percent.toPrecision(2))}%`
			}
		: { f: 'First', least: '' };

/** How far each resonance changed from the first level it was found at to the last. A change no larger than the readings can tell is named as none. */
export function wholeWords(tracks: ArticleModelResonances['tracks']): string {
	const said = tracks.flatMap(({ mode, whole: c }) => (c ? [`resonance ${mode} ${c.changed === false ? `no change told, from ${Number((c.told_percent ?? 0).toPrecision(2))}%` : `${signed(c.f_percent, 2)}%`}`] : []));
	return said.length ? `From the first level to the last: ${said.join(', ')}.` : '';
}

/** What it can mean that a level did not show a resonance, for the end of a sentence. The run's end and the model's page both say it. */
export const notFoundWhy = (one: boolean): string => `${one ? 'it' : 'they'} moved too far to follow, flattened out or left the band`;

/** The resonances some level did not show, and what that can mean; null when every level searched shows them all. */
export function notFoundWords(tracks: Pick<ArticleModelResonances['tracks'][number], 'mode' | 'missing'>[]): string | null {
	const lost = tracks.filter((t) => t.missing.length);
	if (!lost.length) return null;
	const at = (levels: number[]) => `${levels.length === 1 ? 'level' : 'levels'} ${[...levels].sort((a, b) => a - b).join(', ')}`;
	return `Not found: ${lost.map((t) => `resonance ${t.mode} at ${at(t.missing)}`).join('; ')}. There ${notFoundWhy(lost.length === 1)}. A movement read from the response around a resonance is still given with the jump it made, under How the Climb Went.`;
}

/** What a level of the climb was asked for, against both of the levels it can be said from: the run counts from its ceiling, the model from the highest test. */
export const askedWords = (b: { asked_db: number; from_ceiling_db?: number }): string =>
	b.from_ceiling_db === undefined ? `asked ${dbWords(b.asked_db)}` : `asked ${b.from_ceiling_db === 0 ? '0 dB' : dbWords(b.from_ceiling_db)} from the run's ceiling (${dbWords(b.asked_db)} from the highest test)`;

export type TrackOf = 'frequency' | 'damping';

/**
 * Said where damping is listed level by level. One pole gives a resonance's frequency and its damping ratio, so the error of the
 * ratio is the error of the frequency as a share of it: the smallest change told, in percent, holds for both.
 */
export const DAMPING_AS_READ = 'Damping is as read at each level, and is read no finer than the frequency. A difference of fewer percentage points than the Smallest Change Told is not told at this frame, and a resonance only a few lines wide reads more damped than it is.';

/**
 * Each resonance against the response reached, a series a resonance: how far its frequency has moved
 * from the quietest level it was found at, or its damping as read. Null when no resonance was found
 * at two levels, so there is nothing to draw. A level with no overall response (sine, pulse) has no place on the axis.
 */
export function trackView(r: ArticleModelResonances, of: TrackOf): SpectrumView | null {
	const series: Series[] = [];
	for (const track of r.tracks) {
		const points = track.points.filter((p) => p.reached_db !== null);
		if (points.length < 2) continue;
		const first = points[0];
		series.push({
			name: `Resonance ${track.mode}, ${Number(first.f_hz.toPrecision(5))} Hz`,
			role: 'measured',
			x: Float64Array.from(points, (p) => p.reached_db as number),
			y: Float64Array.from(points, (p) => (of === 'frequency' ? 100 * (p.f_hz / first.f_hz - 1) : 100 * p.damping_ratio))
		});
	}
	if (!series.length) return null;
	return {
		view: 'spectrum',
		title: of === 'frequency' ? 'Frequency Against Level' : 'Damping Against Level',
		x: { label: 'Response Reached', unit: 'dB', scale: 'linear' },
		y: of === 'frequency' ? { label: 'Frequency Change', unit: '%', scale: 'linear' } : { label: 'Damping Ratio', unit: '% of critical', scale: 'linear' },
		series
	};
}

/** The range of some points with a little room past the outermost, so a marker there is drawn whole. */
export function padded(values: ArrayLike<number>[]): [number, number] {
	const all = values.flatMap((v) => Array.from(v));
	const low = Math.min(...all);
	const high = Math.max(...all);
	const room = 0.06 * (high - low) || 0.5;
	return [low - room, high + room];
}

/** The range of damping values, from zero: drawn on its own spread, the scatter of a reading looks like a movement. */
export const fromZero = (values: ArrayLike<number>[]): [number, number] => [0, padded([[0], ...values])[1]];

/** The look of the `i`th resonance: its points are always marked, since between them nothing was measured. */
export const trackLook = (i: number): SeriesOverride => ({ ...curveLook(i), marker: MARKER_ORDER[i % MARKER_ORDER.length], markEvery: true });
