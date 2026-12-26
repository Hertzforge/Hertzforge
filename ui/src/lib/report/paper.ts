/**
 * The exported report laid out for paper before a browser prints it.
 *
 * A plot is a canvas as wide as the window it was drawn in, and a browser prints it at that size:
 * on paper, which is narrower, everything right of the paper's edge was cut off. A browser gives a
 * page `beforeprint` and then prints at once, with no frame between for a canvas to be drawn again
 * in. So the page's size observers and its waiting frames are kept here, and `drawNow` runs them on
 * the spot.
 */

/** The width a printed page has for a plot, in CSS pixels: A4, the narrower of A4 and Letter,
 * less the side margins the report's pages are printed with (`report.identity.MARGINS`). */
export const PAPER_PX = Math.floor((210 / 25.4 - 2 * 0.6) * 96);

type Host = Pick<typeof globalThis, 'ResizeObserver' | 'requestAnimationFrame' | 'cancelAnimationFrame'>;

/** Keep `host`'s size observers and frames, and give back what runs them now: `flush` settles
 * what a measurement changed (Svelte's `flushSync`). */
export function drawsOnCall(host: Host): (flush: () => void) => void {
	const observers = new Map<ResizeObserver, { told: ResizeObserverCallback; on: Set<Element> }>();
	const Native = host.ResizeObserver;
	host.ResizeObserver = class extends Native {
		constructor(told: ResizeObserverCallback) {
			super(told);
			observers.set(this, { told, on: new Set() });
		}
		observe(el: Element, options?: ResizeObserverOptions) {
			// one that was disconnected and is used again is kept again
			observers.get(this)?.on.add(el);
			super.observe(el, options);
		}
		unobserve(el: Element) {
			observers.get(this)?.on.delete(el);
			super.unobserve(el);
		}
		disconnect() {
			observers.get(this)?.on.clear();
			super.disconnect();
		}
	};

	const waiting = new Map<number, FrameRequestCallback>();
	const ask = host.requestAnimationFrame.bind(host);
	const cancel = host.cancelAnimationFrame.bind(host);
	host.requestAnimationFrame = (draw) => {
		const id = ask((at) => {
			waiting.delete(id);
			draw(at);
		});
		waiting.set(id, draw);
		return id;
	};
	host.cancelAnimationFrame = (id) => {
		waiting.delete(id);
		cancel(id);
	};

	/** The frames waiting now, and not those they ask for: a 3-D view asks for one after another. */
	const frames = () => {
		for (const [id, draw] of [...waiting]) {
			host.cancelAnimationFrame(id);
			draw(performance.now());
		}
	};

	return (flush) => {
		flush();
		for (const [observer, { told, on }] of [...observers]) {
			const entries = [...on].map((target) => ({ target, contentRect: target.getBoundingClientRect() }) as unknown as ResizeObserverEntry);
			if (entries.length) told(entries, observer);
		}
		flush();
		// one frame to place what was measured and one to draw what that changed
		for (let k = 0; k < 2; k += 1) {
			frames();
			flush();
		}
	};
}

/** A printed table's own measures, in CSS pixels: a character of its type (10.5 px), and a cell's padding and rule. */
const CHARACTER_PX = 6.2;
const CELL_PX = 10;
/** The characters a cell of words is given before it wraps. */
const LINE = 18;

/** The width a column asks for on paper: its longest word whole, and more of a cell of several words. */
function asks(heading: string, cells: string[]): number {
	const words = [heading, ...cells].flatMap((text) => text.split(/\s+/)).map((word) => word.length);
	const lines = cells.map((text) => Math.min(text.length, LINE));
	return Math.max(1, ...words, ...lines) * CHARACTER_PX + CELL_PX;
}

/**
 * A table's columns in as many parts as it takes for each to be whole across the paper, the first
 * column, which says what a row is, at the head of each. One part of all of them where they fit.
 */
export function columnParts(columns: string[], rows: string[][], room = PAPER_PX): number[][] {
	const widths = columns.map((heading, c) => asks(heading, rows.map((row) => row[c] ?? '')));
	const parts: number[][] = [];
	let left = 0;
	for (let c = 1; c < columns.length; c += 1) {
		if (!parts.length || widths[c] > left) {
			parts.push([0]);
			left = room - widths[0];
		}
		parts[parts.length - 1].push(c);
		left -= widths[c];
	}
	return parts.length ? parts : [columns.map((_, c) => c)];
}
