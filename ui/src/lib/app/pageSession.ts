/**
 * The name a page gives the analysis service (`project.claim`), by which it takes its project back.
 *
 * It outlasts a reload, so the project is there again afterwards. The browser keeps it for the tab
 * (`sessionStorage`), and copies it into a tab duplicated or opened from this one: two pages of one
 * name would take each other's project, so only a page that was reloaded reads the name kept. A
 * frame shares its window's storage and leaves it alone.
 */
const KEY = 'hertzforge.page_session';

const fresh = (): string => (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`);

export function pageSession(win: Pick<Window, 'sessionStorage' | 'performance' | 'top' | 'self'> | null): string {
	const made = fresh();
	try {
		if (!win || win.top !== win.self) return made;
		const [entry] = win.performance.getEntriesByType('navigation') as PerformanceNavigationTiming[];
		const kept = entry?.type === 'reload' ? win.sessionStorage.getItem(KEY) : null;
		win.sessionStorage.setItem(KEY, kept || made);
		return kept || made;
	} catch {
		return made; // no storage: the name lasts as long as the page
	}
}
