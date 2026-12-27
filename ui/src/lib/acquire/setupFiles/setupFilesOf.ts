/** The setup files of a test's screen: its bar's, and those a setup's standing is asked by as it is sent. */
import type { AppState } from '$lib/app/state.svelte';
import type { SetupModule } from './setupFile';
import { SetupFiles } from './setupFiles.svelte';
import { hostFor } from './setupHosts';
import { originFor, originKey, SetupOriginState } from './setupOrigin.svelte';

function storage(): Storage | null {
	try {
		return typeof localStorage === 'undefined' ? null : localStorage;
	} catch {
		return null;
	}
}

export function setupFilesOf(app: AppState, module: SetupModule): SetupFiles {
	const host = hostFor(app, module);
	const origin = originFor(host.store, () => new SetupOriginState(() => host.key(), app.config.popout ? null : storage(), originKey(module), () => host.replaced?.() ?? null));
	return new SetupFiles(host, app.analysis, app.project, origin);
}

/** How long a setup waits to be sent for its standing: past it, it goes as it stood when last asked. */
const WAIT_MS = 3000;

/** The standing of what `module`'s draft was seeded from, as the project has it now, put in the draft's notes. */
export async function standNow(app: AppState, module: SetupModule): Promise<void> {
	let timer: ReturnType<typeof setTimeout> | undefined;
	await Promise.race([setupFilesOf(app, module).restand(), new Promise<void>((done) => (timer = setTimeout(done, WAIT_MS)))]);
	clearTimeout(timer);
}
