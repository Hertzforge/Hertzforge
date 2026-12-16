import { afterEach, describe, expect, it, vi } from 'vitest';
import { advanced, checkForUpdates, listenForUpdateMenu, progressFraction, progressWords, type DownloadEvent, type UpdateProgress } from './updates';
import { updating } from './updating.svelte';

type Handler = () => void;

function desktop() {
	const handlers = new Map<string, Handler>();
	let unlistened = 0;
	(globalThis as { __TAURI__?: unknown }).__TAURI__ = {
		event: {
			listen: (name: string, handler: Handler) => {
				handlers.set(name, handler);
				return Promise.resolve(() => {
					unlistened += 1;
					handlers.delete(name);
				});
			}
		}
	};
	return { handlers, unlistened: () => unlistened };
}

afterEach(() => {
	delete (globalThis as { __TAURI__?: unknown }).__TAURI__;
});

describe('the app menu\'s Check for Updates', () => {
	it('runs the check each time the menu item is chosen', async () => {
		const app = desktop();
		let checks = 0;
		const stop = listenForUpdateMenu(() => (checks += 1));
		await Promise.resolve();
		app.handlers.get('update-menu')?.();
		app.handlers.get('update-menu')?.();
		expect(checks).toBe(2);
		stop();
		expect(app.unlistened()).toBe(1);
	});

	it('stops listening when stopped before the listener was in place', async () => {
		const app = desktop();
		const stop = listenForUpdateMenu(() => undefined);
		stop();
		await Promise.resolve();
		await Promise.resolve();
		expect(app.unlistened()).toBe(1);
		expect(app.handlers.has('update-menu')).toBe(false);
	});

	it('does nothing in a browser', () => {
		const stop = listenForUpdateMenu(() => {
			throw new Error('no menu in a browser');
		});
		expect(() => stop()).not.toThrow();
	});
});

describe('an update on its way in', () => {
	const MB = 1024 * 1024;
	const start: UpdateProgress = { version: '9.9.9', phase: 'downloading', received: 0, total: null };

	it('counts the bytes against the size the server gave', () => {
		let now = advanced(start, { event: 'Started', data: { contentLength: 80 * MB } });
		expect(progressFraction(now)).toBe(0);
		now = advanced(now, { event: 'Progress', data: { chunkLength: 15 * MB } });
		now = advanced(now, { event: 'Progress', data: { chunkLength: 5 * MB } });
		expect(progressFraction(now)).toBe(0.25);
		expect(progressWords(now)).toBe('Downloading 20.0 of 80.0 MB');
		now = advanced(now, { event: 'Finished' });
		expect(now.phase).toBe('installing');
		expect(progressFraction(now)).toBe(1);
		expect(progressWords(now)).toBe('Installing...');
	});

	it('has no fill to show without a size, and says what has come', () => {
		let now = advanced(start, { event: 'Started', data: {} });
		expect(progressFraction(now)).toBeNull();
		expect(progressWords(now)).toBe('Starting the download...');
		now = advanced(now, { event: 'Progress', data: { chunkLength: 3 * MB } });
		expect(progressFraction(now)).toBeNull();
		expect(progressWords(now)).toBe('Downloading 3.0 MB');
	});

	function updater(
		download: (onEvent?: (said: DownloadEvent) => void) => Promise<void>,
		beforeInstall: () => Promise<unknown> = () => Promise.resolve(null)
	) {
		const seen: (UpdateProgress | null)[] = [];
		const said: string[] = [];
		const did: string[] = [];
		(globalThis as { __TAURI__?: unknown }).__TAURI__ = {
			core: { invoke: (command: string) => (did.push(command), beforeInstall()) },
			updater: {
				check: () =>
					Promise.resolve({
						version: '9.9.9',
						currentVersion: '9.9.8',
						download: (onEvent?: (said: DownloadEvent) => void) => (did.push('download'), download(onEvent)),
						install: () => (did.push('install'), Promise.resolve())
					})
			},
			dialog: { ask: () => Promise.resolve(true), message: (text: string) => (said.push(text), Promise.resolve()) },
			process: { relaunch: () => (did.push('relaunch'), seen.push(updating.now), Promise.resolve()) }
		};
		return { seen, said, did };
	}

	it('shows the download, the install and the relaunch, and nothing after', async () => {
		const app = updater(async (onEvent) => {
			app.seen.push(updating.now);
			onEvent?.({ event: 'Started', data: { contentLength: 10 * MB } });
			onEvent?.({ event: 'Progress', data: { chunkLength: 4 * MB } });
			app.seen.push(updating.now);
			onEvent?.({ event: 'Finished' });
			app.seen.push(updating.now);
		});
		expect(await checkForUpdates()).toBe('Hertzforge 9.9.9 installed.');
		expect(app.seen.map((now) => now?.phase)).toEqual(['downloading', 'downloading', 'installing', 'relaunching']);
		expect(app.seen[0]).toMatchObject({ version: '9.9.9', received: 0, total: null });
		expect(app.seen[1]).toMatchObject({ received: 4 * MB, total: 10 * MB });
		expect(updating.now).toBeNull();
		expect(app.did).toEqual(['download', 'before_install', 'install', 'relaunch']);
	});

	it('installs nothing when the app refuses between the download and the install', async () => {
		const live = 'A Random run is live on the shaker.\n\nStop the test, then install the update.';
		const app = updater(() => Promise.resolve(), () => Promise.reject(live));
		expect(await checkForUpdates()).toBe(`The update did not install: ${live}`);
		expect(app.did).toEqual(['download', 'before_install']);
		expect(app.said).toEqual([`The update did not install: ${live}`]);
		expect(updating.now).toBeNull();
	});

	it('takes the bar down when the update does not install', async () => {
		const app = updater(() => Promise.reject(new Error('signature mismatch')));
		expect(await checkForUpdates()).toBe('The update did not install: signature mismatch');
		expect(app.said).toEqual(['The update did not install: signature mismatch']);
		expect(updating.now).toBeNull();
	});
});

