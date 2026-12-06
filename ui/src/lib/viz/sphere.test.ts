import { describe, expect, it } from 'vitest';
import { sphereSprite } from './sphere';

const SIZE = 64;
const at = (pixels: Uint8Array, col: number, row: number) => pixels.slice((row * SIZE + col) * 4, (row * SIZE + col) * 4 + 4);

describe('a point drawn as a ball', () => {
	const pixels = sphereSprite(SIZE);

	it('is a disc: opaque inside, clear at the corners', () => {
		expect(at(pixels, SIZE / 2, SIZE / 2)[3]).toBe(255);
		expect(at(pixels, 0, 0)[3]).toBe(0);
		expect(at(pixels, SIZE - 1, SIZE - 1)[3]).toBe(0);
	});

	it('is lit from the upper left: brighter there than at the lower right', () => {
		// row 0 is the bottom, as a texture's rows run
		const upperLeft = at(pixels, SIZE / 4, (3 * SIZE) / 4)[0];
		const lowerRight = at(pixels, (3 * SIZE) / 4, SIZE / 4)[0];
		expect(upperLeft).toBeGreaterThan(lowerRight + 80);
	});

	it('keeps its dark side from going black, so a dark color still reads', () => {
		const shades = [...Array(SIZE * SIZE).keys()].filter((k) => pixels[k * 4 + 3]).map((k) => pixels[k * 4]);
		expect(Math.min(...shades)).toBeGreaterThanOrEqual(Math.round(255 * 0.35));
		expect(Math.max(...shades)).toBeGreaterThan(245);
	});
});
