import { describe, expect, it } from 'vitest';
import { escapeIsTaken } from './enlarge';

/** A page holding `open` boxes, each drawn or not. */
const page = (...open: { drawn: boolean }[]) => ({ querySelectorAll: () => open.map((o) => ({ getClientRects: () => (o.drawn ? [1] : []) })) }) as unknown as ParentNode;
const plot = {} as HTMLElement;
const on = (inField: boolean) => ({ closest: () => (inField ? {} : null) }) as unknown as EventTarget;

describe('Escape on a plot that fills the page', () => {
	it('is the plot\'s when nothing is open over it', () => {
		expect(escapeIsTaken(plot, on(false), page())).toBe(false);
		expect(escapeIsTaken(plot, on(false), page({ drawn: false })), 'a menu that is not drawn').toBe(false);
	});

	it('is not taken from a menu or a question over it, nor from a field', () => {
		expect(escapeIsTaken(plot, on(false), page({ drawn: true }))).toBe(true);
		expect(escapeIsTaken(plot, on(true), page())).toBe(true);
	});
});
