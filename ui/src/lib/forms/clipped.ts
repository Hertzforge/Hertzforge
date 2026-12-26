/** Whether words `text` px wide are cut off in a closed choice `box` px wide that keeps `edges` for its padding and its arrow. */
export function cutOff(text: number, box: number, edges: number): boolean {
	return box > 0 && text > box - edges + 1;
}

/**
 * Tells `on` whether the words a closed choice shows are cut off by its edge, now and when it is
 * resized or takes another choice. A browser cuts them with no mark, and says so nowhere.
 */
export function clipped(node: HTMLSelectElement, arg: { shown: string; on: (cut: boolean) => void }) {
	let { shown, on } = arg;
	const pen = document.createElement('canvas').getContext('2d');
	const look = () => {
		if (!pen) return;
		const style = getComputedStyle(node);
		pen.font = style.font;
		on(cutOff(pen.measureText(shown).width, node.clientWidth, (parseFloat(style.paddingLeft) || 0) + (parseFloat(style.paddingRight) || 0)));
	};
	const seen = new ResizeObserver(look);
	seen.observe(node);
	return {
		update(next: typeof arg) {
			({ shown, on } = next);
			look();
		},
		destroy: () => seen.disconnect()
	};
}
