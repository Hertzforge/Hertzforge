/**
 * New Run on every test type's store: the new run holds the configuration the last one had, so the
 * draft reads as the service's only where it was the service's before. The new run id reaches the
 * store before the reply is read, so each store has to look at its setup before it asks.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { AcquireState } from './store.svelte';
import { ExplorerStore } from './explorer/explorerStore.svelte';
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

const STORES = { ExplorerStore, MimoMixedStore, MimoShockStore, MimoSineStore, MimoTwrStore, MixedStore, ModalTestStore, ModelFinderStore, PlaybackStore, RecorderStore, ShockStore, SineStore, SrsStore, TwrStore };

/** What the test reaches into: the run the service holds and what the store recorded of its setup. */
interface Inside {
	key: string;
	held: { runId: string | null; key: string } | null;
	setupStatus: string;
	setHeld(h: { runId: string | null; key: string }): void;
	onStatus(s: unknown): void;
	act(verb: string, method: string): Promise<unknown>;
	reset(): Promise<boolean>;
}

const run = (run_id: string, state: string) => ({ run_id, state, phase: state, mode: 'live', clock: { started_unix: null } });

/** A store whose last run has finished, holding `key` (its own draft's by default) as that run's setup. */
async function finished(Store: (typeof STORES)[keyof typeof STORES], key?: string, runId = 'run-1') {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	const s = new (Store as unknown as new (a: AcquireState, o: object) => Inside)(acq, { local: null, checkDelayMs: 0 });
	s.onStatus(run('run-1', 'finished'));
	s.setHeld({ runId, key: key ?? s.key });
	s.act = async () => run('run-2', 'configured');
	return s;
}

describe.each(Object.entries(STORES))('New Run on %s', (_name, Store) => {
	it('carries an applied draft over to the new run', async () => {
		const s = await finished(Store);
		expect(s.setupStatus).toBe('applied');
		expect(await s.reset()).toBe(true);
		expect(s.held?.runId).toBe('run-2');
		expect(s.setupStatus).toBe('applied');
	});

	it('does not take a changed draft for the one the service holds', async () => {
		const s = await finished(Store, '{"another":"setup"}');
		expect(s.setupStatus).toBe('changed');
		expect(await s.reset()).toBe(true);
		expect(s.setupStatus).not.toBe('applied');
	});

	it("does not take another run's setup for the one the service holds", async () => {
		const s = await finished(Store, undefined, 'run-0');
		expect(s.setupStatus).toBe('unread');
		expect(await s.reset()).toBe(true);
		expect(s.setupStatus).not.toBe('applied');
	});
});

describe('New Run on Random', () => {
	/** Random's own store, its finished run's setup held under `runId`. */
	async function random(key: 'draft' | 'another', runId = 'run-1') {
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
		const s = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 }) as unknown as Inside & { onState(x: unknown): void; setupKey: string };
		s.onState(run('run-1', 'finished'));
		s.setHeld({ runId, key: key === 'draft' ? s.setupKey : '{"another":"setup"}' });
		s.act = async () => run('run-2', 'configured');
		return s;
	}

	it('carries over what the service held for this run, and nothing of another run', async () => {
		const same = await random('draft');
		expect([same.setupStatus, await same.reset(), same.setupStatus]).toEqual(['applied', true, 'applied']);
		const changed = await random('another');
		expect([changed.setupStatus, await changed.reset(), changed.setupStatus]).toEqual(['changed', true, 'changed']);
		const other = await random('draft', 'run-0');
		expect([other.setupStatus, await other.reset(), other.setupStatus]).toEqual(['unread', true, 'unread']);
	});
});
