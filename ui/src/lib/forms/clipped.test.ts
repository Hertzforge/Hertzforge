import { afterEach, describe, expect, it, vi } from 'vitest';
import { clipped, cutOff } from './clipped';

describe('a closed choice whose words its edge cuts off', () => {
	afterEach(() => vi.unstubAllGlobals());

	it('is known by the room the words need beside the arrow', () => {
		expect(cutOff(300, 267, 38)).toBe(true);
		expect(cutOff(200, 267, 38)).toBe(false);
		// the arrow takes room too
		expect(cutOff(240, 267, 38)).toBe(true);
		// one drawn as wide as its words is whole
		expect(cutOff(157.4, 195, 38)).toBe(false);
		expect(cutOff(300, 0, 38), 'not laid out yet').toBe(false);
	});

	it('is told when it is resized and when another choice is taken', () => {
		let resized = () => {};
		vi.stubGlobal('ResizeObserver', class {
			constructor(go: () => void) { resized = go; }
			observe() {}
			disconnect() {}
		});
		vi.stubGlobal('document', { createElement: () => ({ getContext: () => ({ font: '', measureText: (t: string) => ({ width: t.length * 7 }) }) }) });
		vi.stubGlobal('getComputedStyle', () => ({ font: '13px x', paddingLeft: '8px', paddingRight: '30px' }));
		const node = { clientWidth: 267 };
		const said: boolean[] = [];
		const on = (is: boolean) => said.push(is);
		const shown = 'Displacement, then velocity, then acceleration';
		const act = clipped(node as never, { shown, on });
		resized();
		act.update({ shown: 'Velocity', on });
		act.update({ shown, on });
		node.clientWidth = 480;
		resized();
		expect(said).toEqual([true, false, true, false]);
	});
});
