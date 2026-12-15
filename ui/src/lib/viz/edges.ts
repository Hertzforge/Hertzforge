/**
 * A shape view's lines, told apart by where they lie. A line along a side of a face is an
 * element's edge, drawn dark on the surface; any other line (a beam, a DOF arrow, a sensor
 * leg) keeps the line color, which reads against the background. The service sends them
 * together in `lines`; the triangles say which is which.
 */
export function splitOnFaces(lines: Uint32Array, triangles?: Uint32Array): { onFaces: Uint32Array; apart: Uint32Array } {
	if (!triangles || !triangles.length) return { onFaces: new Uint32Array(0), apart: lines };
	const sides = new Set<number>();
	// a side as one number, the smaller node first: exact while a model has under 2^26 nodes
	const key = (a: number, b: number) => (a < b ? a * 67108864 + b : b * 67108864 + a);
	for (let t = 0; t + 2 < triangles.length; t += 3) {
		const [a, b, c] = [triangles[t], triangles[t + 1], triangles[t + 2]];
		sides.add(key(a, b));
		sides.add(key(b, c));
		sides.add(key(c, a));
	}
	const on: number[] = [];
	const off: number[] = [];
	for (let l = 0; l + 1 < lines.length; l += 2) {
		(sides.has(key(lines[l], lines[l + 1])) ? on : off).push(lines[l], lines[l + 1]);
	}
	return { onFaces: Uint32Array.from(on), apart: Uint32Array.from(off) };
}

/**
 * The rows from `from` up to `count` of the nodes no triangle or line uses, in order: a measured
 * point beside a few elements, which a view that moves draws as a dot so its motion shows. A
 * scene of two geometries asks for each one's rows apart, since each moves by its own shapes.
 */
export function looseRows(count: number, triangles?: Uint32Array, lines?: Uint32Array, from = 0): Uint32Array {
	const used = new Uint8Array(count);
	for (const index of [triangles, lines]) if (index) for (const n of index) if (n < count) used[n] = 1;
	const loose: number[] = [];
	for (let n = from; n < count; n++) if (!used[n]) loose.push(n);
	return Uint32Array.from(loose);
}

/**
 * The nodes a shape view draws as dots, by what moves them: `mode`, the first geometry's nodes no
 * face or line uses, moved by the mode shown; `overlay`, a second geometry's (from `overlay_from`)
 * that no overlay face or line uses, moved by the overlay shown. A test geometry of bare points laid
 * over a model is all `overlay` dots, so its shapes move it; were its nodes `mode` dots they would
 * stand still, since a model's mode moves no node of the test geometry. None for a view that moves
 * nothing.
 */
export function shapeDots(view: {
	nodes: ArrayLike<number>;
	triangles?: Uint32Array;
	lines?: Uint32Array;
	modes: unknown[];
	motion?: unknown;
	overlays?: unknown[];
	overlay_triangles?: Uint32Array;
	overlay_lines?: Uint32Array;
	overlay_from?: number;
}): { mode: Uint32Array | null; overlay: Uint32Array | null } {
	const count = view.nodes.length / 3;
	const moves = view.modes.length > 0 || !!view.motion;
	const apart = view.overlay_from !== undefined && !!view.overlays?.length;
	return {
		mode: moves ? looseRows(apart ? view.overlay_from! : count, view.triangles, view.lines) : null,
		overlay: apart ? looseRows(count, view.overlay_triangles, view.overlay_lines, view.overlay_from) : null
	};
}
