import { describe, expect, it } from 'vitest';
import { keyStep, LONG_STEP, STEP } from './edge';
import { PANES, PANES_KEY, PanesState, type PaneId, type PaneSpec } from './panes.svelte';

/** A browser's storage, as far as the panes use it. */
function store(held: Record<string, string> = {}): Storage {
	const map = new Map(Object.entries(held));
	return {
		getItem: (k: string) => map.get(k) ?? null,
		setItem: (k: string, v: string) => void map.set(k, v),
		removeItem: (k: string) => void map.delete(k),
		clear: () => map.clear(),
		key: (i: number) => [...map.keys()][i] ?? null,
		get length() { return map.size; }
	};
}

describe('what is kept of a pane', () => {
	it('is its folded state and its size, in one record, there after a reload', () => {
		const local = store();
		const panes = new PanesState(local, null);
		expect([panes.folded('project'), panes.folded('console'), panes.size('project')]).toEqual([false, true, null]);
		panes.set('project', true);
		panes.resize('project', 333);
		panes.set('console', false);
		const again = new PanesState(local, null);
		expect([again.folded('project'), again.size('project'), again.css('project'), again.folded('console')]).toEqual([true, 333, '333px', false]);
		again.restore('project');
		expect(new PanesState(local, null).css('project')).toBe(PANES.project.fluid);
		expect(local.length).toBe(1);
	});

	it('is held between the pane\'s least and most, and junk in the record is let go', () => {
		const local = store({ [PANES_KEY]: JSON.stringify({ project: { size: 9999, folded: 'yes' }, actions: 7, gone: { folded: true }, report: { size: null } }) });
		const panes = new PanesState(local, null);
		expect([panes.size('project'), panes.folded('project'), panes.size('actions'), panes.size('report')]).toEqual([PANES.project.max, false, null, null]);
		panes.resize('project', 1);
		expect(panes.size('project')).toBe(PANES.project.min);
		expect(new PanesState(store({ [PANES_KEY]: 'not json' }), null).folded('project')).toBe(false);
	});

	it('takes over what was stored under the old names, once', () => {
		const local = store({
			'hertzforge.projectTree': '{"away":true}',
			'hertzforge.actionTable': '{"away":false,"width":400}',
			'hertzforge.simulateTree': '{"away":true}',
			'hertzforge.runlog.width': '700',
			'hertzforge.console.shown': '1'
		});
		const session = store({ 'hertzforge.rail.collapsed': '1' });
		const panes = new PanesState(local, session);
		expect([panes.folded('project'), panes.folded('actions'), panes.size('actions'), panes.folded('simulation'), panes.size('runlog'), panes.folded('console'), panes.folded('menu')]).toEqual([true, false, 400, true, 700, false, true]);
		expect([local.length, session.length]).toEqual([1, 0]);
		// an old name written again by nothing of ours is not taken over the record
		local.setItem('hertzforge.projectTree', '{"away":false}');
		expect(new PanesState(local, session).folded('project')).toBe(true);
	});

	it('is not lost where another part of the window changed another pane', () => {
		const local = store();
		const [shell, frame] = [new PanesState(local, null), new PanesState(local, null)];
		frame.set('summary', true);
		shell.set('project', true);
		expect([new PanesState(local, null).folded('summary'), new PanesState(local, null).folded('project')]).toEqual([true, true]);
		frame.reread();
		expect(frame.folded('project')).toBe(true);
	});

	it('works with storage refused', () => {
		const refused = { getItem: () => { throw new Error('refused'); }, setItem: () => { throw new Error('refused'); }, removeItem: () => {} } as unknown as Storage;
		const panes = new PanesState(refused, refused);
		panes.set('project', true);
		expect(panes.folded('project')).toBe(true);
	});
});

describe('a pane folded for the screen on show', () => {
	it('goes back to how the person had it, and none of it is stored', () => {
		for (const had of [true, false]) {
			const local = store();
			const panes = new PanesState(local, null);
			panes.set('project', had);
			const before = local.getItem(PANES_KEY);
			panes.tuck('project', 'run', true);
			expect([panes.folded('project'), panes.isTucked('project')]).toEqual([true, true]);
			panes.tuck('project', 'run', false);
			expect([panes.folded('project'), panes.isTucked('project')]).toEqual([had, false]);
			expect(local.getItem(PANES_KEY)).toBe(before);
		}
	});

	it('stays open for the visit where the person opens it, and folds itself at the next', () => {
		const local = store();
		const panes = new PanesState(local, null);
		panes.tuck('project', 'run', true);
		panes.set('project', false);
		panes.tuck('project', 'run', true);
		expect(panes.folded('project')).toBe(false);
		expect(local.getItem(PANES_KEY)).toBeNull();
		panes.tuck('project', 'run', false);
		panes.tuck('project', 'run', true);
		expect(panes.folded('project')).toBe(true);
	});

	it('stays folded until every reason has gone', () => {
		const panes = new PanesState(store(), null);
		panes.tuck('project', 'run', true);
		panes.tuck('project', 'article', true);
		panes.tuck('project', 'run', false);
		expect(panes.folded('project')).toBe(true);
		panes.tuck('project', 'article', false);
		expect(panes.folded('project')).toBe(false);
	});
});

describe('the edge of a pane', () => {
	it('moves by the arrow keys the way the pane grows, further with Shift', () => {
		expect([keyStep('ArrowRight', false, true, true), keyStep('ArrowRight', false, true, false), keyStep('ArrowLeft', true, true, true)]).toEqual([STEP, -STEP, -LONG_STEP]);
		expect([keyStep('ArrowUp', false, false, false), keyStep('ArrowDown', true, false, true)]).toEqual([STEP, LONG_STEP]);
		expect([keyStep('ArrowUp', false, true, true), keyStep('Enter', false, true, true)]).toEqual([null, null]);
	});
});

it('gives every pane a default between its least and its most', () => {
	for (const [id, spec] of Object.entries(PANES) as [PaneId, PaneSpec][]) {
		expect(spec.size, id).toBeGreaterThanOrEqual(spec.min);
		expect(spec.size, id).toBeLessThanOrEqual(spec.max);
	}
});
