import { describe, expect, it } from 'vitest';
import { EDGE, GAP, placed, type Box } from './place';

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
