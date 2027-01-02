/**
 * When a test's setup is checked again, over the real client and codec against the mock control
 * service: the service judges a setup against the channel table it holds and the station, so a
 * check made before either changed is asked for again, for every test type.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer, type ControlServerOptions } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { ExplorerStore } from './explorer/explorerStore.svelte';
import { MimoState } from './mimo/mimoStore.svelte';
import { fitChannels } from './mimomixed/mmixSetup';
import { MimoMixedStore } from './mimomixed/mmixStore.svelte';
import { MimoShockStore } from './mimoshock/msStore.svelte';
import { MimoSineStore } from './mimosine/msineStore.svelte';
import { MimoTwrStore } from './mimotwr/mtwrStore.svelte';
import { MixedStore } from './mixed/mixedStore.svelte';
import { ModalTestStore } from './modal_test/modalTestStore.svelte';
import { ModelFinderStore } from './modelfinder/finderStore.svelte';
import { PlaybackStore } from './playback/playbackStore.svelte';
import { ASK_AGAIN_MS } from './recheck.svelte';
import { RecorderStore } from './recorder/recorderStore.svelte';
import { ShockStore } from './shock/shockStore.svelte';
import { SineStore } from './sine/sineStore.svelte';
import { SrsStore } from './srs/srsStore.svelte';
import { AcquireState } from './store.svelte';
import { TwrStore } from './twr/twrStore.svelte';

// In Node `svelte` is its server build, whose `untrack` tracks: an effect that writes what it read
// then runs for ever, as it does not in the shell.
vi.mock('svelte', async (original) => ({ ...(await original<object>()), untrack: ((await import('svelte/internal/client' as string)) as { untrack: unknown }).untrack }));

const until = async (cond: () => boolean, what: string, ms = 4000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error(`timed out waiting: ${what}`);
		await new Promise((r) => setTimeout(r, 5));
	}
};

const stops: (() => void)[] = [];
afterEach(() => {
	for (const stop of stops.splice(0)) stop();
});

/** A screen in control of the mock service, and each request it sent. */
async function screen(options: ControlServerOptions = {}) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 20, ...options }), 1) });
	const sent: { method: string; params: Record<string, unknown> }[] = [];
	const request = client.request.bind(client);
	client.request = ((method: string, params: Record<string, unknown> = {}, ...rest: []) => {
		sent.push({ method, params });
		return request(method, params, ...rest);
	}) as typeof client.request;
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	if (Number.isNaN(acq.setup.control.drive_ceiling_vrms)) acq.setup.control.drive_ceiling_vrms = 10;
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	return { client, acq, sent };
}

/** An input row beside the table's own, as the operator adds one. */
function withInput(acq: AcquireState, index: number) {
	const of = acq.rows.find((r) => r.role !== 'drive')!;
	return [...acq.rows, { ...of, abort: { ...of.abort }, index, description: `Input ${index}`, role: 'monitor' as const, physical: null }];
}

const quiet = { local: null, checkDelayMs: 0 };

