import { describe, expect, it } from 'vitest';
import { fileIn, folderOf, forgetProject, holdsWords, recentProjects, rememberProject, RECENT_KEPT, savedUnits, whenSaid } from './recent';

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

	it('puts a new file in its folder under the name the service gives it', () => {
		expect(fileIn('/data/a/', 'Bracket Qual')).toBe('/data/a/Bracket Qual.hforge');
		expect(fileIn('C:\\data\\', 'X/Y: 2')).toBe('C:\\data\\X-Y- 2.hforge');
		expect(fileIn('/data', ' ..')).toBe('/data/Project.hforge');
	});

	it('says when a file was changed as a person does, and what it holds, leaving out what is not known', () => {
		const now = new Date(2026, 11, 30, 15, 0);
		const at = (...d: [number, number, number, number, number]) => new Date(...d).getTime() / 1000;
		expect(whenSaid(at(2026, 11, 30, 9, 41), now)).toMatch(/^Today, 9:41.AM$/);
		expect(whenSaid(at(2026, 11, 29, 23, 59), now)).toBe('Yesterday');
		expect(whenSaid(at(2026, 11, 22, 8, 0), now)).toBe('December 22');
		expect(whenSaid(at(2025, 11, 22, 8, 0), now)).toBe('December 22, 2025');
		expect(whenSaid(null, now)).toBe('');
		expect(holdsWords({ tests: 1, runs: 0 })).toBe('1 test, 0 runs');
		expect(holdsWords({ tests: null, runs: null })).toBe('');
		expect(holdsWords(undefined)).toBe('');
	});
});
