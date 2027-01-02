import { describe, expect, it } from 'vitest';
import { defaultDisplay } from './types';
import type { PlotType } from './types';
import { HISTORY_POINTS, historyWindow, secondsWords, SPECTROGRAM_WINDOW, timeAsked, windowProblem } from './window';

const type = (over: Partial<PlotType>): PlotType => ({ id: 'q', words: 'Q', help: '', group: 'time', channels: true, time: true, ...over });
const plot = (window_s: number | null) => ({ points: 1024, display: { ...defaultDisplay(), window_s } });

describe('the time a plot shows', () => {
	it('is asked of the service in seconds', () => {
		expect(timeAsked(type({ window: historyWindow() }), plot(null))).toEqual({ points: HISTORY_POINTS, window_s: 1 });
		expect(timeAsked(type({ window: historyWindow() }), plot(0.02))).toEqual({ points: HISTORY_POINTS, window_s: 0.02 });
		expect(timeAsked(type({ window: historyWindow('Last Loop') }), plot(null))).toEqual({ points: HISTORY_POINTS });
		expect(timeAsked(type({ time: false, spectrogram: true, window: SPECTROGRAM_WINDOW }), plot(null))).toEqual({ window_s: 30 });
	});

	it('never goes out past what the service takes, which would refuse every plot on the page', () => {
		expect(timeAsked(type({ window: historyWindow() }), plot(300)).window_s).toBe(60);
		expect(timeAsked(type({ time: false, window: SPECTROGRAM_WINDOW }), plot(0.5)).window_s).toBe(5);
	});

	it('leaves a plot without a choice of seconds its points', () => {
		expect(timeAsked(type({}), plot(5))).toEqual({ points: 1024 });
		expect(timeAsked(type({ time: false }), plot(null))).toEqual({});
	});

	it('is said in words, and a typed one checked', () => {
		expect([0.01, 0.5, 5, 90, 120].map(secondsWords)).toEqual(['10 ms', '0.5 s', '5 s', '90 s', '2 min']);
		expect(windowProblem(SPECTROGRAM_WINDOW, '45')).toBeNull();
		expect(windowProblem(SPECTROGRAM_WINDOW, '1')).toBe('From 5 s to 10 min.');
		expect(windowProblem(SPECTROGRAM_WINDOW, 'abc')).toBe('Enter a number of seconds.');
	});
});
