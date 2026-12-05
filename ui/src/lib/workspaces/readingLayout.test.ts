/**
 * The reading pane's grid: a reading with a 3-D view and several tables stacks each at its own
 * height and scrolls. With auto rows in a frame of fixed height, a narrow pane (under the 900px
 * container query) shrank every table to a sliver and their rows ran over one another.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import type { View } from '$lib/protocol/types';
import { clickDraws, lonePlot, shownForms, topColumns, twoForms } from './readingLayout';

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

