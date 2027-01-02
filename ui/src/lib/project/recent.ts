/** The projects opened or saved lately, newest first: what Open lists so a path need not be typed again. Kept with the app's other preferences. */

import type { DescribedFile } from '$lib/protocol/types';
import { counted } from '$lib/viz/format';
import { projectName } from './names';

export interface Recent {
	path: string;
	title: string;
	/** The unit system it was last saved in here. */
	units?: string;
}

export const RECENT_KEY = 'hertzforge.projects.recent';
export const RECENT_KEPT = 8;

type Store = Pick<Storage, 'getItem' | 'setItem'>;

function store(): Store | null {
	try {
		return globalThis.localStorage ?? null;
	} catch {
		return null;
	}
}

export function recentProjects(storage: Store | null = store()): Recent[] {
	try {
		const kept: unknown = JSON.parse(storage?.getItem(RECENT_KEY) ?? '[]');
		return Array.isArray(kept) ? kept.filter((r): r is Recent => typeof r?.path === 'string' && typeof r?.title === 'string').slice(0, RECENT_KEPT) : [];
	} catch {
		return [];
	}
}

function keep(list: Recent[], storage: Store | null): Recent[] {
	try {
		storage?.setItem(RECENT_KEY, JSON.stringify(list));
	} catch {
		/* not kept; the list is still right until the app closes */
	}
	return list;
}

/** `path` put first, once. */
export function rememberProject(path: string, title: string, storage: Store | null = store(), units?: string): Recent[] {
	// a project nobody named is told by its file
	const said = projectName(title, path);
	const before = recentProjects(storage).find((r) => r.path === path)?.units;
	const kept = units ?? before;
	return keep([{ path, title: said, ...(kept ? { units: kept } : {}) }, ...recentProjects(storage).filter((r) => r.path !== path)].slice(0, RECENT_KEPT), storage);
}

/** The unit system a project was saved in, as its file says or else as this app remembers. */
export function savedUnits(path: string, said: string | null | undefined, storage: Store | null = store()): string | null {
	return said || (recentProjects(storage).find((r) => r.path === path)?.units ?? null);
}

export function forgetProject(path: string, storage: Store | null = store()): Recent[] {
	return keep(
		recentProjects(storage).filter((r) => r.path !== path),
		storage
	);
}

/** The folder a path is in, to tell two projects of one name apart. */
export function folderOf(path: string): string {
	return path.replace(/[\\/][^\\/]*$/, '') || '/';
}

/** The file a project named `title` has in `folder`, as the service names one: no character a file system refuses. */
export function fileIn(folder: string, title: string): string {
	const at = folder.trim().replace(/[\\/]+$/, '');
	const name = title.replace(/[\\/:*?"<>|]/g, '-').replace(/^[. ]+|[. ]+$/g, '') || 'Project';
	return `${at}${at.includes('\\') && !at.includes('/') ? '\\' : '/'}${name}.hforge`;
}

/** When a file was changed, as a person says it: the time today, then yesterday, then the date. */
export function whenSaid(unix: number | null | undefined, now = new Date()): string {
	if (typeof unix !== 'number') return '';
	const at = new Date(unix * 1000);
	const day = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
	const days = Math.round((day(now) - day(at)) / 86_400_000);
	if (days === 0) return `Today, ${at.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}`;
	if (days === 1) return 'Yesterday';
	return at.toLocaleDateString('en-US', { month: 'long', day: 'numeric', ...(at.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }) });
}

/** How many tests and runs a file holds; what it does not say is left out, never put as none. */
export function holdsWords(file: Pick<DescribedFile, 'tests' | 'runs'> | undefined): string {
	return [typeof file?.tests === 'number' ? counted(file.tests, 'test') : '', typeof file?.runs === 'number' ? counted(file.runs, 'run') : ''].filter(Boolean).join(', ');
}
