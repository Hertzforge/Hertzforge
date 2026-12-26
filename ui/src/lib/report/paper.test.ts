import { describe, expect, it, vi } from 'vitest';
import { columnParts, drawsOnCall, PAPER_PX } from './paper';

function host() {
	const asked = new Map<number, FrameRequestCallback>();
	let next = 0;
	return {
		asked,
		ResizeObserver: class {
			observe() {}
			unobserve() {}
			disconnect() {}
		} as unknown as typeof ResizeObserver,
		requestAnimationFrame(draw: FrameRequestCallback) {
			asked.set((next += 1), draw);
			return next;
		},
		cancelAnimationFrame(id: number) {
			asked.delete(id);
		}
	};
}

const box = (width: number) => ({ getBoundingClientRect: () => ({ width, height: 10 }) }) as unknown as Element;

describe('a report drawn at once for paper', () => {
	it('is laid out no wider than A4 or Letter has between the margins', () => {
		expect(PAPER_PX).toBe(678);
		expect(PAPER_PX).toBeLessThan((8.5 - 1.2) * 96);
	});

	it('tells every size observer the size its element has now', () => {
		const win = host();
		const drawNow = drawsOnCall(win);
		const widths: number[] = [];
		const seen = new win.ResizeObserver((entries) => widths.push(...entries.map((e) => e.contentRect.width)));
		seen.observe(box(678));
		drawNow(() => {});
		expect(widths).toEqual([678]);
		seen.disconnect();
		drawNow(() => {});
		expect(widths).toEqual([678]);
	});

	it('runs the frames that wait, and ends though a view asks for one after another', () => {
		const win = host();
		const drawNow = drawsOnCall(win);
		let drawn = 0;
		const loop = () => {
			drawn += 1;
			win.requestAnimationFrame(loop);
		};
		win.requestAnimationFrame(loop);
		drawNow(() => {});
		expect(drawn).toBe(2);
		expect(win.asked.size).toBe(1);
	});

	it('leaves out a frame that was called off', () => {
		const win = host();
		const drawNow = drawsOnCall(win);
		const draw = vi.fn();
		win.cancelAnimationFrame(win.requestAnimationFrame(draw));
		drawNow(() => {});
		expect(draw).not.toHaveBeenCalled();
	});
});

describe('a table wider than the paper', () => {
	it('is in parts, the first column at the head of each and every column in one of them', () => {
		const columns = ['Channel', ...Array.from({ length: 17 }, (_, k) => `Displacement ${k}`)];
		const parts = columnParts(columns, [columns.map(() => '0.9')]);
		expect(parts.length).toBeGreaterThan(1);
		expect(parts.every((part) => part[0] === 0 && part.length > 1)).toBe(true);
		expect(parts.flatMap((part) => part.slice(1))).toEqual(columns.slice(1).map((_, k) => k + 1));
	});

	it('is left whole where it fits, a long comment wrapping', () => {
		expect(columnParts(['Pair', 'Coherence', 'Phase'], [['1/2', 'out: 50 % of 2 lines past its tolerance; '.repeat(4), 'in']])).toEqual([[0, 1, 2]]);
		expect(columnParts(['Only'], [['one']])).toEqual([[0]]);
	});
});
