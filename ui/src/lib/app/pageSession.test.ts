import { describe, expect, it } from 'vitest';
import { pageSession } from './pageSession';

describe("the page's name to the analysis service", () => {
	function tab(kept = new Map<string, string>()) {
		let hidden: () => void = () => {};
		const open = (type: string, frame = false) => {
			const self = {};
			return pageSession({ addEventListener: (what: string, does: () => void) => { if (what === 'pagehide') hidden = does; }, sessionStorage: { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) }, performance: { getEntriesByType: () => [{ type }] }, self, top: frame ? {} : self } as never);
		};
		return { kept, open, leave: () => hidden() };
	}

	it('is the same after a reload, so the project is taken back', () => {
		const { open } = tab();
		const first = open('navigate');
		expect(open('reload')).toBe(first);
		expect(open('reload')).toBe(first);
	});

	it('is the same when the tab was left and comes back, by Back and Forward or by its address', () => {
		const { kept, open, leave } = tab();
		const first = open('navigate');
		leave();
		expect(open('back_forward')).toBe(first);
		// a tab duplicated from the page now open has its storage, and a name of its own
		expect(tab(new Map(kept)).open('back_forward')).not.toBe(first);
		leave();
		expect(open('navigate')).toBe(first);
	});

	it('is a new one in a duplicated tab, which starts with a copy of the storage', () => {
		const { kept, open } = tab();
		const first = open('navigate');
		const copy = tab(new Map(kept));
		const second = copy.open('navigate');
		expect(second).not.toBe(first);
		expect(copy.open('reload')).toBe(second);
	});

	it("leaves its window's name alone in a frame, and does without storage", () => {
		const { open } = tab();
		const first = open('navigate');
		expect(open('navigate', true)).not.toBe(first);
		expect(open('reload')).toBe(first);
		expect(pageSession(null)).toBeTruthy();
		expect(pageSession({ get self() { throw new Error('refused'); } } as never)).toBeTruthy();
	});
});
