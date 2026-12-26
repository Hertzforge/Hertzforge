import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { focusFirst, nextStop } from './trapFocus';

describe('Tab in an open box', () => {
	it('goes round its stops, never out of it', () => {
		expect([nextStop(0, 3, false), nextStop(2, 3, false), nextStop(0, 3, true)]).toEqual([1, 0, 2]);
	});
	it('comes in at an end from outside, and stays put where there is nothing to stop at', () => {
		expect([nextStop(-1, 3, false), nextStop(-1, 3, true), nextStop(-1, 0, false)]).toEqual([0, 2, -1]);
	});
});

describe('a box whose act was refused', () => {
	it('has the focus on its first field again', () => {
		const asked: string[] = [];
		const field = { focused: false, focus: () => (field.focused = true) };
		focusFirst({ querySelector: (q: string) => (asked.push(q), field) } as unknown as HTMLElement);
		expect(field.focused).toBe(true);
		expect(asked).toEqual(['[data-first]']);
		expect(() => focusFirst(null)).not.toThrow();
	});
	it('the acknowledgement past the ratings asks for it once its button is on again', () => {
		const source = readFileSync(resolve('src/lib/acquire/OverrideDialog.svelte'), 'utf8');
		expect(source).toMatch(/import \{ tick \} from 'svelte'/);
		expect(source).toMatch(/if \(ok\) return close\(\);[^}]*await tick\(\);\s*focusFirst\(dialog\);/);
		expect(source).toMatch(/bind:this=\{dialog\}/);
		expect(source).toMatch(/<textarea[^>]*data-first/);
	});
});
