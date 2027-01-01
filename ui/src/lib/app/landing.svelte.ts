/**
 * The landing page: what the window opens on while there is no project. New Project, Open Project and
 * the projects opened lately lead, with a smaller Start Without a Name. It is not shown where the page
 * was opened for something: an address that names a package, a file opened from the desktop, a run that
 * is live, the Simulate frame, a display window or the run log's own. Nor is it shown before the
 * service has said that there is no project: a page opened again may have one, with unsaved work.
 */
import type { DescribedFile } from '$lib/protocol/types';
import type { ShellConfig } from './config';
import { placeAt } from './places';
import type { AppState } from './state.svelte';

/** Whether a page opened at `hash` starts here; null where there is no page (a test). */
export function startsAtLanding(config: Pick<ShellConfig, 'popout' | 'embed' | 'runLog'>, hash: string | null): boolean {
	return hash !== null && !config.popout && !config.embed && !config.runLog && placeAt(hash) === null;
}

export class LandingState {
	/** The page was opened with nowhere to go, and nothing has been chosen on it since. */
	private waiting = $state(false);
	/** What each file opened lately is now (`project.describe`), by its path. */
	files = $state.raw<Record<string, DescribedFile>>({});

	constructor(
		private readonly app: AppState,
		starts: boolean
	) {
		this.waiting = starts;
	}

	/** What stands in place of the packages: the landing page, or before it the wait for the project that may have been open. */
	get page(): 'landing' | 'awaited' | null {
		if (!this.waiting || this.app.tests.live) return null;
		if (this.app.project.bringing && !this.app.project.summary) return 'awaited';
		return this.app.project.empty ? 'landing' : null;
	}

	get shown(): boolean {
		return this.page === 'landing';
	}

	/** A project was chosen, or none is wanted yet: the packages are shown. */
	leave(): void {
		this.waiting = false;
	}

	/** Read what the projects opened lately are now. The list stands as it is remembered where the service cannot say. */
	async describe(): Promise<void> {
		const paths = this.app.project.recent.map((r) => r.path);
		if (!paths.length || !this.app.analysis.isOpen) return;
		try {
			const res = await this.app.analysis.request<{ files: DescribedFile[] }>('project.describe', { paths });
			this.files = Object.fromEntries(res.files.map((f) => [f.path, f]));
		} catch {
			// each opens all the same, or says why it does not
		}
	}
}