describe('the check of a setup follows the channel table and the station', () => {
	it('drops the errors of the old table once the table that cures them is applied, with no setting edited', async () => {
		const { acq } = await screen();
		const recorder = new RecorderStore(acq, quiet);
		stops.push(recorder.watch());
		await recorder.sync();
		// The level trigger reads a row the service's table does not have yet.
		Object.assign(recorder.setup.trigger, { mode: 'level', row: 6, level: 0.1, slope: 'rising', hysteresis: null, pre_s: 0.5, record_s: 1, count: 1, holdoff_s: 0 });
		await until(() => recorder.counts.trigger.errors === 1, 'the missing row is an error');
		expect(recorder.actions.apply.enabled).toBe(false);
		acq.rows = withInput(acq, 6);
		expect(await acq.applyTable()).toBe(true);
		await until(() => recorder.counts.trigger.errors === 0 && recorder.derived !== null, 'the error to go');
		expect(recorder.derived?.rows).toContain(6);
		expect(recorder.actions.apply.enabled).toBe(true);
	});

	const stores = {
		'explorer.configure': (a: AcquireState) => new ExplorerStore(a, quiet),
		// The mock service has no MIMO Random, so its reference is never built: the draft is given.
		'mimo_random.setup': (a: AcquireState) => Object.defineProperties(new MimoState(a, quiet), { wire: { value: {} }, key: { value: 'draft' } }),
		'mimo_mixed.configure': (a: AcquireState) => {
			const mm = new MimoMixedStore(a, quiet);
			fitChannels(mm.setup, a.rows);
			for (const d of mm.setup.drives) Object.assign(d, { ceiling_vrms: 2, peak_v: 4 });
			return mm;
		},
		'mimo_shock.configure': (a: AcquireState) => new MimoShockStore(a, quiet),
		'mimo_sine.configure': (a: AcquireState) => new MimoSineStore(a, quiet),
		'mimo_twr.configure': (a: AcquireState) => new MimoTwrStore(a, quiet),
		'mixed.configure': (a: AcquireState) => new MixedStore(a, quiet),
		'modal_test.configure': (a: AcquireState) => new ModalTestStore(a, quiet),
		// Its reference comes made, as above.
		'model_finder.configure': (a: AcquireState) => {
			const mf = new ModelFinderStore(a, { ...quiet, mimoReference: () => ({ kind: 'inline', freqs_hz: [20, 40], n: 1, re: [0.001, 0.001], im: [0, 0] }) });
			mf.setup.tests[0].source = 'held';
			mf.takeMimoReference(0);
			return mf;
		},
		'playback.configure': (a: AcquireState) => new PlaybackStore(a, quiet),
		'random.configure': (a: AcquireState) => a,
		'recorder.configure': (a: AcquireState) => new RecorderStore(a, quiet),
		'shock.configure': (a: AcquireState) => new ShockStore(a, quiet),
		'sine.configure': (a: AcquireState) => new SineStore(a, quiet),
		'srs.configure': (a: AcquireState) => new SrsStore(a, quiet),
		'twr.configure': (a: AcquireState) => new TwrStore(a, quiet)
	};

	it.each(Object.entries(stores))('asks for %s again when the table or the station changes', async (method, make) => {
		const { acq, sent } = await screen({ dt9837Emulator: true });
		const store = make(acq);
		// A draft with a field missing is not sent; which fields each test type needs is its own test's.
		if (store !== acq) Object.defineProperty(store, 'local', { value: {} });
		stops.push(store.watch());
		await store.sync();
		const asked = () => sent.filter((s) => s.method === method && s.params.dry_run === true).length;
		/** Until the store has asked for all it is going to. */
		const settled = async () => {
			await until(() => asked() > 0, 'the first check');
			for (let n = -1; n !== asked(); ) {
				n = asked();
				await new Promise((r) => setTimeout(r, 60));
			}
			return asked();
		};
		let n = await settled();
		acq.rows = acq.rows.map((r) => (r.role === 'drive' ? r : { ...r, range_max: r.range_max / 2 }));
		expect(await acq.applyTable()).toBe(true);
		await until(() => asked() > n, 'a check against the new table');
		n = await settled();
		acq.chooseStation('dt9837');
		expect(await acq.useStation()).toBe(true);
		await until(() => asked() > n, 'a check against the new station');
	});

	it.each(Object.entries(stores))('asks for %s again when the service gave no answer', async (method, make) => {
		const { client, acq } = await screen();
		// The first checks are lost, as when the service is too busy to answer in time.
		let asked = 0;
		let busy = true;
		let asking: unknown = null;
		const request = client.request.bind(client);
		client.request = ((m: string, params: Record<string, unknown> = {}, ...rest: []) => {
			if (m !== method || params.dry_run !== true) return request(m, params, ...rest);
			asked++;
			// The screen's own first check may have been answered before the service was busy. An
			// older answer is not taken once this one is asked for.
			if (busy && acq === asking) Object.assign(acq, { checkedKey: null });
			return busy ? new Promise((_, no) => setTimeout(() => no(new Error('no response')), 20)) : request(m, params, ...rest);
		}) as typeof client.request;
		const store = (asking = make(acq));
		if (store !== acq) Object.defineProperty(store, 'local', { value: {} });
		stops.push(store.watch());
		await until(() => asked > 0, 'the first check');
		for (let n = 0; n !== asked || store.checking; ) {
			n = asked;
			await new Promise((r) => setTimeout(r, 100));
		}
		// Nothing is edited and nothing else changes from here.
		busy = false;
		const lost = asked;
		// A second check lost before this makes the wait twice as long.
		await until(() => asked > lost, 'the check asked for again', 2 * ASK_AGAIN_MS + 8000);
	}, 20_000);
});
