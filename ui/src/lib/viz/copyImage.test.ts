import { describe, expect, it } from 'vitest';
import { copyBounds, shownBox, drawMarks, gradientColors, transparent, type Mark, type MarkContext } from './copyImage';

/** A 2-D context that writes down what is drawn on it. */
function recorder() {
	const calls: string[] = [];
	const stops: [number, string][] = [];
	const ctx = {
		fillStyle: '' as MarkContext['fillStyle'],
		globalAlpha: 1,
		font: '',
		textAlign: 'left' as CanvasTextAlign,
		textBaseline: 'alphabetic' as CanvasTextBaseline,
		fillRect(x: number, y: number, w: number, h: number) {
			calls.push(`rect ${x} ${y} ${w} ${h} ${typeof ctx.fillStyle === 'string' ? ctx.fillStyle : 'gradient'} ${ctx.globalAlpha}`);
		},
		fillText(text: string, x: number, y: number) {
			calls.push(`text ${text} ${x} ${y} ${ctx.font} ${ctx.textAlign} ${ctx.textBaseline} ${ctx.fillStyle}`);
		},
		createLinearGradient(x0: number, _y0: number, x1: number) {
			calls.push(`gradient ${x0} ${x1}`);
			return { addColorStop: (at: number, c: string) => stops.push([at, c]) } as unknown as CanvasGradient;
		}
	};
	return { ctx: ctx as unknown as MarkContext, calls, stops };
}

describe('what is drawn over a 3-D view, drawn into its copy', () => {
	it('a tick label is written where it shows, its font scaled to the device pixels', () => {
		const { ctx, calls } = recorder();
		const marks: Mark[] = [{ kind: 'text', x: 10, y: 20, text: '100', font: 'normal 400 11px Inter', color: 'rgb(200, 200, 200)', align: 'left' }];
		drawMarks(ctx, marks, 2);
		expect(calls).toEqual(['text 100 20 40 normal 400 22px Inter left middle rgb(200, 200, 200)']);
	});

	it("the color bar is drawn with the legend's colors across its width", () => {
		const { ctx, calls, stops } = recorder();
		drawMarks(ctx, [{ kind: 'bar', x: 5, y: 50, w: 100, h: 9, colors: ['rgb(68, 1, 84)', 'rgb(33, 145, 140)', 'rgb(253, 231, 37)'] }], 2);
		expect(calls).toEqual(['gradient 10 210', 'rect 10 100 200 18 gradient 1']);
		expect(stops).toEqual([[0, 'rgb(68, 1, 84)'], [0.5, 'rgb(33, 145, 140)'], [1, 'rgb(253, 231, 37)']]);
	});

	it("a key's swatch is filled at its own opacity, and what follows at full", () => {
		const { ctx, calls } = recorder();
		drawMarks(ctx, [{ kind: 'box', x: 1, y: 2, w: 3, h: 4, color: 'red', alpha: 0.5 }, { kind: 'box', x: 0, y: 0, w: 1, h: 1, color: 'blue', alpha: 1 }], 1);
		expect(calls).toEqual(['rect 1 2 3 4 red 0.5', 'rect 0 0 1 1 blue 1']);
	});

	it('reads the colors of a computed gradient in order', () => {
		expect(gradientColors('linear-gradient(to right, rgb(68, 1, 84) 0%, rgb(253, 231, 37) 100%)')).toEqual(['rgb(68, 1, 84)', 'rgb(253, 231, 37)']);
		expect(gradientColors('none')).toEqual([]);
	});

	it('a color that draws nothing is told apart', () => {
		expect(transparent('rgba(0, 0, 0, 0)')).toBe(true);
		expect(transparent('transparent')).toBe(true);
		expect(transparent('rgb(0 0 0 / 0)')).toBe(true);
		expect(transparent('rgb(10, 20, 30)')).toBe(false);
	});

	it('the copy grows to hold a legend under the canvas, but not past the pane', () => {
		const canvas = { left: 0, top: 0, right: 400, bottom: 300 };
		const pane = { left: 0, top: 0, right: 400, bottom: 360 };
		const legend = { box: { left: 10, top: 310, right: 210, bottom: 350 } };
		const farOff = { box: { left: 900, top: 900, right: 950, bottom: 910 } };
		const edge = { box: { left: -20, top: 100, right: 20, bottom: 110 } };
		expect(copyBounds(canvas, [legend, farOff, edge], pane)).toEqual({ left: 0, top: 0, right: 400, bottom: 350 });
	});
});

describe('a canvas drawn only to be copied', () => {
	it('is copied at its own size, since it has none on the page', () => {
		const off = { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
		expect(shownBox(off, { width: 620, height: 300 })).toEqual({ left: 0, top: 0, right: 620, bottom: 300, width: 620, height: 300 });
	});
	it('leaves a canvas on the page where it is', () => {
		const on = { left: 5, top: 6, right: 105, bottom: 56, width: 100, height: 50 };
		expect(shownBox(on, { width: 200, height: 100 })).toBe(on);
	});
});
