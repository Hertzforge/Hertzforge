/**
 * Room for the color legend written into the bottom left of a picture: how much of the picture it
 * takes, and whether the model drawn there runs under it. Where it does, the model is drawn above a
 * strip as tall as the legend, since scores written over a mesh cannot be read.
 */

/** The legend's box from the picture's bottom left corner, pixels: `size` its text's, `lines` of it above the bar, the longest `widest` across. */
export function legendBox(size: number, lines: number, widest: number): { width: number; height: number } {
	return {
		// the margin at its left, the bar or the longest line, and as much clear at its right
		width: Math.ceil(1.5 * size + Math.max(18 * size, widest) + size),
		// the margin under it, the numbers, the bar, its lines of text and a line's height clear above
		height: Math.ceil(1.5 * size + size + 0.9 * size + 0.4 * size + 1.4 * size * lines + 0.6 * size)
	};
}

/** Whether any of these RGBA pixels is not the background's color: `near` is how far a channel may be from it by rounding alone. */
export function drawnOn(pixels: ArrayLike<number>, background: ArrayLike<number>, near = 3): boolean {
	for (let i = 0; i < pixels.length; i += 4) {
		for (let c = 0; c < 3; c++) if (Math.abs(pixels[i + c] - background[c]) > near) return true;
	}
	return false;
}
