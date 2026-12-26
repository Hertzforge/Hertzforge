import { describe, expect, it } from 'vitest';
import { pageSession } from './pageSession';

describe("the page's name to the analysis service", () => {
	function tab(kept = new Map<string, string>()) {
		const open = (type: string, frame = false) => {
			const self = {};
			return pageSession({ sessionStorage: { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v) }, performance: { getEntriesByType: () => [{ type }] }, self, top: frame ? {} : self } as never);
		};
		return { kept, open };
	}

	it('is the same after a reload, so the project is taken back', () => {
		const { open } = tab();
		const first = open('navigate');
		expect(open('reload')).toBe(first);
		expect(open('reload')).toBe(first);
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
