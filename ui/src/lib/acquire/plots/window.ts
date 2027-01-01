/**
 * How much time a plot shows, chosen in seconds: a time history's newest seconds, and a
 * spectrogram's. The service sends the time chosen, so the choice goes out with the plot.
 */

import type { PlotDisplay, PlotType } from './types';

/** The times a plot type offers, and the ones its service takes. */
export interface TimeWindow {
	/** Seconds. */
	choices: number[];
	least: number;
	most: number;
	/** What it shows until one is chosen: seconds, or in words what the service sends unasked. */
	unasked: number | string;
}

const HISTORY = { choices: [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 30, 60], least: 0.001, most: 60 };

/** A time history's window; `unasked` as in `TimeWindow`. */
export const historyWindow = (unasked: number | string = 1): TimeWindow => ({ ...HISTORY, unasked });

export const SPECTROGRAM_WINDOW: TimeWindow = { choices: [10, 20, 30, 60, 120, 300, 600], least: 5, most: 600, unasked: 30 };

/** Points a time history is sent with where its length is chosen: a few to each pixel across. */
export const HISTORY_POINTS = 4096;

/** The seconds a plot asks the service for; undefined for what the service sends unasked. */
export function windowAsked(type: PlotType | null | undefined, display: PlotDisplay): number | undefined {
	const w = type?.window;
	if (!w) return undefined;
	const s = display.window_s ?? w.unasked;
	return typeof s === 'number' ? Math.min(w.most, Math.max(w.least, s)) : undefined;
}

/** What a plot's subscription carries for its time: `window_s`, and `points` for a time history. */
export function timeAsked(type: PlotType | null | undefined, plot: { points: number; display: PlotDisplay }): { points?: number; window_s?: number } {
	const window_s = windowAsked(type, plot.display);
	return {
		...(type?.time ? { points: type.window ? HISTORY_POINTS : plot.points } : {}),
		...(window_s === undefined ? {} : { window_s })
	};
}

/** A time in words: "20 ms", "5 s", "2 min". */
export function secondsWords(s: number): string {
	if (s < 0.1) return `${Number((s * 1000).toPrecision(4))} ms`;
	return s >= 120 && s % 60 === 0 ? `${s / 60} min` : `${Number(s.toPrecision(4))} s`;
}

/** Why `text` is not a time the plot takes, or null. */
export function windowProblem(w: TimeWindow, text: string): string | null {
	const s = Number(text);
	if (text.trim() === '' || !Number.isFinite(s)) return 'Enter a number of seconds.';
	return s < w.least || s > w.most ? `From ${secondsWords(w.least)} to ${secondsWords(w.most)}.` : null;
}