describe('the check at launch', () => {
	const NO_ARCHIVE = 'None of the fallback platforms `["linux-x86_64-deb", "linux-x86_64"]` were found in the response `platforms` object';

	/** A storage that starts with `kept` and remembers what is set. */
	function storage(kept: Record<string, string> = {}) {
		return { getItem: (k: string) => kept[k] ?? null, setItem: (k: string, v: string) => void (kept[k] = v), kept };
	}

	/** A newly opened app whose updater answers `check`, and everything it was asked to do. */
	async function opened(check: (did: string[]) => Promise<unknown>) {
		const did: string[] = [];
		const note = (what: string, answer?: unknown) => () => (did.push(what), Promise.resolve(answer));
		(globalThis as { __TAURI__?: unknown }).__TAURI__ = {
			updater: { check: () => (did.push('check'), check(did)) },
			dialog: { ask: note('ask', false), message: note('message') },
			process: { relaunch: note('relaunch') }
		};
		vi.resetModules();
		const updates = await import('./updates');
		const heard: unknown[] = [];
		updates.onPublished((found) => heard.push(found));
		return { did, heard, updates, on: storage({ [updates.ON_LAUNCH_KEY]: 'true' }) };
	}

	it('asks nothing at launch unless the person turned the check on', async () => {
		const app = await opened(() => Promise.resolve(null));
		expect(app.updates.checksOnLaunch(storage())).toBe(false);
		expect(await app.updates.publishedAtLaunch(storage())).toBeNull();
		expect(await app.updates.publishedAtLaunch(storage({ [app.updates.ON_LAUNCH_KEY]: 'false' }))).toBeNull();
		expect(app.did).toEqual([]);
	});

	it('is up to date only when the updater answers that this is the version published', async () => {
		const app = await opened(() => Promise.resolve(null));
		expect(await app.updates.publishedAtLaunch(app.on)).toBe('current');
		expect(app.heard).toEqual(['current']);
	});

	it('finds a newer version, and does nothing about it', async () => {
		const app = await opened((did) => Promise.resolve({ version: '9.9.9', currentVersion: '9.9.8', download: () => Promise.resolve(), install: () => (did.push('install'), Promise.resolve()) }));
		expect(await app.updates.publishedAtLaunch(app.on)).toBe('newer');
		expect(app.did).toEqual(['check']);
		expect(app.heard).toEqual(['newer']);
	});

	it('finds a newer version that has no archive for this system', async () => {
		const app = await opened(() => Promise.reject(NO_ARCHIVE));
		expect(await app.updates.publishedAtLaunch(app.on)).toBe('newer');
	});

	it('marks nothing, and not up to date, when the check gets no answer', async () => {
		for (const failure of [new Error('error sending request'), 'network unreachable', new Error('timed out')]) {
			const app = await opened(() => Promise.reject(failure));
			expect(await app.updates.publishedAtLaunch(app.on)).toBeNull();
			expect(app.did).toEqual(['check']);
			expect(app.heard).toEqual([]);
		}
	});

	it('asks once, however often the rail is folded and opened', async () => {
		const app = await opened(() => Promise.resolve({ version: '9.9.9' }));
		expect([await app.updates.publishedAtLaunch(app.on), await app.updates.publishedAtLaunch(app.on)]).toEqual(['newer', 'newer']);
		expect(app.did).toEqual(['check']);
	});

	it('keeps the choice, asks when it is turned on, and not when it is turned off', async () => {
		const app = await opened(() => Promise.resolve(null));
		const kept = storage();
		expect(await app.updates.setChecksOnLaunch(false, kept)).toBeNull();
		expect(app.did).toEqual([]);
		expect(await app.updates.setChecksOnLaunch(true, kept)).toBe('current');
		expect(app.updates.checksOnLaunch(kept)).toBe(true);
		expect(app.did).toEqual(['check']);
		await app.updates.setChecksOnLaunch(false, kept);
		expect(app.updates.checksOnLaunch(kept)).toBe(false);
	});

	it('marks what Check for Updates finds as well', async () => {
		const current = await opened(() => Promise.resolve(null));
		await current.updates.checkForUpdates();
		expect(current.heard).toEqual(['current']);
		const newer = await opened(() => Promise.resolve({ version: '9.9.9', currentVersion: '9.9.8', download: () => Promise.resolve(), install: () => Promise.resolve() }));
		await newer.updates.checkForUpdates();
		expect(newer.heard).toEqual(['newer']);
		const silent = await opened(() => Promise.reject(new Error('error sending request')));
		await silent.updates.checkForUpdates();
		expect(silent.heard).toEqual([]);
	});

	it('marks nothing in a browser, which has no updater', async () => {
		vi.resetModules();
		const updates = await import('./updates');
		expect(await updates.publishedAtLaunch(storage({ [updates.ON_LAUNCH_KEY]: 'true' }))).toBeNull();
	});
});
