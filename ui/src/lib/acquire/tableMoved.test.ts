/**
 * A channel table changed after a setup was applied, in every test type: the service does not judge
 * the held setup again, so the screen asks for it to be applied again before a run.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { AcquireState } from './store.svelte';
import { ExplorerStore } from './explorer/explorerStore.svelte';
import { MimoState } from './mimo/mimoStore.svelte';
import { MimoMixedStore } from './mimomixed/mmixStore.svelte';
import { MimoShockStore } from './mimoshock/msStore.svelte';
import { MimoSineStore } from './mimosine/msineStore.svelte';
import { MimoTwrStore } from './mimotwr/mtwrStore.svelte';
import { MixedStore } from './mixed/mixedStore.svelte';
import { ModalTestStore } from './modal_test/modalTestStore.svelte';
import { ModelFinderStore } from './modelfinder/finderStore.svelte';
import { PlaybackStore } from './playback/playbackStore.svelte';
import { RecorderStore } from './recorder/recorderStore.svelte';
import { ShockStore } from './shock/shockStore.svelte';
import { SineStore } from './sine/sineStore.svelte';
import { SrsStore } from './srs/srsStore.svelte';
import { TwrStore } from './twr/twrStore.svelte';

function memoryStorage(): Storage {
	const kept = new Map<string, string>();
	return {
		get length() {
			return kept.size;
		},
		clear: () => kept.clear(),
		getItem: (k) => kept.get(k) ?? null,
		key: (i) => [...kept.keys()][i] ?? null,
		removeItem: (k) => void kept.delete(k),
		setItem: (k, v) => void kept.set(k, v)
	};
}

async function station(local: Storage | null = null, server = createControlServer({ speed: 10 })) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
	const acq = new AcquireState(client, { session: null, local, checkDelayMs: 0 });
	if (Number.isNaN(acq.setup.control.drive_ceiling_vrms)) acq.setup.control.drive_ceiling_vrms = 10;
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	return { acq, client, server };
}

async function newTable(acq: AcquireState) {
	acq.rows[0].sensitivity_mv_per_eu = 10.2;
	expect(await acq.applyTable()).toBe(true);
}

describe('a channel table changed after the setup was applied', () => {
	it.each([ExplorerStore, MimoState, MimoMixedStore, MimoShockStore, MimoSineStore, MimoTwrStore, MixedStore, ModalTestStore, ModelFinderStore, PlaybackStore, RecorderStore, ShockStore, SineStore, SrsStore, TwrStore])('leaves the setup to be applied again: %o', async (Store) => {
		const { acq, client } = await station();
		const store = new Store(acq, { local: null, checkDelayMs: 100_000 });
		// a run configured by this screen, as its Apply Setup leaves it
		const s = store as unknown as { status: unknown; key: string; setHeld(h: { runId: string; key: string }): void };
		s.status = { state: 'configured', run_id: 'r1', phase: 'idle' };
		s.setHeld({ runId: 'r1', key: s.key });
		expect(store.setupStatus).toBe('applied');
		await newTable(acq);
		expect(store.setupStatus).toBe('changed');
		client.close();
	});

	it('holds Start in Random until the setup is applied again, and says so after a reload', async () => {
		const local = memoryStorage();
		const a = await station(local);
		expect(await a.acq.apply()).toBe(true);
		expect(a.acq.actions.start.enabled).toBe(true);
		await newTable(a.acq);
		expect(a.acq.setupStatus).toBe('changed');
		expect(a.acq.actions.start).toMatchObject({ enabled: false, reason: 'The setup changed since it was applied. Apply it first.' });
		expect(a.acq.actions.apply.enabled).toBe(true);
		a.client.close();

		// the service reads the setup back without a word of the table
		const b = await station(local, a.server);
		await expect.poll(() => b.acq.held?.runId).toBeTruthy();
		expect(b.acq.setupStatus).toBe('changed');
		expect(await b.acq.apply()).toBe(true);
		await expect.poll(() => b.acq.setupStatus).toBe('applied');
		expect(b.acq.actions.start.enabled).toBe(true);
		b.client.close();
	});
});
