import { describe, expect, it } from 'vitest';
import { beside, EDGE, GAP, placed, type Box } from './place';

const VIEW = { width: 1280, height: 800 };
const button: Box = { left: 1220, top: 110, right: 1246, bottom: 136 };
const covers = (at: { left: number; top: number }, w: number, h: number, b: Box) => at.left < b.right && b.left < at.left + w && at.top < b.bottom && b.top < at.top + h;

describe('where a menu opens', () => {
	it('is under its button, on the side asked for, or over it where there is no room under', () => {
		expect(placed(button, 200, 300, VIEW, [], true)).toEqual({ left: 1046, top: 136 + GAP });
		const low = { ...button, top: 700, bottom: 726 };
		expect(placed(low, 200, 300, VIEW, [], true)).toEqual({ left: 1046, top: 700 - 300 - GAP });
		expect(placed(button, 200, 300, VIEW)).toEqual({ left: VIEW.width - 200 - EDGE, top: 140 });
		expect(placed(low, 200, 300, VIEW, [], false, true).top).toBe(396);
	});

	it('never covers Stop and Abort where the screen has another place for it', () => {
		const ends = { left: 970, top: 190, right: 1262, bottom: 238 };
		const at = placed(button, 220, 380, VIEW, [ends], true);
		expect(covers(at, 220, 380, ends)).toBe(false);
		expect([at.left + 220 + GAP, at.top]).toEqual([ends.left, 140]);
		// where they are at the left, it stands to their right; where they fill the width, over or under them
		const wide = { left: 0, top: 190, right: 1280, bottom: 238 };
		const small = { ...button, top: 150, bottom: 176 };
		expect(covers(placed(small, 220, 100, VIEW, [wide], true), 220, 100, wide)).toBe(false);
		expect(covers(placed({ ...button, left: 20, right: 46 }, 220, 380, VIEW, [{ ...ends, left: 10, right: 300 }]), 220, 380, { ...ends, left: 10, right: 300 })).toBe(false);
	});

	it('stays by its button where every place would cover them', () => {
		expect(placed(button, 200, 300, VIEW, [{ left: 0, top: 0, right: 1280, bottom: 800 }], true)).toEqual({ left: 1046, top: 140 });
	});
});

describe('a box that stays open beside a live run', () => {
	const view = { width: 1100, height: 800 };
	const over = (at: { left: number; top: number; height: number }, w: number, h: number, c: Box) => at.left < c.right && c.left < at.left + w && at.top < c.bottom && c.top < at.top + Math.min(h, at.height);

	it('stands in the middle where that covers neither Stop nor Abort, and beside them where it would', () => {
		expect(beside(560, 600, view, [])).toEqual({ left: 270, top: 96, height: 696 });
		const ends = { left: 800, top: 200, right: 1080, bottom: 290 };
		const at = beside(560, 600, view, [ends]);
		expect(over(at, 560, 600, ends)).toBe(false);
		expect(at).toEqual({ left: 236, top: 96, height: 696 });
	});

	it('is made less high where no place on the window is clear of them', () => {
		for (const ends of [{ left: 400, top: 500, right: 700, bottom: 560 }, { left: 400, top: 40, right: 700, bottom: 120 }]) {
			const at = beside(560, 680, view, [ends]);
			expect(over(at, 560, 680, ends)).toBe(false);
			expect(at.height).toBeGreaterThan(400);
			expect(at.top).toBeGreaterThanOrEqual(0);
			expect(at.top + at.height).toBeLessThanOrEqual(view.height);
		}
		// one in the header and one at the bottom of the page: between the two
		const both = [{ left: 580, top: 86, right: 722, bottom: 112 }, { left: 136, top: 746, right: 416, bottom: 796 }];
		expect(beside(560, 680, view, both)).toEqual({ left: 270, top: 112 + GAP, height: 746 - 112 - 2 * GAP });
	});
});
