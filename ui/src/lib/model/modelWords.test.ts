import { describe, expect, it } from 'vitest';
import type { ArticleModelResonances } from '$lib/protocol/articleModel';
import { curveLook, DAMPING_AS_READ, fromZero, padded, testWords, timeWords, trackView } from './modelWords';

const point = (level: number, reached_db: number | null, f_hz: number, damping_ratio: number) => ({ level, reached_db, f_hz, damping_ratio, change: null });

describe('the curves of a model', () => {
	it('never share both a line style and a marker', () => {
		const keys = Array.from({ length: 30 }, (_, i) => `${curveLook(i).dashName}/${curveLook(i).marker ?? ''}`);
		expect(new Set(keys).size).toBe(30);
		expect(new Set(Array.from({ length: 6 }, (_, i) => curveLook(i).dash.join())).size).toBe(6);
	});

	it('draw a resonance from the quietest level it was found at, on the response reached', () => {
		const r: ArticleModelResonances = {
			made: true,
			levels: [],
			tracks: [
				{ mode: 1, points: [point(1, -12, 100, 0.01), point(0, -6, 98, 0.015), point(2, null, 97, 0.02)], missing: [], whole: null },
				{ mode: 2, points: [point(1, -12, 300, 0.01)], missing: [], whole: null }
			]
		};
		const f = trackView(r, 'frequency');
		expect(f?.series).toHaveLength(1);
		expect([...(f?.series[0].x ?? [])]).toEqual([-12, -6]);
		expect(f?.series[0].y[1]).toBeCloseTo(-2);
		// Damping is read no finer than the frequency, so each is drawn as read, from zero, and not as a change.
		const z = trackView(r, 'damping')!;
		expect([...z.series[0].y]).toEqual([1, 1.5]);
		expect(fromZero(z.series.map((s) => s.y))[0]).toBe(0);
		expect(trackView({ ...r, tracks: [r.tracks[1]] }, 'frequency')).toBeNull();
	});

	it('say how finely damping is told, by the figure beside it', () => {
		expect(DAMPING_AS_READ).toContain('fewer percentage points than the Smallest Change Told is not told at this frame');
	});

	it('have room for a marker at each end, even all at one value', () => {
		expect(padded([[-10, 0], [-5]])).toEqual([-10.6, 0.6]);
		expect(padded([[3]])).toEqual([2.5, 3.5]);
	});

	it('say times and tests in words', () => {
		expect([timeWords(4.125), timeWords(119.96, true), timeWords(179.7)]).toEqual(['4.1 s', 'at least 120 s', '3 min 0 s']);
		expect(['model_finder', 'mimo_random', 'mimo_twr', 'random'].map(testWords)).toEqual(['Model Finder', 'MIMO Random', 'MIMO TWR', 'Random']);
	});
});
