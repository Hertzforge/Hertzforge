import { describe, expect, it } from 'vitest';
import { drawnOn, legendBox } from './legendStrip';

describe('the legend box', () => {
	it('is as wide as its longest line or its bar, and taller with each line', () => {
		expect(legendBox(10, 1, 50).width).toBe(205);
		expect(legendBox(10, 1, 300).width).toBe(325);
		expect(legendBox(10, 3, 50).height - legendBox(10, 1, 50).height).toBe(28);
	});
});

describe('whether a model is drawn there', () => {
	const white = [255, 255, 255, 255];
	it('is so for one pixel of it, in any channel, and not for rounding', () => {
		expect(drawnOn([...white, ...white], white)).toBe(false);
		expect(drawnOn([...white, 252, 253, 254, 255], white)).toBe(false);
		expect(drawnOn([...white, 255, 255, 200, 255], white)).toBe(true);
		expect(drawnOn([200, 255, 255, 255, ...white], white)).toBe(true);
	});
});
