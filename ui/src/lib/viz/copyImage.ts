import { download, fileName } from './saveFile';

/**
 * A drawing put on the clipboard as a PNG; saved as a PNG file instead where the clipboard refuses
 * an image.
 * The canvas is flattened onto `background` (a WebGL canvas is drawn with a clear background), so
 * the image reads as it does on screen. A WebGL canvas must be copied in the same task it was
 * rendered in, before the browser clears it: `render` draws it first. Says which happened.
 */
export async function copyCanvas(
	canvas: HTMLCanvasElement,
	background: string,
	render?: () => void,
	name = 'figure',
	over?: Over
): Promise<'copied' | 'saved' | null> {
	render?.();
	const flat = flatten(canvas, background, over);
	if (!flat) return null;
	const blob = await new Promise<Blob | null>((resolve) => flat.toBlob(resolve, 'image/png'));
	if (!blob) return null;
	try {
		await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
		return 'copied';
	} catch {
		// no image on this clipboard: the file, where it can be put in a slide just the same
		download(fileName(name, 'png', 'figure'), blob);
		return 'saved';
	}
}

/** Canvases one under another, as the page shows a map over its axis. */
export function stacked(parts: readonly HTMLCanvasElement[]): HTMLCanvasElement {
	const out = document.createElement('canvas');
	out.width = Math.max(...parts.map((c) => c.width));
	out.height = parts.reduce((h, c) => h + c.height, 0);
	const ctx = out.getContext('2d');
	let y = 0;
	for (const c of parts) {
		ctx?.drawImage(c, 0, y);
		y += c.height;
	}
	return out;
}

/** The properties a drawing's shapes and words are styled with, which its copy must carry itself. */
const SVG_STYLE = ['fill', 'fill-opacity', 'stroke', 'stroke-width', 'stroke-dasharray', 'opacity', 'font-family', 'font-size', 'font-style', 'font-weight', 'text-anchor'];

