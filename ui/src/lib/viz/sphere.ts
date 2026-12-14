/**
 * A point drawn as a ball: a sprite of a sphere lit from the upper left, white where it faces the
 * light and darker toward its rim, which a point's own color multiplies. It keeps a point's size on
 * screen however far the view is zoomed, as a square point does.
 */

/** Where the light comes from: up, left and toward the viewer, unit length. */
const LIGHT = (() => {
	const l = [-0.4, 0.5, 0.77];
	const n = Math.hypot(...l);
	return l.map((c) => c / n);
})();

/** The least brightness, on the side away from the light, so a dark color still reads as a ball. */
const AMBIENT = 0.35;

/**
 * The sprite's pixels, RGBA u8, `size` by `size`, row 0 at the bottom as a texture's rows run:
 * gray by how squarely the sphere's surface faces the light, opaque inside the disc, clear outside.
 */
export function sphereSprite(size = 64): Uint8Array {
	const pixels = new Uint8Array(size * size * 4);
	for (let row = 0; row < size; row++) {
		for (let col = 0; col < size; col++) {
			const x = ((col + 0.5) / size) * 2 - 1;
			const y = ((row + 0.5) / size) * 2 - 1;
			const r2 = x * x + y * y;
			const at = (row * size + col) * 4;
			if (r2 > 1) continue;
			const z = Math.sqrt(1 - r2);
			const lit = Math.max(0, x * LIGHT[0] + y * LIGHT[1] + z * LIGHT[2]);
			const gray = Math.round(255 * (AMBIENT + (1 - AMBIENT) * lit));
			pixels[at] = pixels[at + 1] = pixels[at + 2] = gray;
			pixels[at + 3] = 255;
		}
	}
	return pixels;
}
