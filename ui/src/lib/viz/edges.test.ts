import { describe, expect, it } from 'vitest';
import { looseRows, splitOnFaces } from './edges';

describe('the lines on the faces', () => {
	// a unit quad as two triangles (0 1 2, 0 2 3), its four sides, and a beam out to node 4
	const triangles = Uint32Array.from([0, 1, 2, 0, 2, 3]);

	it('an element edge is on a face, a beam is not, whichever way round it is written', () => {
		const lines = Uint32Array.from([0, 1, 2, 1, 2, 3, 3, 0, 3, 4]);
		const { onFaces, apart } = splitOnFaces(lines, triangles);
		expect(Array.from(onFaces)).toEqual([0, 1, 2, 1, 2, 3, 3, 0]);
		expect(Array.from(apart)).toEqual([3, 4]);
	});

	it('with no faces every line is apart', () => {
		const lines = Uint32Array.from([0, 1, 1, 2]);
		const { onFaces, apart } = splitOnFaces(lines);
		expect(onFaces.length).toBe(0);
		expect(apart).toBe(lines);
	});
});

describe('the nodes no element draws', () => {
	it('are the rows no triangle or line uses, in order', () => {
		const triangles = Uint32Array.from([0, 1, 2]);
		const lines = Uint32Array.from([2, 4]);
		expect(Array.from(looseRows(7, triangles, lines))).toEqual([3, 5, 6]);
	});

	it('are every row when nothing is drawn, and none when every node is used', () => {
		expect(Array.from(looseRows(3))).toEqual([0, 1, 2]);
		expect(looseRows(2, undefined, Uint32Array.from([0, 1])).length).toBe(0);
	});
});
