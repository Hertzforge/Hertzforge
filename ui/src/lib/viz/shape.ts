/**
 * How far each node of a mode shape travels over a cycle.
 *
 * A node's offset at phase t is re cos(t) - im sin(t). Its squared distance is
 * (A+B)/2 + (A-B)/2 cos(2t) - (re.im) sin(2t), with A = re.re and B = im.im, so its largest
 * value is (A+B)/2 + hypot((A-B)/2, re.im): no phase sweep is needed. For a real shape this is
 * the length of each node's vector. The same closed form as the core's `ShapeDeflection`.
 */
export function nodeTravel(re: Float32Array, im: Float32Array | undefined, out: Float32Array): number {
	let largest = 0;
	for (let n = 0, i = 0; i < re.length; n++, i += 3) {
		const a = re[i] * re[i] + re[i + 1] * re[i + 1] + re[i + 2] * re[i + 2];
		let travel2 = a;
		if (im) {
			const b = im[i] * im[i] + im[i + 1] * im[i + 1] + im[i + 2] * im[i + 2];
			const cross = re[i] * im[i] + re[i + 1] * im[i + 1] + re[i + 2] * im[i + 2];
			travel2 = (a + b) / 2 + Math.hypot((a - b) / 2, cross);
		}
		const travel = Math.sqrt(travel2);
		out[n] = travel;
		if (travel > largest) largest = travel;
	}
	return largest;
}

/**
 * A shape rotated by `phi` and scaled so the furthest any node travels is `peak`, written into
 * `re` and `im`: an overlay aligned with the mode it is drawn over, at the mode's amplitude.
 */
export function alignedShape(
	shape: Float32Array,
	shapeImag: Float32Array | undefined,
	phi: number,
	peak: number,
	re: Float32Array,
	im: Float32Array
): void {
	const c = Math.cos(phi);
	const s = Math.sin(phi);
	for (let i = 0; i < re.length; i++) {
		const a = shape[i];
		const b = shapeImag ? shapeImag[i] : 0;
		re[i] = a * c - b * s;
		im[i] = a * s + b * c;
	}
	const largest = nodeTravel(re, im, new Float32Array(re.length / 3)) || 1;
	const k = peak / largest;
	for (let i = 0; i < re.length; i++) {
		re[i] *= k;
		im[i] *= k;
	}
}

/** `follow` for a point that takes no node's motion. */
export const STILL = 0xffffffff;

/**
 * Each point's offset as its node's: `out[3i..3i+3]` is `source` at row `follow[i]`, or zero for
 * a point that stays put, so a body moves with the node it sits on.
 */
export function followed(source: Float32Array, follow: Uint32Array, out: Float32Array): void {
	for (let i = 0; i < follow.length; i++) {
		const r = follow[i];
		if (r === STILL || 3 * r + 2 >= source.length) {
			out[3 * i] = out[3 * i + 1] = out[3 * i + 2] = 0;
		} else {
			out[3 * i] = source[3 * r];
			out[3 * i + 1] = source[3 * r + 1];
			out[3 * i + 2] = source[3 * r + 2];
		}
	}
}

/**
 * The phase, in cycles, a swept shape is paused at: where `sweep` draws the shape's real part whole,
 * its fullest deflection once the service has turned it real (an ODS), and a real mode at full
 * swing. A paused shape is read for its size, so it stops there and not wherever it was.
 */
export const PEAK_PHASE = 0.25;

/**
 * What the shape's real and imaginary parts are multiplied by at `phase` (cycles) as it is swept,
 * Re(shape exp(i (θ − π/2))): a real shape starts at rest and swings as sin θ.
 */
export function sweep(phase: number): [number, number] {
	const theta = 2 * Math.PI * phase;
	return [Math.sin(theta), Math.cos(theta)];
}

/** The node that travels furthest (`nodeTravel`), or -1 when none moves. */
export function furthest(travel: Float32Array): number {
	let at = -1;
	let largest = 0;
	for (let n = 0; n < travel.length; n++) {
		if (travel[n] > largest) {
			largest = travel[n];
			at = n;
		}
	}
	return at;
}

/**
 * A drawing of a shape at its true values, which are lengths: the magnification `drawn` (the
 * farthest the drawing moves a node, in the view's length) gives a node whose true travel is `peak`.
 * At 1 the drawing moves each node as far as it truly goes.
 */
export function magnification(drawn: number, peak: number): number {
	return drawn / peak;
}
