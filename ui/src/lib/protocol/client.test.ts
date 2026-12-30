import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ARM_REQUEST_TIMEOUT_MS, RequestError, ServiceClient, WORKING_INTERVALS, WORKING_TOPIC, requestTimeoutFor, type SocketLike } from './client.svelte';
import { createAnalysisServer } from './mock/analysis';
import { createControlServer } from './mock/control';
import { MockError, MockSocket, mockSocketFactory, type MockServer } from './mock/socket';
import type { Catalog, DisplayEvent, SpectrumView } from './types';

const until = async (cond: () => boolean, ms = 3000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error('timed out waiting');
		await new Promise((r) => setTimeout(r, 5));
	}
};

function analysisClient() {
	return new ServiceClient({ service: 'analysis', url: 'ws://mock/', socketFactory: mockSocketFactory(createAnalysisServer(), 1) });
}

describe('ServiceClient over the mock transport', () => {
	it('connects, checks hello and answers requests by id', async () => {
		const c = analysisClient();
		c.connect();
		await c.whenOpen();
		expect(c.status).toBe('open');
		expect(c.hello?.protocol).toBe('sds/1');
		const [catalog, again] = await Promise.all([c.request<Catalog>('catalog.list'), c.request<Catalog>('catalog.list')]);
		expect(Array.isArray(catalog.operations)).toBe(true);
		expect(again).toEqual(catalog);
		c.close();
	});

	it('carries typed arrays through binary frames', async () => {
		const server: MockServer = {
			hello: { type: 'hello', protocol: 'sds/1', service: 'analysis', version: 't' },
			methods: { arrays: () => ({ x: new Float64Array([1, 2, 3]), n: new Int32Array([4, 5]) }) }
		};
		const c = new ServiceClient({ service: 'analysis', url: 'ws://t/', socketFactory: mockSocketFactory(server, 1) });
		c.connect();
		const res = await c.request<{ x: Float64Array; n: Int32Array }>('arrays');
		expect(res.x).toBeInstanceOf(Float64Array);
		expect(Array.from(res.x)).toEqual([1, 2, 3]);
		expect(res.n).toBeInstanceOf(Int32Array);
		c.close();
	});

	it('turns error responses into RequestError with the protocol code', async () => {
		const server: MockServer = {
			hello: { type: 'hello', protocol: 'sds/1', service: 'analysis', version: 't' },
			methods: {
				refuse: () => {
					throw new MockError('bad_request', 'The abort limit is inside the tolerance.');
				}
			}
		};
		const c = new ServiceClient({ service: 'analysis', url: 'ws://t/', socketFactory: mockSocketFactory(server, 1) });
		c.connect();
		await expect(c.request('no.such.method')).rejects.toMatchObject({ code: 'unknown_method' });
		const err = await c.request('refuse').catch((e) => e);
		expect(err).toBeInstanceOf(RequestError);
		expect(err.code).toBe('bad_request');
		expect(err.message).toMatch(/abort limit/);
		c.close();
	});

	it('times out a request that gets no response', async () => {
		const server: MockServer = {
			hello: { type: 'hello', protocol: 'sds/1', service: 'analysis', version: 't' },
			methods: { 'slow.op': () => new Promise(() => {}) }
		};
		const c = new ServiceClient({ service: 'analysis', url: 'ws://t/', socketFactory: mockSocketFactory(server, 1) });
		c.connect();
		await c.whenOpen();
		await expect(c.request('slow.op', {}, { timeoutMs: 40 })).rejects.toMatchObject({ code: 'timeout' });
		c.close();
	});

	// The analysis service names every request it has not yet answered every `working_s` (hello),
	// wherever it waits: behind the project's lock, on the reader thread, on a worker. The shell's
	// wait on a request is its silence, not its length: a show of a large model's modes that takes
	// longer than the timeout is answered, and a service that stops naming it is given up on.
	// RED-MUTATION: start a wait again on a report that does not name the request, or not at all,
	// or give a reporting service's request the timeout as a whole, and a case below ends wrong.
	describe('a service that names the requests it is still working on', () => {
		/** A socket to a service whose hello says it reports every `workingS`, the test sending its frames. */
		function reporting(workingS: number | undefined) {
			const sent: { id: number; method: string }[] = [];
			const socket: SocketLike & { from: (message: Record<string, unknown>) => void } = {
				binaryType: 'arraybuffer',
				readyState: 1,
				send(data) {
					const message = JSON.parse(data as string);
					sent.push({ id: message.id, method: message.method });
				},
				close() {},
				onopen: null,
				onmessage: null,
				onclose: null,
				onerror: null,
				from(message) {
					this.onmessage?.({ data: JSON.stringify(message) });
				}
			};
			const hello: Record<string, unknown> = { type: 'hello', protocol: 'sds/1', service: 'analysis', version: 't' };
			if (workingS !== undefined) hello.working_s = workingS;
			const c = new ServiceClient({ service: 'analysis', url: 'ws://t/', socketFactory: () => socket, requestTimeoutMs: 60 });
			c.connect();
			socket.onopen?.({});
			socket.from(hello);
			let seq = 0;
			const working = (ids: number[]) => socket.from({ type: 'event', topic: WORKING_TOPIC, seq: seq++, data: { ids } });
			const answer = (id: number, result: Record<string, unknown>) => socket.from({ type: 'response', id, result });
			return { c, sent, working, answer };
		}
		// on the tests' own clock, so a pause of the machine is no silence of the service
		beforeEach(() => void vi.useFakeTimers());
		afterEach(() => void vi.useRealTimers());
		const sleep = (ms: number) => vi.advanceTimersByTimeAsync(ms);

		it('answers a request that takes many timeouts while it is named, and gives up on one that is not', async () => {
			const { c, sent, working, answer } = reporting(0.01);
			const slow = c.request('project.show', {});
			let otherEnded = false;
			const other = c.request('project.children', {}).catch((e) => {
				otherEnded = true;
				return e;
			});
			const [show, children] = sent;
			// 400 ms of work, against 60 ms of silence allowed, named every 20 ms
			for (let t = 0; t < 20; t++) {
				await sleep(20);
				working([show.id]);
			}
			expect(otherEnded, 'a request no report names is given up on while the other is still named').toBe(true);
			answer(show.id, { views: ['drawn'] });
			expect(await slow).toEqual({ views: ['drawn'] });
			const err = await other;
			expect(children.method).toBe('project.children');
			expect(err).toBeInstanceOf(RequestError);
			expect(err.code).toBe('timeout');
		});

		it('says the service went silent when the reports stop, at the end of the timeout', async () => {
			const { c, sent, working } = reporting(0.01);
			let ended: RequestError | null = null;
			void c.request('project.actions', {}).catch((e) => (ended = e));
			for (let t = 0; t < 5; t++) {
				await sleep(20);
				working([sent[0].id]);
			}
			await sleep(59);
			expect(ended).toBeNull();
			await sleep(1);
			expect(ended).toMatchObject({ code: 'timeout', message: 'The analysis service went silent: no word of project.actions for 0 s.' });
		});

		it('gives at least a few report intervals of silence, whatever the timeout asked', async () => {
			const { c, sent, working, answer } = reporting(0.05);
			// 60 ms timeout, but reports every 50 ms: one late report is not silence
			const asked = c.request('project.show', {}, { timeoutMs: 20 });
			await sleep(100);
			working([sent[0].id]);
			await sleep(100);
			answer(sent[0].id, { views: [] });
			expect(await asked).toEqual({ views: [] });
			expect(WORKING_INTERVALS).toBeGreaterThanOrEqual(2);
		});

		it('gives a request to a service that sends no reports the timeout as a whole, as the control service is', async () => {
			const { c, sent, working } = reporting(undefined);
			const asked = c.request('random.status', {}).catch((e) => e);
			for (let t = 0; t < 6; t++) {
				await sleep(20);
				working([sent[0].id]);
			}
			const err = await asked;
			expect(err.code).toBe('timeout');
			expect(err.message).toBe('random.status got no response within 0 s.');
		});
	});

	// A request that arms the station waits for the station's arm, which on hardware settles
	// every IEPE input first. RED-MUTATION: give `.arm` and `.start` the ordinary timeout and a
	// 15 s settle refusal reads as "no response within 10 s".
	it('gives the requests that arm the station a minute, and every other request its own default', () => {
		for (const m of ['random.arm', 'random.start', 'explorer.start', 'mimo_random.start', 'shock.arm', 'mimo_mixed.start']) {
			expect(requestTimeoutFor(m, 10_000), m).toBe(ARM_REQUEST_TIMEOUT_MS);
		}
		for (const m of ['random.stop', 'random.level', 'channels.get', 'explorer.steer', 'random.start_over', 'started']) {
			expect(requestTimeoutFor(m, 10_000), m).toBe(10_000);
		}
		expect(ARM_REQUEST_TIMEOUT_MS).toBeGreaterThanOrEqual(30_000);
		expect(requestTimeoutFor('random.start', 90_000)).toBe(90_000);
	});

	it('refuses a service that speaks another protocol', async () => {
		const server: MockServer = { hello: { type: 'hello', protocol: 'sds/2', service: 'analysis', version: 'x' }, methods: {} };
		const c = new ServiceClient({ service: 'analysis', url: 'ws://t/', socketFactory: mockSocketFactory(server, 1) });
		c.connect();
		await until(() => c.status === 'incompatible');
		expect(c.detail).toMatch(/sds\/2/);
		expect(c.hello).toBeNull();
		c.close();
	});

	it('opens on a hello with an interface version, and on one without', async () => {
		for (const hello of [
			{ type: 'hello', protocol: 'sds/1', service: 'analysis', version: 'x', interface: '1.1' },
			{ type: 'hello', protocol: 'sds/1', service: 'analysis', version: 'x', interface: '2.7', later: true },
			{ type: 'hello', protocol: 'sds/1', service: 'analysis', version: 'x' }
		] as const) {
			const server = { hello, methods: {} } as unknown as MockServer;
			const c = new ServiceClient({ service: 'analysis', url: 'ws://t/', socketFactory: mockSocketFactory(server, 1) });
			c.connect();
			await c.whenOpen();
			expect(c.status).toBe('open');
			expect(c.hello?.interface).toBe('interface' in hello ? hello.interface : undefined);
			c.close();
		}
	});

	it('reconnects with backoff after the connection drops', async () => {
		const sockets: SocketLike[] = [];
		const server = createAnalysisServer();
		const c = new ServiceClient({
			service: 'analysis',
			url: 'ws://t/',
			backoffInitialMs: 20,
			socketFactory: (url) => {
				const s = new MockSocket(url, server, 1);
				sockets.push(s);
				return s;
			}
		});
		c.connect();
		await c.whenOpen();
		sockets[0].onclose?.({ code: 1006 }); // the network drops
		expect(c.status).toBe('retrying');
		await until(() => c.status === 'open');
		expect(sockets.length).toBe(2);
		expect(Array.isArray((await c.request<Catalog>('catalog.list')).operations)).toBe(true);
		c.close();
		expect(c.status).toBe('offline');
	});

	it('fails pending requests when the connection drops', async () => {
		const sockets: SocketLike[] = [];
		const server: MockServer = {
			hello: { type: 'hello', protocol: 'sds/1', service: 'analysis', version: 't' },
			methods: { wait: () => new Promise(() => {}), bad: () => Promise.reject(new MockError('refused', 'No.')) }
		};
		const c = new ServiceClient({
			service: 'analysis',
			url: 'ws://t/',
			socketFactory: (url) => {
				const s = new MockSocket(url, server, 1);
				sockets.push(s);
				return s;
			}
		});
		c.connect();
		await c.whenOpen();
		await expect(c.request('bad')).rejects.toMatchObject({ code: 'refused' });
		const pending = c.request('wait');
		sockets[0].onclose?.({ code: 1006 });
		await expect(pending).rejects.toMatchObject({ code: 'disconnected' });
		c.close();
	});
});

