/**
 * What a run keeps of the specification it was set up from is how that stood when the setup was
 * sent: every test asks before it sends, and a service that does not answer holds no run up.
 */
import { describe, expect, it, vi } from 'vitest';
import { AppState } from '$lib/app/state.svelte';
import { readConfig } from '$lib/app/config';
import { MODULE_TITLES, type SetupModule, type SetupOrigin } from './setupFile';
import { SEED_MODULES } from './seed';
import { hostFor } from './setupHosts';
import { setupFilesOf } from './setupFilesOf';

const NAME = 'Setup seeded from "Ascent", revision A';
const origin = { kind: 'seed', object: 'Ascent', checksum: 'ab', standing: { state: 'issued', words: `${NAME}, as issued.` } } as SetupOrigin;

function shell(answer: (method: string) => Promise<unknown>) {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1/&control=ws://127.0.0.1:1/'));
	Object.defineProperty(app.analysis, 'isOpen', { value: true });
	app.project.summary = { objects: [] } as never;
	app.analysis.request = answer as never;
	return app;
}

describe('a setup as it is sent', () => {
	it.each(SEED_MODULES)('says how its specification stands then: %s', async (module: SetupModule) => {
		const words = `${NAME}, which is superseded by revision B.`;
		const app = shell(async () => ({ origin: { ...origin, standing: { state: 'superseded', words } } }));
		const files = setupFilesOf(app, module);
		files.host.keepOrigin(origin);
		files.origin.set(origin, files.host.key());
		const sent: unknown[] = [];
		const store = hostFor(app, module).store as unknown as { act: unknown; actions: unknown; apply(): Promise<boolean> };
		Object.defineProperty(store, 'actions', { value: { apply: { enabled: true } } });
		if (module === 'mimo_random') Object.defineProperty(store, 'wire', { get: () => ({ notes: app.acquire.origins.mimo_random?.standing?.words }) });
		store.act = async (_verb: string, _method: string, params: { config?: { notes: string }; setup?: { notes: string } }) => (sent.push((params.config ?? params.setup)?.notes), null);
		await store.apply();
		expect(sent, MODULE_TITLES[module]).toEqual([expect.stringContaining(words)]);
		expect(files.origin.edited).toBe(false);
	});

	it('is sent again for a model loaded after a run, when Apply Setup is off: Random', async () => {
		const words = `${NAME}, which is superseded by revision B.`;
		const app = shell(async () => ({ origin: { ...origin, standing: { state: 'superseded', words } } }));
		const files = setupFilesOf(app, 'random');
		files.host.keepOrigin(origin);
		files.origin.set(origin, files.host.key());
		const store = app.acquire;
		store.session = { role: 'controller' } as never;
		Object.defineProperty(store, 'actions', { value: { apply: { enabled: false, reason: 'The service already holds this setup.' } } });
		Object.defineProperty(store, 'setupErrorCount', { value: 0 });
		const sent: unknown[] = [];
		(store as unknown as { act: unknown }).act = async (_verb: string, method: string, params: { config: { notes: string } }) => (sent.push([method, params.config.notes]), null);
		await store.model.host.applyForModel();
		expect(sent).toEqual([['random.configure', expect.stringContaining(words)]]);
	});

	it('goes as it last stood when the project does not answer', async () => {
		vi.useFakeTimers();
		try {
			const app = shell(() => new Promise(() => {}));
			const files = setupFilesOf(app, 'twr');
			files.origin.set(origin, files.host.key());
			const waited = app.acquire.standNow!('twr');
			await vi.advanceTimersByTimeAsync(5000);
			await waited;
			expect(files.origin.origin).toEqual(origin);
		} finally {
			vi.useRealTimers();
		}
	});
});
