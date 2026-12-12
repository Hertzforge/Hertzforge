import { describe, expect, it } from 'vitest';
import { looseRows, shapeDots, splitOnFaces } from './edges';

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

	it('of a scene of two geometries are each geometry\'s own, so each moves by its own shapes', () => {
		// a model of nodes 0-3 (one triangle and a loose node 3) and a test geometry of bare
		// points 4-6 after it: the mode moves 3 and the overlay moves 4, 5 and 6
		const triangles = Uint32Array.from([0, 1, 2]);
		expect(Array.from(looseRows(4, triangles))).toEqual([3]);
		expect(Array.from(looseRows(7, new Uint32Array(0), new Uint32Array(0), 4))).toEqual([4, 5, 6]);
		// a traceline through two of the test points leaves the third alone a dot
		expect(Array.from(looseRows(7, undefined, Uint32Array.from([4, 5]), 4))).toEqual([6]);
	});
});

describe('the dots of a model with a test geometry of bare points laid over it', () => {
	// a model of nodes 0-3, one triangle and a measured point 3, then a test geometry of three
	// bare points 4-6: the overlays are its shapes, and nothing of it is a face or a line
	const view = {
		nodes: new Float32Array(7 * 3),
		triangles: Uint32Array.from([0, 1, 2]),
		modes: [{}],
		overlays: [{}],
		overlay_triangles: new Uint32Array(0),
		overlay_lines: new Uint32Array(0),
		overlay_from: 4
	};

	it('are the test points moved by the overlay, not by the model\'s mode', () => {
		const { mode, overlay } = shapeDots(view);
		expect(Array.from(overlay!)).toEqual([4, 5, 6]);
		// the model's mode moves its own loose node, and none of the test points
		expect(Array.from(mode!)).toEqual([3]);
	});

	it('are the mode\'s alone on one geometry, the overlay moving the same nodes by its faces', () => {
		const { mode, overlay } = shapeDots({ ...view, overlay_triangles: undefined, overlay_lines: undefined, overlay_from: undefined });
		expect(Array.from(mode!)).toEqual([3, 4, 5, 6]);
		expect(overlay).toBeNull();
	});
});