describe('mock control service events', () => {
	it('streams random.display marked SIM while running, then stops on request', async () => {
		const c = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
		const events: DisplayEvent[] = [];
		c.on('random.display', (d) => events.push(d as unknown as DisplayEvent));
		c.connect();
		const { profiles } = await c.request<{ profiles: { id: string }[] }>('sim.profiles');
		expect(profiles.map((p) => p.id)).toContain('qual');
		const { run_id } = await c.request<{ run_id: string }>('sim.start', { profile: 'qual', level_db: 0, speed: 0 });
		await expect(c.request('sim.start', { profile: 'qual', level_db: 0, speed: 1 })).rejects.toMatchObject({ code: 'refused' });
		await until(() => events.length >= 2, 2000);
		expect(events.every((e) => e.source === 'SIM' && e.run_id === run_id && e.state === 'running')).toBe(true);
		const spectrum = events[0].views.find((v) => v.view === 'spectrum') as SpectrumView;
		expect(spectrum.series.map((s) => s.role)).toEqual(['measured', 'reference', 'tolerance', 'tolerance', 'abort', 'abort']);
		expect(await c.request('sim.stop')).toEqual({ state: 'stopped' });
		await until(() => events.at(-1)?.state === 'stopped');
		expect(await c.request('sim.state')).toEqual({ state: 'stopped', run_id });
		c.close();
	});
});

describe('a client nobody looks at', () => {
	it('does not ask again for a service that does not answer until it is looked at', () => {
		vi.useFakeTimers();
		try {
			let made = 0;
			const c = new ServiceClient({
				service: 'control',
				url: 'ws://t/',
				socketFactory: () => {
					made++;
					throw new Error('refused');
				}
			});
			c.connect();
			c.rest(true);
			vi.advanceTimersByTime(60_000);
			expect(made).toBe(1);
			c.rest(false);
			expect(made).toBe(2);
			vi.advanceTimersByTime(60_000);
			expect(made).toBeGreaterThan(4);
			c.close();
		} finally {
			vi.useRealTimers();
		}
	});
});
