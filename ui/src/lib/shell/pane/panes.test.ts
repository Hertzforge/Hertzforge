import { describe, expect, it } from 'vitest';
import { keyStep, LONG_STEP, STEP } from './edge';
import { GIVES_WAY, givesWay, PANES, PANES_KEY, PanesState, STRIP, WORK_LEAST, type PaneId, type PaneSpec } from './panes.svelte';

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

describe('two windows on one record', () => {
	/** A window's storage event, as the browser gives it to every other window. */
	const windowOf = () => {
		const heard: ((e: { key: string | null }) => void)[] = [];
		return { addEventListener: (_: string, f: never) => void heard.push(f), say: (key: string | null) => heard.forEach((f) => f({ key })) };
	};

	it('keeps the size the other gave a pane when this one folds it, and the fold when this one sizes it', () => {
		const local = store();
		const [one, other] = [new PanesState(local, null, null), new PanesState(local, null, null)];
		other.resize('runlog', 700);
		one.set('runlog', true);
		expect(JSON.parse(local.getItem(PANES_KEY)!).runlog).toEqual({ size: 700, folded: true });
		other.resize('runlog', 720);
		expect(JSON.parse(local.getItem(PANES_KEY)!).runlog).toEqual({ size: 720, folded: true });
	});

	it('follows what the other folds and sizes, and nothing else that is stored', () => {
		const local = store();
		const there = windowOf();
		const [one, other] = [new PanesState(local, null, there as never), new PanesState(local, null, null)];
		other.set('project', true);
		other.resize('project', 333);
		there.say('hertzforge.units');
		expect([one.folded('project'), one.size('project')]).toEqual([false, null]);
		there.say(PANES_KEY);
		expect([one.folded('project'), one.size('project')]).toEqual([true, 333]);
	});
});

describe('a window with no room for its panes', () => {
	const all = [...GIVES_WAY];
	const least = (ids: readonly PaneId[]) => ids.reduce((sum, id) => sum + PANES[id].min, 0);

	it('folds the project first, then the agent\'s activity, then the Run Log, and no more than it must', () => {
		const full = WORK_LEAST + least(all);
		expect(givesWay(Infinity, all, 0, null)).toEqual([]);
		expect(givesWay(full, all, 0, null)).toEqual([]);
		expect(givesWay(full - 1, all, 0, null)).toEqual(['project']);
		expect(givesWay(full - PANES.project.min + STRIP - 1, all, 0, null)).toEqual(['project', 'agent']);
		expect(givesWay(0, all, 0, null)).toEqual(['project', 'agent', 'runlog']);
		expect(givesWay(full - 1, all, 0, 'project'), 'the one asked for last goes last').toEqual(['agent']);
		expect(givesWay(WORK_LEAST + PANES.runlog.min, ['runlog'], 1, null), 'a strip takes room too').toEqual(['runlog']);
	});

	it('folds them for the time being: nothing is stored, and they are back when there is room', () => {
		const local = store();
		const panes = new PanesState(local, null);
		for (const id of ['project', 'runlog'] as const) {
			panes.drawn.add(id);
			panes.resize(id, PANES[id].max);
		}
		const held = local.getItem(PANES_KEY);
		panes.room = WORK_LEAST + PANES.runlog.min + PANES.project.min - 1;
		expect([panes.folded('project'), panes.isTucked('project'), panes.shut('project'), panes.folded('runlog')]).toEqual([true, true, false, false]);
		expect(local.getItem(PANES_KEY)).toBe(held);
		panes.room = 3000;
		expect([panes.folded('project'), panes.size('project'), panes.size('runlog')]).toEqual([false, PANES.project.max, PANES.runlog.max]);
	});

	it('opens the one a person asks for in another\'s place', () => {
		const panes = new PanesState(store(), null);
		for (const id of ['project', 'runlog'] as const) panes.drawn.add(id);
		panes.room = WORK_LEAST + PANES.runlog.min + STRIP;
		expect([panes.folded('project'), panes.folded('runlog')]).toEqual([true, false]);
		panes.set('project', false);
		expect([panes.folded('project'), panes.folded('runlog')]).toEqual([false, true]);
	});

	it('says where there is no room for one at all, how much is missing, and no longer once there is', () => {
		const p = new PanesState(store(), null);
		p.drawn.add('project').add('runlog');
		p.room = WORK_LEAST + 2 * STRIP;
		expect(p.noRoom, 'nobody asked for one').toBeNull();
		p.set('runlog', false);
		expect(p.folded('runlog')).toBe(true);
		expect(p.noRoom).toEqual({ id: 'runlog', short: PANES.runlog.min - STRIP });
		p.room += PANES.runlog.min - STRIP;
		expect(p.folded('runlog')).toBe(false);
		expect(p.noRoom).toBeNull();
		p.room = WORK_LEAST + 2 * STRIP;
		expect(p.noRoom, 'it stood, and gave way since').toBeNull();
		p.set('runlog', false);
		p.noRoom = null;
		expect(p.noRoom, 'put away').toBeNull();
	});

	it('lets an edge go no further than the package beside it can give', () => {
		const panes = new PanesState(store(), null);
		panes.spare.project = () => 25;
		panes.resize('project', 500, 280);
		expect(panes.size('project')).toBe(305);
		panes.spare.project = () => 0;
		panes.resize('project', 640);
		expect(panes.size('project'), 'what is drawn is not known: nothing to add to').toBe(640);
		panes.resize('project', 400, 305);
		expect(panes.size('project'), 'an edge that cannot move leaves the size kept for a wider window').toBe(640);
		panes.resize('project', 240, 305);
		expect(panes.size('project'), 'narrower is always free').toBe(240);
	});
});

it('gives every pane a default between its least and its most', () => {
	for (const [id, spec] of Object.entries(PANES) as [PaneId, PaneSpec][]) {
		expect(spec.size, id).toBeGreaterThanOrEqual(spec.min);
		expect(spec.size, id).toBeLessThanOrEqual(spec.max);
	}
});