/** An SVG drawing copied as `copyCanvas` copies a canvas, drawn at twice its size. */
export async function copySvg(svg: SVGSVGElement, background: string, name: string): Promise<'copied' | 'saved' | null> {
	const copy = svg.cloneNode(true) as SVGSVGElement;
	const from = [svg, ...svg.querySelectorAll('*')];
	[copy, ...copy.querySelectorAll('*')].forEach((el, i) => {
		const style = getComputedStyle(from[i]);
		el.setAttribute('style', SVG_STYLE.map((p) => `${p}:${style.getPropertyValue(p)}`).join(';'));
	});
	copy.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
	const image = new Image();
	image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(copy))}`;
	await image.decode();
	const canvas = document.createElement('canvas');
	canvas.width = svg.clientWidth * 2;
	canvas.height = svg.clientHeight * 2;
	canvas.getContext('2d')?.drawImage(image, 0, 0, canvas.width, canvas.height);
	return copyCanvas(canvas, background, undefined, name);
}

/** The page's plot background, read from the theme. */
export function plotBackground(from: Element): string {
	return getComputedStyle(from).getPropertyValue('--bg-plot').trim() || getComputedStyle(from).backgroundColor || '#ffffff';
}

/**
 * What is drawn over a canvas as page elements rather than into it (a 3-D view's tick labels, axis
 * titles, node numbers and color legend), to be drawn into its copy: the elements under `roots`,
 * kept within `within` (the plot's pane), whose box the copy grows to hold.
 */
export interface Over {
	roots: (Element | null | undefined)[];
	within: Element;
}

/** A text, a filled box or a horizontal color bar seen over a canvas, in CSS pixels from the copy's top left. */
export type Mark =
	| { kind: 'text'; x: number; y: number; text: string; font: string; color: string; align: CanvasTextAlign }
	| { kind: 'box'; x: number; y: number; w: number; h: number; color: string; alpha: number }
	| { kind: 'bar'; x: number; y: number; w: number; h: number; colors: string[] };

export interface Box {
	left: number;
	top: number;
	right: number;
	bottom: number;
}

/** What a 3-D stage has over its canvas and a copy of it needs to be read: a shaded span with no words says nothing. */
export const OVER_STAGE = '.overlay, .note, .legend, .key, .marked';

/** Where a canvas is on the page; one drawn only to be copied is nowhere on it, and stands at its own size. */
export function shownBox(rect: Box & { width: number; height: number }, size: { width: number; height: number }): Box & { width: number; height: number } {
	if (rect.width > 0 && rect.height > 0) return rect;
	return { left: 0, top: 0, right: size.width, bottom: size.height, width: size.width, height: size.height };
}

/** The canvas flattened onto `background`, grown to hold what `over` names, with that drawn on it. */
function flatten(canvas: HTMLCanvasElement, background: string, over?: Over): HTMLCanvasElement | null {
	const shown = shownBox(canvas.getBoundingClientRect(), canvas);
	const scale = canvas.width / shown.width;
	const seen = over ? marksOver(over.roots) : [];
	const bounds = over ? copyBounds(shown, seen, over.within.getBoundingClientRect()) : shown;
	const flat = document.createElement('canvas');
	flat.width = Math.max(1, Math.round((bounds.right - bounds.left) * scale));
	flat.height = Math.max(1, Math.round((bounds.bottom - bounds.top) * scale));
	const ctx = flat.getContext('2d');
	if (!ctx) return null;
	ctx.fillStyle = background;
	ctx.fillRect(0, 0, flat.width, flat.height);
	ctx.drawImage(canvas, (shown.left - bounds.left) * scale, (shown.top - bounds.top) * scale, shown.width * scale, shown.height * scale);
	drawMarks(ctx, shifted(seen, bounds), scale);
	return flat;
}

/** The marks of the elements under `roots`, at their places on the page, in the order the page paints them. */
function marksOver(roots: (Element | null | undefined)[]): (Mark & { box: Box })[] {
	const marks: (Mark & { box: Box })[] = [];
	const visit = (el: Element) => {
		// the controls a view carries over its canvas (a mode's stepper) are not part of the figure
		if (el.matches('button, input, select')) return;
		const style = getComputedStyle(el);
		if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) return;
		const r = el.getBoundingClientRect();
		const box = { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
		if (r.width > 0 && r.height > 0) {
			const colors = style.backgroundImage.includes('linear-gradient') ? gradientColors(style.backgroundImage) : [];
			if (colors.length > 1) marks.push({ kind: 'bar', x: r.left, y: r.top, w: r.width, h: r.height, colors, box });
			else if (!transparent(style.backgroundColor)) marks.push({ kind: 'box', x: r.left, y: r.top, w: r.width, h: r.height, color: style.backgroundColor, alpha: Math.min(1, Number(style.opacity)), box });
			const text = ownText(el);
			if (text) {
				const color = el instanceof SVGElement ? style.fill : style.color;
				const anchor = el instanceof SVGElement ? 'left' : textStart(style.textAlign);
				const x = anchor === 'right' ? r.right : anchor === 'center' ? (r.left + r.right) / 2 : r.left + (parseFloat(style.paddingLeft) || 0);
				const font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
				if (!transparent(color)) marks.push({ kind: 'text', x, y: (r.top + r.bottom) / 2, text, font, color, align: anchor, box });
			}
		}
		for (const child of el.children) visit(child);
	};
	for (const root of roots) if (root) visit(root);
	return marks;
}

/** The text an element holds itself, not in its children: a tick label's, a title's. */
function ownText(el: Element): string {
	let text = '';
	for (const node of el.childNodes) if (node.nodeType === 3) text += node.textContent ?? '';
	return text.trim();
}

const textStart = (align: string): CanvasTextAlign => (align === 'right' || align === 'end' ? 'right' : align === 'center' ? 'center' : 'left');

/** Whether a computed color draws nothing. */
export function transparent(color: string): boolean {
	return !color || color === 'none' || color === 'transparent' || /rgba\([^)]*,\s*0\)$/.test(color) || /\/\s*0\)$/.test(color);
}

/** The colors of a computed linear gradient, in order: a color bar's, drawn back at even steps. */
export function gradientColors(css: string): string[] {
	return css.match(/rgba?\([^)]*\)|#[0-9a-f]{3,8}\b/gi) ?? [];
}

/**
 * The part of the page a copy takes: the canvas and every mark seen over it, cut to `within`, so a
 * legend beside the canvas comes along and a label projected far off does not stretch the image.
 */
export function copyBounds(canvas: Box, marks: readonly { box: Box }[], within: Box): Box {
	const out = { left: canvas.left, top: canvas.top, right: canvas.right, bottom: canvas.bottom };
	for (const { box } of marks) {
		if (box.right <= within.left || box.left >= within.right || box.bottom <= within.top || box.top >= within.bottom) continue;
		out.left = Math.min(out.left, box.left);
		out.top = Math.min(out.top, box.top);
		out.right = Math.max(out.right, box.right);
		out.bottom = Math.max(out.bottom, box.bottom);
	}
	return {
		left: Math.max(out.left, within.left),
		top: Math.max(out.top, within.top),
		right: Math.min(out.right, within.right),
		bottom: Math.min(out.bottom, within.bottom)
	};
}

/** Marks moved so the copy's top left is the origin. */
function shifted(marks: readonly Mark[], origin: Box): Mark[] {
	return marks.map((m) => ({ ...m, x: m.x - origin.left, y: m.y - origin.top }));
}

/** The drawing calls `drawMarks` makes: a 2-D canvas context's, as far as they go. */
export type MarkContext = Pick<CanvasRenderingContext2D, 'fillRect' | 'fillText' | 'createLinearGradient'> & {
	fillStyle: string | CanvasGradient | CanvasPattern;
	globalAlpha: number;
	font: string;
	textAlign: CanvasTextAlign;
	textBaseline: CanvasTextBaseline;
};

/** Draw `marks` (in CSS pixels) at `scale` device pixels each. */
export function drawMarks(ctx: MarkContext, marks: readonly Mark[], scale: number): void {
	for (const m of marks) {
		if (m.kind === 'box') {
			ctx.fillStyle = m.color;
			ctx.globalAlpha = m.alpha;
			ctx.fillRect(m.x * scale, m.y * scale, m.w * scale, m.h * scale);
			ctx.globalAlpha = 1;
		} else if (m.kind === 'bar') {
			const g = ctx.createLinearGradient(m.x * scale, 0, (m.x + m.w) * scale, 0);
			m.colors.forEach((c, i) => g.addColorStop(i / (m.colors.length - 1), c));
			ctx.fillStyle = g;
			ctx.fillRect(m.x * scale, m.y * scale, m.w * scale, m.h * scale);
		} else {
			ctx.font = m.font.replace(/(\d+(?:\.\d+)?)px/, (_all, px) => `${Number(px) * scale}px`);
			ctx.fillStyle = m.color;
			ctx.textAlign = m.align;
			ctx.textBaseline = 'middle';
			ctx.fillText(m.text, m.x * scale, m.y * scale);
		}
	}
}
