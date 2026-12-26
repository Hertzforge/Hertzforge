import { describe, expect, it } from 'vitest';
import { folderOf, forgetProject, recentProjects, rememberProject, RECENT_KEPT, savedUnits } from './recent';

function storage(start: Record<string, string> = {}) {
	const held = new Map(Object.entries(start));
	return { getItem: (k: string) => held.get(k) ?? null, setItem: (k: string, v: string) => void held.set(k, v) };
}

describe('the recent projects', () => {
	it('knows the units a project was saved in, and goes by its file first', () => {
		const s = storage();
		rememberProject('/a/one.hforge', 'One', s, 'mm-tonne-s');
		// opened again: the units it was saved in are not forgotten
		rememberProject('/a/one.hforge', 'One', s);
		expect(savedUnits('/a/one.hforge', null, s)).toBe('mm-tonne-s');
		expect(savedUnits('/a/one.hforge', 'SI', s)).toBe('SI');
		expect(savedUnits('/a/two.hforge', undefined, s)).toBeNull();
	});

	it('lists the last opened first, each once', () => {
		const s = storage();
		rememberProject('/a/one.hforge', 'One', s);
		rememberProject('/a/two.hforge', 'Two', s);
		rememberProject('/a/one.hforge', 'One renamed', s);
		expect(recentProjects(s)).toEqual([
			{ path: '/a/one.hforge', title: 'One renamed' },
			{ path: '/a/two.hforge', title: 'Two' }
		]);
	});

	it('keeps a short list, and forgets a file that is gone', () => {
		const s = storage();
		for (let i = 0; i < RECENT_KEPT + 3; i++) rememberProject(`/a/${i}.hforge`, `${i}`, s);
		expect(recentProjects(s)).toHaveLength(RECENT_KEPT);
		forgetProject('/a/10.hforge', s);
		expect(recentProjects(s)[0].path).toBe('/a/9.hforge');
	});

	it('names a project nobody named by its file', () => {
		expect(rememberProject('/a/bracket test.hforge', 'Project', storage())[0].title).toBe('bracket test');
	});

	it('is empty where what was kept cannot be read, or there is no storage', () => {
		expect(recentProjects(storage({ 'hertzforge.projects.recent': '{oops' }))).toEqual([]);
		expect(recentProjects(null)).toEqual([]);
	});

	it('names the folder on either kind of path', () => {
		expect(folderOf('/data/a/x.hforge')).toBe('/data/a');
		expect(folderOf('C:\\data\\x.hforge')).toBe('C:\\data');
	});
});
