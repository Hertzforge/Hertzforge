/**
 * The reading pane's grid: a reading with a 3-D view and several tables stacks each at its own
 * height and scrolls. With auto rows in a frame of fixed height, a narrow pane (under the 900px
 * container query) shrank every table to a sliver and their rows ran over one another.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import type { View } from '$lib/protocol/types';
import { clickDraws, columnShare, dragDivider, foldsBeside, lonePlot, PANE_MIN, shownForms, topColumns, twoForms } from './readingLayout';

const SOURCE = readFileSync(fileURLToPath(new URL('./Analyze.svelte', import.meta.url)), 'utf-8');
const STYLE = SOURCE.slice(SOURCE.indexOf('<style>'), SOURCE.indexOf('</style>'));

/** The declarations of the rules outside every at-rule whose selector is exactly `selector`. */
function topLevel(selector: string): Record<string, string> {
	const found: Record<string, string> = {};
	let depth = 0;
	let start = 0;
	for (let i = 0; i < STYLE.length; i++) {
		const c = STYLE[i];
		if (c === '{') {
			const head = STYLE.slice(start, i).replace(/\/\*[\s\S]*?\*\//g, '').trim();
			if (depth === 0 && !head.startsWith('@') && head.split(',').map((s) => s.trim()).includes(selector)) {
				const body = STYLE.slice(i + 1, STYLE.indexOf('}', i));
				for (const decl of body.split(';')) {
					const [name, ...value] = decl.split(':');
					if (value.length) found[name.trim()] = value.join(':').trim();
				}
			}
			depth++;
			start = i + 1;
		} else if (c === '}') {
			depth--;
			start = i + 1;
		}
	}
	return found;
}

describe("the reading's views", () => {
	it('each take their own height at every width, and the reading scrolls', () => {
		const grid = topLevel('.svviews.several:not(.panes)');
		expect(grid['grid-auto-rows']).toBe('max-content');
		expect(grid['overflow-y']).toBe('auto');
	});

	it('give the 3-D view a height of its own when the rows size to their content', () => {
		expect(topLevel('.svviews.several:not(.panes) .view.shape3d')['min-height']).toBe('440px');
	});
});

describe("a reading's one plot", () => {
	const of = (...kinds: string[]) => kinds.map((view) => ({ view }) as View);

	it('fills the frame: one row of the whole height, and the view at no fixed height', () => {
		expect(topLevel('.svviews.lone:not(.panes)')['grid-template-rows']).toBe('minmax(0, 1fr)');
		expect(topLevel('.svviews.lone:not(.panes) .view')['height']).toBe('auto');
	});

	it('is a plot alone: a table, a reading or a plot among others keeps its own height', () => {
		expect(lonePlot(of('spectrum'))).toBe(true);
		expect(lonePlot(of('waterfall'))).toBe(true);
		expect(lonePlot(of('table'))).toBe(false);
		expect(lonePlot(of('reading'))).toBe(false);
		expect(lonePlot(of('spectrum', 'reading'))).toBe(false);
		expect(SOURCE).toContain('class:lone={lonePlot(readViews)}');
	});
});

describe('a surface drawn two ways', () => {
	const surface = { view: 'waterfall', title: 'Scalogram' } as unknown as View;
	const flat = { view: 'matrix', title: 'Scalogram' } as unknown as View;
	const ridge = { view: 'spectrum', title: 'Ridge' } as unknown as View;
	const mac = { view: 'matrix', title: 'MAC' } as unknown as View;

	it('shows the surface in 3D and the flat map in 2D, with what else the reading holds', () => {
		expect(twoForms([surface, flat, ridge])).toBe(true);
		expect(shownForms([surface, flat, ridge], false)).toEqual([surface, ridge]);
		expect(shownForms([surface, flat, ridge], true)).toEqual([flat, ridge]);
	});

	it('leaves a reading with only one of them as it is', () => {
		expect(twoForms([mac, ridge])).toBe(false);
		expect(shownForms([mac, ridge], false)).toEqual([mac, ridge]);
		expect(shownForms([surface, ridge], true)).toEqual([surface, ridge]);
	});
});

// A time comparison's scores on its geometry come across the top of its traces and stage, the
// score table and summary beside them, as the earlier program laid its TRAC pane out.
describe('a 3-D view placed across the top', () => {
	const shape = (place?: 'top') => ({ view: 'shape3d', title: 'Average TRAC: 0.872', ...(place ? { place } : {}) }) as unknown as View;
	const plot = { view: 'spectrum', title: 'traces' } as unknown as View;
	const stage = { view: 'waterfall', title: 'stage' } as unknown as View;
	const table = { view: 'table', title: 'scores' } as unknown as View;
	const reading = { view: 'reading', title: 'summary' } as unknown as View;

	it('puts the plots under it and the tables and readings beside them', () => {
		expect(topColumns([shape('top'), plot, stage, table, reading])).toEqual({ main: [0, 1, 2], side: [3, 4] });
	});

	it('leaves a reading whose 3-D view is not placed to the usual layout', () => {
		expect(topColumns([shape(), plot, table])).toBeNull();
		expect(topColumns([plot, stage, table, reading])).toBeNull();
	});

	// the narrow frame stacks the two columns; auto rows in its fixed height were squeezed to fit
	// it and the column of tables ran over the 3-D view
	it('stacks each column at its own height on a narrow frame', () => {
		expect(topLevel('.svviews.top')['grid-auto-rows']).toBe('max-content');
	});
});

describe('a click in a 3-D view the selection shows', () => {
	const select = { op: 'project.time_comparison', params: {}, param: 'station', column: 0 };
	const scored = { view: 'shape3d', title: 'map', pick: { op: 'project.time_comparison', params: {}, target: 'nodes' } } as unknown as View;
	const scores = { view: 'table', title: 'scores', columns: [], rows: [], select } as unknown as View;

	it('draws when the table beside it picks rows with the same operation', () => {
		expect(clickDraws(scored, [scored, scores])).toBe(true);
	});

	// a part's view carries the click that adds an entity, which showing a selection never runs
	it('does nothing when no table beside it draws with that operation', () => {
		const adds = { ...scored, pick: { op: 'project.add_element', params: {}, target: 'nodes' } } as unknown as View;
		expect(clickDraws(adds, [adds, scores])).toBe(false);
		expect(clickDraws(scored, [scored])).toBe(false);
		expect(clickDraws({ view: 'shape3d', title: 'plain' } as unknown as View, [scores])).toBe(false);
	});
});


describe('a divider between two panes', () => {
	const heights = [400, 200, 150];
	const grows = [3, 2, 2];

	it('trades height between the pane above and the one below, the others kept', () => {
		const w = dragDivider(heights, grows, 0, -100);
		const px = w.map((g) => (g * 750) / 7);
		expect(px[0]).toBeCloseTo(300);
		expect(px[1]).toBeCloseTo(300);
		expect(px[2]).toBeCloseTo(150);
	});

	it('keeps the sum of the weights, so a pane with no weight of its own opens at its default share', () => {
		const w = dragDivider(heights, grows, 1, 40);
		expect(w.reduce((s, g) => s + g, 0)).toBeCloseTo(7);
	});

	it('stops a pane at its least height, from either side', () => {
		const up = dragDivider(heights, grows, 0, -1000).map((g) => (g * 750) / 7);
		expect(up[0]).toBeCloseTo(PANE_MIN);
		expect(up[1]).toBeCloseTo(600 - PANE_MIN);
		const down = dragDivider(heights, grows, 0, 1000).map((g) => (g * 750) / 7);
		expect(down[1]).toBeCloseTo(PANE_MIN);
	});

	it('splits two panes too short for the least height evenly instead of growing them', () => {
		const w = dragDivider([100, 60], [1, 1], 0, 50);
		expect(w[0]).toBeCloseTo(1);
		expect(w[1]).toBeCloseTo(1);
	});
});

describe('the divider between the columns', () => {
	it('gives the main column the width left of it, within a fifth of either side', () => {
		expect(columnShare(700, 100, 1000)).toBeCloseTo(0.6);
		expect(columnShare(0, 100, 1000)).toBe(0.2);
		expect(columnShare(2000, 100, 1000)).toBe(0.8);
	});
});

describe('the dividers in the layout', () => {
	it('show only where the panes share the frame, not stacked on a narrow one', () => {
		expect(topLevel('.divider')['display']).toBe('none');
		expect(topLevel('.coledge')['display']).toBe('none');
		const wide = STYLE.slice(STYLE.indexOf('@container (min-width: 900px)'));
		expect(wide).toMatch(/\.divider,\s*\.coledge\s*\{\s*display: block;/);
	});

	it('size a pane by its weight in the wide layout, over the defaults of every kind of pane', () => {
		const wide = STYLE.slice(STYLE.indexOf('@container (min-width: 900px)'));
		expect(wide).toMatch(/\.svviews\.top \.tcol > \.view\.pane\.sized:has\(\.pbody\) \{\s*flex: var\(--grow\) 1 0px;/);
		// after the side table's rule, which it must outrank or tie
		expect(wide.indexOf('.view.pane.sized')).toBeGreaterThan(wide.indexOf('.tcol.side > .view.table'));
		expect(wide).toContain('minmax(0, var(--main-fr, 3fr)) minmax(0, var(--side-fr, 2fr))');
	});

	it('are drawn in both layouts that place a 3-D view across the top', () => {
		expect(SOURCE.match(/data-testid="divider-columns"/g)).toHaveLength(2);
		expect(SOURCE.match(/class="divider"/g)).toHaveLength(2);
	});
});

describe('the tree and the action table beside a page read across', () => {
	it('start folded on a narrow screen, and only there', () => {
		expect(foldsBeside(1100, true)).toBe(true);
		expect(foldsBeside(1440, true)).toBe(false);
		// a plot or a table beside them is read in a column, at any width
		expect(foldsBeside(1100, false)).toBe(false);
	});
});
