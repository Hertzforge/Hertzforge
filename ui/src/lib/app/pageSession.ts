/**
 * The name a page gives the analysis service (`project.claim`), by which it takes its project back.
 *
 * It outlasts a reload, and going away and coming back in the same tab (Back, then Forward; a closed
 * tab opened again by the browser), so the project is there again afterwards. The browser keeps it
 * for the tab (`sessionStorage`), and copies it into a tab duplicated or opened from this one: two
 * pages of one name would take each other's project. So the name is read only by a page that was
 * reloaded, or where the page before it in the tab said as it went that it had left it, which a page
 * still open never has. A frame shares its window's storage and leaves it alone.
 */
const KEY = 'hertzforge.page_session';
/** The name of the page that has just left this tab, until the next one reads it. */
const LEFT = 'hertzforge.page_session_left';

const fresh = (): string => (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`);

export function pageSession(win: Pick<Window, 'sessionStorage' | 'performance' | 'top' | 'self' | 'addEventListener'> | null): string {
	const made = fresh();
	try {
		if (!win || win.top !== win.self) return made;
		const store = win.sessionStorage;
		const [entry] = win.performance.getEntriesByType('navigation') as PerformanceNavigationTiming[];
		const kept = store.getItem(LEFT) ?? (entry?.type === 'reload' ? store.getItem(KEY) : null);
		const name = kept || made;
		store.removeItem(LEFT);
		store.setItem(KEY, name);
		win.addEventListener('pagehide', () => store.setItem(LEFT, name));
		// shown again as it was left, by a browser that kept the page whole
		win.addEventListener('pageshow', () => store.removeItem(LEFT));
		return name;
	} catch {
		return made; // no storage: the name lasts as long as the page
	}
}
