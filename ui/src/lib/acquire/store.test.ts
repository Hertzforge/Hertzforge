/**
 * The Acquire & Control store against the mock control service, through the real client and
 * codec: control of the service, the station, the channel table, the setup and the run.
 */
import { flowNoteOf } from './setupFlow';
import { afterAll, beforeAll, describe, expect, it, onTestFinished } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer, type ControlServerOptions } from '$lib/protocol/mock/control';
import { mockSocketFactory, type MockConnection, type MockServer } from '$lib/protocol/mock/socket';
import { defaultSetup, type SetupDraft } from './setup';
import { AcquireState } from './store.svelte';
import { SEAT_OFF, agentControlsShown } from '$lib/agent/seat';
import { agentsShown } from '$lib/agent/shown.svelte';

const until = async (cond: () => boolean, ms = 8000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error('timed out waiting');
		await new Promise((r) => setTimeout(r, 5));
	}
};

/** sessionStorage stand-in, so the lease survives a reconnect as it does in a tab. */
function memoryStorage(): Storage {
	const m = new Map<string, string>();
	return {
		get length() {
			return m.size;
		},
		clear: () => m.clear(),
		getItem: (k) => m.get(k) ?? null,
		key: (i) => [...m.keys()][i] ?? null,
		removeItem: (k) => void m.delete(k),
		setItem: (k, v) => void m.set(k, v)
	};
}

/** A short schedule so a run gets through its phases in a second or two at the mock's speed. */
function quick(d: SetupDraft = defaultSetup()): SetupDraft {
	d.control.drive_ceiling_vrms = 10;
	d.acquisition = { fs_hz: 8192, n_pts: 1024, n_avg: 2 };
	d.schedule = {
		mode: 'auto',
		levels: [
			{ db: -6, dwell_s: 1 },
			{ db: 0, dwell_s: 0 }
		],
		full_level_s: 2
	};
	return d;
}

async function screen(server: MockServer, name = 'Shell on bench-pc', session: Storage | null = null, local: Storage | null = null) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
	const acq = new AcquireState(client, { name, session, local, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	if (Number.isNaN(acq.setup.control.drive_ceiling_vrms)) acq.setup.control.drive_ceiling_vrms = 10;
	return { client, acq };
}

/** Every method a client sends, in order, from the moment this is called. */
function methodsSent(client: ServiceClient): string[] {
	const sent: string[] = [];
	const request = client.request.bind(client);
	client.request = ((method: string, params?: Record<string, unknown>, options?: { timeoutMs?: number }) => {
		sent.push(method);
		return request(method, params, options);
	}) as typeof client.request;
	return sent;
}

/** The server side of each connection, as the mock attaches it. */
function connections(server: MockServer): MockConnection[] {
	const conns: MockConnection[] = [];
	const attach = server.attach?.bind(server);
	server.attach = (c) => {
		conns.push(c);
		attach?.(c);
	};
	return conns;
}

async function controller(options: ControlServerOptions = {}) {
	const server = createControlServer({ speed: 10, ...options });
	const s = await screen(server);
	expect(await s.acq.claim()).toBe(true);
	s.acq.setup = quick();
	return { server, ...s };
}

describe('control of the service', () => {
	it('starts as an observer, takes control, and a second screen is refused by name', async () => {
		const server = createControlServer({ speed: 10 });
		const a = await screen(server, 'Shell on bench-pc');
		expect(a.acq.role).toBe('observer');
		expect(a.acq.actions.apply.reason).toBe('Take control to apply the setup.');

		expect(await a.acq.claim()).toBe(true);
		expect(a.acq.role).toBe('controller');
		expect(a.acq.lease).toMatch(/^L-/);

		const b = await screen(server, 'Shell on laptop');
		expect(await b.acq.claim()).toBe(false);
		expect(b.acq.refusal?.reason).toBe('controller_held');
		expect(b.acq.refusal?.title).toBe('Another Screen Has Control');
		expect(b.acq.refusal?.facts).toContain('Held by Shell on bench-pc');
		await until(() => b.acq.session?.controller?.name === 'Shell on bench-pc');

		// An observer's verb is refused by reason, and the store says which.
		b.acq.setup = quick();
		expect(await b.acq.apply()).toBe(false);
		expect(b.acq.refusal?.reason).toBe('not_controller');
		expect(b.acq.refusal?.title).toBe('This Screen Is Observing');

		await a.acq.release();
		expect(a.acq.role).toBe('observer');
		expect(a.acq.lease).toBeNull();
		expect(await b.acq.claim()).toBe(true);
		a.client.close();
		b.client.close();
	});

	it('learns its own role from the seat event, without asking again', async () => {
		const server = createControlServer({ speed: 10 });
		const a = await screen(server, 'Shell on bench-pc');
		const b = await screen(server, 'Shell on laptop');
		const sentA = methodsSent(a.client);
		const sentB = methodsSent(b.client);
		expect(await a.acq.claim()).toBe(true);
		await until(() => b.acq.session?.controller?.name === 'Shell on bench-pc');
		expect(b.acq.role).toBe('observer');

		await a.acq.release();
		await until(() => b.acq.session?.controller === null);
		expect(await b.acq.claim()).toBe(true);
		await until(() => a.acq.session?.controller?.name === 'Shell on laptop');
		expect(a.acq.role).toBe('observer');
		expect(b.acq.role).toBe('controller');
		expect(a.acq.actions.apply.reason).toBe('Take control to apply the setup.');
		expect(sentA.filter((m) => m === 'session.state')).toEqual([]);
		expect(sentB.filter((m) => m === 'session.state')).toEqual([]);
		a.client.close();
		b.client.close();
	});

	it('asks before a reloaded page takes a series under way back, and a page that only lost its connection does not', async () => {
		const server = createControlServer({ speed: 10 });
		const session = memoryStorage();
		const page = async (state: string) => {
			const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
			const request = client.request.bind(client);
			client.request = ((method: string, ...rest: [never]) => (method === 'series.status' ? Promise.resolve({ state }) : request(method, ...rest))) as typeof client.request;
			const acq = new AcquireState(client, { name: 'Shell on bench-pc', session, local: null, checkDelayMs: 0 });
			client.connect();
			await client.whenOpen();
			await acq.sync();
			return acq;
		};
		const before = await page('running');
		expect(await before.claim()).toBe(true);
		for (const state of ['running', 'waiting_for_signature', 'stopped']) {
			const copy = await page(state);
			expect([copy.asksBack, copy.role]).toEqual([true, 'observer']);
			expect(before.role).toBe('controller');
		}
		const back = await page('running');
		expect(await back.claim()).toBe(true);
		expect([back.asksBack, back.role]).toEqual([false, 'controller']);
		// The same page, its connection come back: nobody has to say so again.
		back.session = { ...back.session!, role: 'observer' };
		await back.sync();
		expect([back.asksBack, back.role]).toEqual([false, 'controller']);
		// No series under way: as before.
		const other = await page('none');
		expect([other.asksBack, other.role]).toEqual([false, 'controller']);
	});

	it('resumes control with its lease after the connection drops, mid-run', async () => {
		const server = createControlServer({ speed: 10, timeoutS: 5 });
		const storage = memoryStorage();
		const s = await screen(server, 'Shell on bench-pc', storage);
		await s.acq.claim();
		const lease = s.acq.lease;
		s.acq.setup = quick();
		expect(await s.acq.apply()).toBe(true);
		expect(await s.acq.start()).toBe(true);

		// The connection goes; the run continues and the seat is kept, absent, for the timeout.
		s.client.close();
		const again = await screen(server, 'Shell on bench-pc', storage);
		expect(again.acq.role).toBe('controller');
		expect(again.acq.lease).toBe(lease);
		expect(again.acq.note?.text).toMatch(/still holds control/);
		expect(['running', 'review']).toContain(again.acq.run?.state);
		await again.acq.abort();
		again.client.close();
	});
});

describe('station and channel table', () => {
	it('selects driver-simulated NI devices, shows SIM, and refuses unbound rows until bound', async () => {
		const { acq, client } = await controller();
		expect(acq.selected?.kind).toBe('sim');
		acq.chooseStation('ni');
		acq.toggleDevice('cDAQ1Mod1');
		acq.toggleDevice('cDAQ1Mod2');
		expect(acq.stationDirty).toBe(true);
		// a station chosen and not yet in use does not hold the table: the station is Configure's
		expect(acq.actions.apply.reason ?? '').not.toMatch(/station/i);
		expect(await acq.useStation()).toBe(true);
		expect(acq.selected?.class).toBe('ni_simulated');
		expect(acq.source?.source).toBe('SIM');

		// the change of station fits the table to it: its unbound rows take the first free channels
		expect(acq.rows[0].physical).toEqual({ device: 'cDAQ1Mod1', channel: 'ai0' });
		expect(acq.rows[1].physical).toEqual({ device: 'cDAQ1Mod2', channel: 'ao0' });
		expect(acq.rows[0].interface).toBe('single_ended');

		// a row taken off its channel is refused until it is bound again
		acq.rows[0].physical = null;
		await acq.checkTable();
		expect((acq.tableReport?.errors ?? []).map((e) => e.reason)).toContain('channel_unbound');
		expect(acq.findings.rows.get(1)?.[0].cell).toBe('physical');
		expect(acq.bindRows()).toBe(1);
		expect(acq.rows[0].physical).toEqual({ device: 'cDAQ1Mod1', channel: 'ai0' });
		await acq.checkTable();
		expect(acq.tableCheck?.errors).toEqual([]);
		expect(await acq.applyTable()).toBe(true);
		expect(acq.tableDirty).toBe(false);
		client.close();
	});

	it('selects the DT9837A emulator by its kind, binds its channels, and names it SIM', async () => {
		const { acq, client } = await controller({ dt9837Emulator: true });
		acq.chooseStation('dt9837');
		// the scan's one DT9837A is the draft's device
		expect(acq.stationDraft.devices).toEqual(['DT9837A-EMU']);
		expect(await acq.useStation()).toBe(true);
		expect(acq.experimentalAsk).toBeNull();
		expect([acq.selected?.kind, acq.selected?.class, acq.source?.source]).toEqual(['dt9837', 'dt9837_emulated', 'SIM']);
		expect(acq.hardware?.kind).toBe('dt9837');
		expect(acq.rows[0].physical).toEqual({ device: 'DT9837A-EMU', channel: 'DT9837A-EMU/ai0' });
		expect(acq.rows[1].physical).toEqual({ device: 'DT9837A-EMU', channel: 'DT9837A-EMU/ao0' });
		client.close();
	});

	it('uses a physical DT9837A without asking', async () => {
		const { acq, client } = await controller({ dt9837Card: true });
		acq.chooseStation('dt9837');
		expect(acq.stationDraft.devices).toEqual(['DT9837A-1']);
		expect(await acq.useStation()).toBe(true);
		expect(acq.experimentalAsk).toBeNull();
		expect(acq.selected).toMatchObject({ kind: 'dt9837', class: 'dt9837_real', source: 'HARDWARE', experimental: false });
		client.close();
	});

	it('adds a LAN-XI module by its address, asks once before using it, and gives its rates', async () => {
		const { acq, client } = await controller();
		expect(acq.stationRates).toBeNull();
		// the service writes the address its own way, and the module added is still found
		expect(await acq.addModule('192.168.1.20:80')).toBe(true);
		expect(acq.stationDraft).toMatchObject({ kind: 'lanxi', devices: ['192.168.1.20'] });
		expect(await acq.useStation()).toBe(false);
		expect(acq.experimentalAsk).toBe('192.168.1.20');
		expect(acq.selected?.kind).toBe('sim');
		acq.cancelExperimental();
		expect(acq.experimentalAsk).toBeNull();
		expect(acq.selected?.kind).toBe('sim');

		expect(await acq.useStation()).toBe(false);
		expect(await acq.confirmExperimental()).toBe(true);
		expect(acq.selected).toMatchObject({ kind: 'lanxi', class: 'lanxi_real', acknowledged_experimental: true });
		expect(acq.stationRates).toEqual([131072, 65536, 32768, 16384, 8192, 4096]);
		expect(acq.rows[0].physical).toEqual({ device: '192.168.1.20', channel: '192.168.1.20/ai1' });

		// confirmed once in this window: selecting it again does not ask
		acq.chooseStation('sim');
		expect(await acq.useStation()).toBe(true);
		acq.chooseStation('lanxi');
		expect(await acq.useStation()).toBe(true);
		expect(acq.experimentalAsk).toBeNull();
		client.close();
	});

	it('keeps several LAN-XI modules in step, the first giving the time, at the rates they all have', async () => {
		const { acq, client } = await controller();
		await acq.addModule('192.168.1.20');
		await acq.addModule('192.168.1.30');
		expect(acq.stationDraft.devices).toEqual(['192.168.1.20', '192.168.1.30']);
		acq.chooseMaster('192.168.1.30');
		for (const [domain, ok] of [[128, false], [-1, false], [1.5, false], [NaN, false], [127, true], [7, true]] as const) {
			acq.choosePtp({ domain });
			expect(acq.draftComplete).toBe(ok);
		}
		// one question for both
		expect(await acq.useStation()).toBe(false);
		expect(await acq.confirmExperimental()).toBe(true);
		expect(acq.selected).toMatchObject({ devices: ['192.168.1.30', '192.168.1.20'], inputs: 8, ptp: { master: '192.168.1.30', domain: 7, switch: 'ptp' } });
		expect(acq.stationRates).toEqual([65536, 32768, 16384, 8192, 4096]);
		expect(acq.stationDirty).toBe(false);
		for (const change of [() => acq.chooseMaster('192.168.1.20'), () => acq.choosePtp({ domain: 8 }), () => acq.choosePtp({ switch: 'nonptp' })]) {
			change();
			expect(acq.stationDirty).toBe(true);
			acq.revertStation();
			expect(acq.stationDirty).toBe(false);
		}
		acq.toggleDevice('192.168.1.20', false);
		acq.choosePtp({ domain: NaN });
		expect(acq.draftComplete).toBe(true);
		acq.revertStation();
		// one module alone is sent no way to keep time
		acq.toggleDevice('192.168.1.20', false);
		expect(await acq.useStation()).toBe(true);
		expect(acq.selected?.ptp).toBeUndefined();
		// an emulator does not join a physical module
		await acq.addModule('127.0.0.1:8090');
		expect(acq.stationDraft.devices).toEqual(['127.0.0.1:8090']);
		client.close();
	});

	it('leaves the choice alone when an added module does not answer or is busy, and shows a refusal by name', async () => {
		const { acq, client } = await controller();
		expect(await acq.addModule('module.local')).toBe(false);
		expect(acq.refusal?.reason).toBe('bad_params');
		expect(acq.stationDraft.kind).toBe('sim');
		expect(await acq.addModule('192.168.1.21')).toBe(true);
		expect(acq.stationDraft.devices).toEqual([]);
		expect(await acq.addModule('192.168.1.22')).toBe(true);
		expect(acq.stationDraft.devices).toEqual([]);
		expect(await acq.addModule('127.0.0.1:8090')).toBe(true);
		expect(acq.stationDraft.devices).toEqual(['127.0.0.1:8090']);
		// taken off the list, a module is off the draft; with none left, the draft is the station in use
		expect(await acq.removeModule('127.0.0.1:8090')).toBe(true);
		expect(acq.stationDraft).toMatchObject({ kind: 'lanxi', devices: [] });
		expect(await acq.removeModule('192.168.1.21')).toBe(true);
		expect(await acq.removeModule('192.168.1.22')).toBe(true);
		expect(acq.stationDraft.kind).toBe('sim');
		client.close();
	});

	it('does not offer the remembered NI devices back while a DT9837A is in use', async () => {
		// the remembered devices live in the window's local storage
		const had = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
		Object.defineProperty(globalThis, 'localStorage', { value: memoryStorage(), configurable: true });
		onTestFinished(() => {
			if (had) Object.defineProperty(globalThis, 'localStorage', had);
			else delete (globalThis as { localStorage?: Storage }).localStorage;
		});
		const { acq, client } = await controller({ dt9837Emulator: true });
		acq.chooseStation('ni');
		acq.toggleDevice('cDAQ1Mod1');
		acq.toggleDevice('cDAQ1Mod2');
		expect(await acq.useStation()).toBe(true);
		acq.chooseStation('sim');
		expect(await acq.useStation()).toBe(true);
		expect(acq.lastHardware?.map((d) => d.id)).toEqual(['cDAQ1Mod1', 'cDAQ1Mod2']);
		acq.chooseStation('dt9837');
		expect(await acq.useStation()).toBe(true);
		// on the DT9837A the window would otherwise put NI back at open, unasked
		expect(acq.lastHardware).toBeNull();
		client.close();
	});

	it('never retries a stale write: it shows what changed and waits for the operator', async () => {
		const server = createControlServer({ speed: 10 });
		const a = await screen(server, 'A');
		const b = await screen(server, 'B');
		await a.acq.claim();
		// B's edit is based on revision 1; A writes revision 2 first.
		b.acq.rows[0].description = 'Table top';
		a.acq.rows[0].sensitivity_mv_per_eu = 10.2;
		expect(await a.acq.applyTable()).toBe(true);
		await until(() => b.acq.tableChange !== null);
		expect(b.acq.tableChange?.changes).toEqual(['Channel 1: sensitivity changed.']);
		expect(b.acq.rows[0].description).toBe('Table top');

		await a.acq.release();
		await b.acq.claim();
		// Applying from the old revision is refused; nothing is retried.
		expect(await b.acq.applyTable()).toBe(false);
		expect(b.acq.refusal?.reason).toBe('stale_revision');
		b.acq.keepEditsOnServer();
		expect(b.acq.base).toBe(2);
		expect(await b.acq.applyTable()).toBe(true);
		a.client.close();
		b.client.close();
	});
});

describe('setup', () => {
	it('is refused by reason, located by field, then applied once fixed', async () => {
		const { acq, client } = await controller();
		acq.setup.acquisition.fs_hz = 2048; // the grid stops at 800 Hz; the profile reaches 2000
		await acq.checkSetup();
		expect(acq.fieldErrors['acquisition.fs_hz']?.[0]).toMatch(/2000 Hz/);
		expect(acq.derived).toBeNull();
		expect(acq.actions.apply.enabled).toBe(false);

		expect(await acq.apply()).toBe(false);
		expect(acq.refusal?.reason).toBe('config_invalid');
		expect(acq.refusal?.title).toBe('The Setup Has Errors');

		acq.setup.acquisition.fs_hz = 8192;
		await acq.checkSetup();
		expect(acq.setupErrorCount).toBe(0);
		expect(acq.derived?.grms_g).toBeGreaterThan(5);
		expect(acq.derived?.grid.actual).toBe(false);
		expect(await acq.apply()).toBe(true);
		expect(acq.run?.state).toBe('configured');
		expect(acq.setupStatus).toBe('applied');
		expect(acq.primary).toBe('start');

		acq.setup.schedule.full_level_s = 5;
		expect(acq.setupStatus).toBe('changed');
		expect(acq.actions.start.reason).toMatch(/changed since it was applied/);
		acq.revertSetup();
		expect(acq.setupStatus).toBe('applied');
		client.close();
	});

	it('says nothing is missing once the service has read the setup, and not after an edit it has not read', async () => {
		const { acq, client } = await controller();
		const said = () => flowNoteOf(acq, [], null, null).text;
		await acq.checkSetup();
		expect(said()).toMatch(/^Nothing is missing/);
		acq.setup.schedule.full_level_s = 5;
		expect(said()).toMatch(/has not checked this setup yet/);
		client.close();
	});

	it('draws the profile from the dry run before anything is armed', async () => {
		const { acq, client } = await controller();
		expect(acq.reference).toBeNull();
		await acq.checkSetup();
		expect(acq.run?.state).toBe('unconfigured');
		const ref = acq.reference!;
		expect(ref.title).toBe('Reference');
		expect(ref.series.map((s) => s.name)).toEqual(['Reference', 'Alarm high', 'Alarm low', 'Abort high', 'Abort low']);
		expect(ref.series.every((s) => s.shape === 'steps' && !!s.edges)).toBe(true);
		// The lines are the requested grid's, inside the band: 8192 / 1024 = 8 Hz apart.
		const x = ref.series[0].x;
		expect(x[1] - x[0]).toBeCloseTo(8, 6);
		expect(x[0]).toBeGreaterThanOrEqual(20);
		expect(x[x.length - 1]).toBeLessThanOrEqual(2000);

		// A setup with errors has no profile to draw.
		acq.setup.acquisition.fs_hz = 2048;
		await acq.checkSetup();
		expect(acq.reference).toBeNull();
		client.close();
	});

	it('shows a second screen, and a reloaded one, the setup the service holds', async () => {
		const server = createControlServer({ speed: 10 });
		const localA = memoryStorage();
		const a = await screen(server, 'Shell on bench-pc', memoryStorage(), localA);
		// As the app runs it: the draft is kept in the browser's storage as it changes.
		const unwatch = a.acq.watch();
		await a.acq.claim();
		a.acq.setup = quick();
		a.acq.setup.title = 'Bench loopback';
		a.acq.setup.acquisition.n_avg = 8;
		await a.acq.checkSetup();
		expect(await a.acq.apply()).toBe(true);
		const grms = a.acq.derived?.grms_g;
		expect(grms).toBeGreaterThan(0);

		// A second screen with nothing of its own takes the service's setup into its editor.
		const b = await screen(server, 'Shell on laptop', null, memoryStorage());
		expect(b.acq.setupStatus).toBe('applied');
		expect(b.acq.setup.title).toBe('Bench loopback');
		expect(b.acq.setup.acquisition.n_avg).toBe(8);
		expect(b.acq.derived?.grms_g).toBe(grms);
		expect(b.acq.reference?.series[0].name).toBe('Reference');
		expect(b.acq.held?.runId).toBe(a.acq.run?.run_id);

		// The controller applies again: the second screen follows, since it changed nothing.
		a.acq.setup.title = 'Bench loopback, second';
		expect(await a.acq.apply()).toBe(true);
		await until(() => b.acq.setup.title === 'Bench loopback, second');
		expect(b.acq.setupStatus).toBe('applied');

		// Changes on a screen are its own: a reload keeps them, and Put Back restores the service's.
		a.acq.setup.schedule.full_level_s = 9;
		expect(a.acq.setupStatus).toBe('changed');
		await new Promise((r) => setTimeout(r, 10));
		unwatch();
		a.client.close();
		const again = await screen(server, 'Shell on bench-pc', null, localA);
		expect(again.acq.setup.schedule.full_level_s).toBe(9);
		expect(again.acq.setupStatus).toBe('changed');
		expect(again.acq.held?.config.title).toBe('Bench loopback, second');
		again.acq.revertSetup();
		expect(again.acq.setupStatus).toBe('applied');
		expect(again.acq.setup.schedule.full_level_s).toBe(2);
		again.client.close();
		b.client.close();
	});

	it('names a field that holds no number before anything is sent', async () => {
		const { acq, client } = await controller();
		acq.setup.breakpoints[1].slope_db_oct = NaN;
		expect(acq.fieldErrors['profile.breakpoints.1.value']).toEqual(['Enter a number.']);
		expect(await acq.checkSetup()).toBeNull();
		expect(acq.actions.apply.enabled).toBe(false);
		client.close();
	});

	it('blocks on feasibility, and arms past it only with the operator acknowledgement', async () => {
		const { acq, client } = await controller({ feasibilityExceeds: true });
		acq.setup.feasibility.enabled = true;
		acq.setup.feasibility.shaker_text = '{"model":"bench shaker"}';
		expect(await acq.apply()).toBe(true);
		expect(await acq.arm()).toBe(false);
		expect(acq.refusal?.reason).toBe('feasibility_exceeded');
		await until(() => acq.run?.state === 'blocked');
		expect(acq.primary).toBe('override');
		expect(await acq.arm('Reviewed the ratings with the test lead.')).toBe(true);
		expect(acq.run?.state).toBe('armed');
		await until(() => acq.log.some((e) => e.kind === 'override'));
		client.close();
	});
});

describe('running', () => {
	it('arms, starts, holds for review, proceeds, steps the level by hand, and stops ramped', async () => {
		const { acq, client } = await controller();
		expect(await acq.apply()).toBe(true);
		expect(await acq.arm()).toBe(true);
		expect(acq.run?.state).toBe('armed');
		expect(acq.run?.grid?.actual).toBe(true);
		expect(acq.actions.start.enabled).toBe(true);

		expect(await acq.start()).toBe(true);
		await until(() => acq.run?.state === 'review');
		expect(acq.primary).toBe('proceed');
		expect(await acq.proceed()).toBe(true);
		await until(() => acq.run?.phase === 'engaged' && acq.frame !== null);

		// Automatic ladder: a level step is refused by the bar before it is sent.
		expect(acq.actions.level.reason).toMatch(/manual/);
		expect(await acq.setMode('manual')).toBe(true);
		await until(() => acq.run?.mode === 'manual');
		expect(acq.actions.level.enabled).toBe(true);
		expect(await acq.goTo(0)).toBe(0);
		expect(await acq.level(-1)).toBe(-1);
		expect(await acq.goTo(-3)).toBeNull();
		expect(acq.refusal?.reason).toBe('not_a_rung');
		expect(acq.refusal?.facts).toEqual(['Schedule levels: -6, 0 dB']);

		// The store keeps the run's numbers; the plots read their own data from the display.
		await until(() => acq.frame?.control_rms_g !== null && acq.frame?.control_rms_g !== undefined);
		expect('views' in (acq.frame as object)).toBe(false);
		expect(acq.frame?.commanded_db).not.toBeUndefined();
		expect(acq.frame?.control_error_db).not.toBeNull();

		expect(await acq.stop()).toBe(true);
		expect(acq.run?.state).toBe('stopping');
		expect(acq.actions.stop.enabled).toBe(false);
		await until(() => acq.run?.state === 'finished');
		expect(acq.run?.end?.outcome).toBe('operator_stop');
		expect(acq.primary).toBe('reset');
		expect(await acq.reset()).toBe(true);
		expect(acq.run?.state).toBe('configured');
		expect(acq.setupStatus).toBe('applied');
		client.close();
	});

	it('aborts from an observer screen, at once, and says who', async () => {
		const server = createControlServer({ speed: 10 });
		const a = await screen(server, 'Shell on bench-pc');
		await a.acq.claim();
		a.acq.setup = quick();
		a.acq.setup.control.review_after_sysid = false;
		await a.acq.apply();
		await a.acq.start();
		const b = await screen(server, 'Shell on laptop');
		expect(b.acq.role).toBe('observer');
		expect(b.acq.actions.abort.enabled).toBe(true);
		expect(b.acq.actions.stop.enabled).toBe(true);
		expect(b.acq.actions.level.enabled).toBe(false);
		expect(await b.acq.abort()).toBe(true);
		await until(() => a.acq.run?.state === 'finished');
		expect(a.acq.run?.end?.outcome).toBe('operator_abort');
		expect(a.acq.run?.end?.message).toMatch(/observer/);
		a.client.close();
		b.client.close();
	});

	it('keeps one log per run, by its run id, and never repeats an entry', async () => {
		const server = createControlServer({ speed: 10 });
		const conns = connections(server);
		const s = await screen(server);
		await s.acq.claim();
		s.acq.setup = quick();
		s.acq.setup.control.review_after_sysid = false;
		await s.acq.apply();
		const first = s.acq.run!.run_id!;
		await s.acq.start();
		await until(() => s.acq.log.length >= 3);
		// An entry this screen already has, sent again: shown once, and nothing is lost.
		const n = s.acq.log.length;
		conns[0].emit('random.log', { run_id: first, entries: [s.acq.log[0]] });
		await new Promise((r) => setTimeout(r, 20));
		expect(s.acq.log.length).toBeGreaterThanOrEqual(n);
		expect(new Set(s.acq.log.map((e) => e.seq)).size).toBe(s.acq.log.length);

		await s.acq.abort();
		await until(() => s.acq.run?.state === 'finished');
		await s.acq.reset();
		const second = s.acq.run!.run_id!;
		expect(second).not.toBe(first);
		await until(() => s.acq.log.length > 0 && s.acq.log[0].seq === 0 && !s.acq.log.some((e) => /abort/i.test(e.text)));
		// A new run's log starts again, even when its first entry is not number 0.
		conns[0].emit('random.log', { run_id: 'r-9999', entries: [{ seq: 7, at_unix: 1, kind: 'note', text: 'another run' }] });
		await until(() => s.acq.log.length === 1 && s.acq.log[0].text === 'another run');
		s.client.close();
	});

	it('asks once before a run above the test spec arms, and arms nothing when the operator goes back', async () => {
		const { acq, client } = await controller();
		acq.setup.schedule.levels[1].db = 3;
		await acq.checkSetup();
		expect(acq.fieldWarnings['schedule.levels.1.db'][0]).toMatch(/^\+3 dB is above the test spec: [\d.]+ g RMS, .* Did you mean -3 dB\?$/);
		expect(await acq.apply()).toBe(true);
		for (const go of [() => acq.arm(), () => acq.start()]) {
			expect(await go()).toBe(false);
			expect(acq.aboveSpecAsk).toMatchObject({ db: 3 });
			acq.cancelAboveSpec();
			expect([acq.aboveSpecAsk, acq.refusal, acq.run?.state]).toEqual([null, null, 'configured']);
			expect(await acq.confirmAboveSpec()).toBe(false);
		}
		await acq.arm();
		expect(await acq.confirmAboveSpec()).toBe(true);
		expect([acq.aboveSpecAsk, acq.run?.state]).toEqual([null, 'armed']);
		await until(() => acq.log.some((e) => e.text.startsWith('confirmed by ') && e.text.includes('3 dB above the test spec')));
		client.close();
	});

	it('runs a test spec scaled up only once it is confirmed, and one scaled down as it is', async () => {
		const { acq, client } = await controller();
		const levels = acq.setup.schedule.levels.map((l) => l.db);
		acq.setup.scale = { ...acq.setup.scale, how: 'multiplier', multiplier: 2 };
		await acq.checkSetup();
		const twice = acq.derived!;
		expect(twice.scale).toMatchObject({ by: 'g_rms', value: 2, db: 6.021 });
		expect(twice.grms_g / twice.scale!.spec_grms_g).toBeCloseTo(2, 3);
		expect(acq.specScaleDb).toBe(6.021);
		expect(acq.fieldWarnings['profile.scale.value'][0]).toMatch(/^Scaled 2x on g RMS \(\+6\.02 dB\): /);
		acq.setup.scale.on = 'psd';
		await acq.checkSetup();
		expect(acq.derived!.scale!.db).toBe(3.01);

		expect(await acq.apply()).toBe(true);
		expect(await acq.arm()).toBe(false);
		expect(acq.aboveSpecAsk).toMatchObject({ db: 3.01 });
		expect(acq.aboveSpecAsk!.question).toBeUndefined();
		acq.cancelAboveSpec();

		acq.setup.scale = { ...acq.setup.scale, how: 'db', db: -3 };
		await acq.checkSetup();
		expect(acq.derived!.scale!.message).toMatch(/^Scaled -3 dB: /);
		expect([acq.derived!.above_spec, acq.fieldWarnings['profile.scale.value']]).toEqual([undefined, undefined]);
		expect(await acq.apply()).toBe(true);
		expect(acq.run!.spec_scale_db).toBe(-3);
		// The levels and the rows stay as they were entered.
		expect(acq.run!.levels_db).toEqual(levels);
		expect(await acq.arm()).toBe(true);
		client.close();
	});

	it('shows a protection trip with its facts', async () => {
		const { acq, client } = await controller({ abortDemoAtS: 0.5 });
		acq.setup.control.review_after_sysid = false;
		acq.setup.schedule.levels[0].dwell_s = 30;
		await acq.apply();
		await acq.start();
		await until(() => acq.run?.state === 'finished', 15000);
		expect(acq.run?.end?.outcome).toBe('aborted');
		expect(acq.run?.end?.trip?.kind).toBe('envelope');
		expect(acq.log.some((e) => e.kind === 'trip')).toBe(true);
		client.close();
	});

	it('keeps the draft as it was given where the service reads a number back one last digit off', async () => {
		const { client, acq } = await screen(createControlServer({ speed: 40 }));
		await acq.claim();
		acq.setup = quick();
		acq.setup.breakpoints[0].freq_hz = 21.869955166548078;
		const [key, request] = [acq.setupKey, client.request.bind(client)];
		// the service's JSON reader: 21.869955166548078 comes back as 21.86995516654808
		client.request = (async (method: string, ...rest: [Record<string, unknown>?]) => {
			const res = await request(method, ...rest);
			return method === 'random.config' ? JSON.parse(JSON.stringify(res).replaceAll('21.869955166548078', '21.86995516654808')) : res;
		}) as typeof client.request;
		expect(await acq.apply()).toBe(true);
		await until(() => (acq.held?.config.profile.breakpoints[0].freq_hz ?? 0) === 21.86995516654808);
		expect(acq.setupKey).toBe(key);
		expect(acq.setupStatus).toBe('applied');
		// put back from an edit, it is the setup applied again, not one a last digit away
		acq.setup.breakpoints[0].freq_hz = 22;
		expect(acq.setupStatus).toBe('changed');
		acq.revertSetup();
		expect(acq.setupKey).toBe(key);
	});

	it('ends held when the coherence gate is not met', async () => {
		const { acq, client } = await controller({ coherence: 0.3 });
		await acq.apply();
		await acq.start();
		await until(() => acq.run?.state === 'finished');
		expect(acq.run?.phase).toBe('coherence_hold');
		expect(acq.run?.end?.outcome).toBe('held');
		client.close();
	});
});

describe('reconnecting', () => {
	it('keeps unsent table edits across a drop and shows a table that moved meanwhile', async () => {
		const server = createControlServer({ speed: 10 });
		const storage = memoryStorage();
		const a = await screen(server, 'A', storage);
		await a.acq.claim();
		a.acq.rows[0].description = 'Table top, unsent';
		const b = await screen(server, 'B');
		// The drop: A's connection goes; B takes the free seat and writes revision 2.
		a.client.close();
		await until(() => b.acq.session?.controller?.present === false);
		await b.acq.claim();
		b.acq.rows[0].range_max = 50;
		expect(await b.acq.applyTable()).toBe(true);
		await b.acq.release();
		// A comes back on the same store: its edit is still there, and the change is shown.
		a.client.connect();
		await a.client.whenOpen();
		await a.acq.sync();
		expect(a.acq.rows[0].description).toBe('Table top, unsent');
		expect(a.acq.tableChange?.changes).toEqual(['Channel 1: range changed.']);
		a.client.close();
		b.client.close();
	});
});

describe('the agent seat', () => {
	// Agent controls turned on at this screen.
	beforeAll(() => agentsShown.set(true, null));
	afterAll(() => agentsShown.set(false, null));

	/** What a screen of today reads of the session, with the seat's member left out. */
	const seen = (acq: AcquireState) => ({
		role: acq.role,
		controller: acq.session?.controller,
		orphan_s: acq.session?.orphan_s,
		heartbeat_s: acq.session?.heartbeat_s,
		timeout_s: acq.session?.timeout_s,
		actions: acq.actions.apply.reason
	});

	it('is off, and gates every agent control, when the service does not say', async () => {
		const a = await screen(createControlServer({ speed: 10 }));
		expect(a.acq.agentSeat).toEqual(SEAT_OFF);
		expect(agentControlsShown(a.acq.agentSeat)).toBe(false);
		expect(await a.acq.claim()).toBe(true);
		expect(a.acq.agentSeat).toEqual(SEAT_OFF);
	});

	it('follows the service, and leaves what the screens read as it was', async () => {
		const off = await screen(createControlServer({ speed: 10, agentSeat: { enabled: false, ceiling: 0 } }));
		const on = await screen(createControlServer({ speed: 10, agentSeat: { enabled: true, ceiling: 2 } }));
		const old = await screen(createControlServer({ speed: 10 }));
		expect(off.acq.agentSeat).toEqual(SEAT_OFF);
		expect(agentControlsShown(off.acq.agentSeat)).toBe(false);
		expect(on.acq.agentSeat).toEqual({ enabled: true, ceiling: 2 });
		expect(agentControlsShown(on.acq.agentSeat)).toBe(true);
		expect(seen(on.acq)).toEqual(seen(old.acq));
		expect(seen(off.acq)).toEqual(seen(old.acq));

		for (const s of [off, on, old]) expect(await s.acq.claim()).toBe(true);
		await until(() => on.acq.session?.controller?.name === 'Shell on bench-pc' && old.acq.session?.controller?.name === 'Shell on bench-pc');
		expect(on.acq.agentSeat).toEqual({ enabled: true, ceiling: 2 });
		expect(seen(on.acq)).toEqual(seen(old.acq));
		expect(seen(off.acq)).toEqual(seen(old.acq));
	});

	it('turns on, then off, in one session, and is off when the setting goes away', async () => {
		const server = createControlServer({ speed: 10 });
		const a = await screen(server);
		const b = await screen(server, 'Shell on laptop');
		expect(await a.acq.claim()).toBe(true);
		for (const s of [a, b]) expect(agentControlsShown(s.acq.agentSeat)).toBe(false);

		server.setAgentSeat({ enabled: true, ceiling: 2 });
		await until(() => a.acq.agentSeat.enabled && b.acq.agentSeat.enabled);
		for (const s of [a, b]) expect(s.acq.agentSeat).toEqual({ enabled: true, ceiling: 2 });
		expect(a.acq.role).toBe('controller');

		server.setAgentSeat({ enabled: false, ceiling: 0 });
		await until(() => !a.acq.agentSeat.enabled && !b.acq.agentSeat.enabled);
		for (const s of [a, b]) expect(agentControlsShown(s.acq.agentSeat)).toBe(false);

		server.setAgentSeat({ enabled: true, ceiling: 1 });
		await until(() => a.acq.agentSeat.enabled && b.acq.agentSeat.enabled);
		server.setAgentSeat(undefined);
		await until(() => !a.acq.agentSeat.enabled && !b.acq.agentSeat.enabled);
		for (const s of [a, b]) expect(s.acq.agentSeat).toEqual(SEAT_OFF);
		expect(a.acq.role).toBe('controller');
		a.client.close();
		b.client.close();
	});
});

describe('the agent seat: the lease through a hand-off', () => {
	const SEAT_ON = { enabled: true, ceiling: 2 };
	const HAND = { to: 'Bench agent', level: 1, scope: 'run' as const };

	it('keeps the lease through a hand-off, holds the seat when it comes back, and tells of a later loss', async () => {
		const server = createControlServer({ speed: 10, agentSeat: SEAT_ON });
		const a = await screen(server, 'Shell on bench-pc', memoryStorage());
		const b = await screen(server, 'Shell on laptop');
		expect(await a.acq.claim()).toBe(true);
		const lease = a.acq.lease;

		expect(await a.acq.agent.handOff(HAND)).toBe(true);
		expect(a.acq.role).toBe('observer');
		expect(a.acq.session?.holder_kind).toBe('agent');
		expect(a.acq.lease).toBe(lease);
		expect(a.acq.note).toBeNull();

		// The run scope ends: the seat comes back to this screen, under the same lease.
		server.returnSeat();
		await until(() => a.acq.role === 'controller');
		expect(a.acq.lease).toBe(lease);
		expect(a.acq.note?.text).toBe('The seat is back with this screen.');
		a.acq.setup = quick();
		expect(await a.acq.apply()).toBe(true);

		// Handed off again, and another person takes it back: this screen has lost the seat.
		expect(await a.acq.agent.handOff(HAND)).toBe(true);
		expect(await b.acq.agent.takeBack()).toBe(true);
		expect(b.acq.role).toBe('controller');
		await until(() => a.acq.lease === null);
		expect(a.acq.role).toBe('observer');
		expect(a.acq.note).toEqual({ tone: 'warn', text: 'Shell on laptop holds control now. The seat will not come back to this screen.' });
		expect(server.claimsWhileAgent()).toBe(0);
		a.client.close();
		b.client.close();
	});

	it('resumes after a drop once the seat has come back', async () => {
		const server = createControlServer({ speed: 10, agentSeat: SEAT_ON, timeoutS: 5 });
		const storage = memoryStorage();
		const a = await screen(server, 'Shell on bench-pc', storage);
		await a.acq.claim();
		const lease = a.acq.lease;
		expect(await a.acq.agent.handOff(HAND)).toBe(true);
		server.returnSeat();
		await until(() => a.acq.role === 'controller');

		a.client.close();
		const again = await screen(server, 'Shell on bench-pc', storage);
		expect(again.acq.role).toBe('controller');
		expect(again.acq.lease).toBe(lease);
		expect(again.acq.note?.text).toMatch(/still holds control/);
		again.client.close();
	});

	it('sends no claim after a drop while the agent holds the seat, so the drop takes nothing back', async () => {
		const server = createControlServer({ speed: 10, agentSeat: SEAT_ON, timeoutS: 5 });
		const storage = memoryStorage();
		const a = await screen(server, 'Shell on bench-pc', storage);
		await a.acq.claim();
		const lease = a.acq.lease;
		expect(await a.acq.agent.handOff(HAND)).toBe(true);

		a.client.close();
		const again = await screen(server, 'Shell on bench-pc', storage);
		expect(again.acq.session?.holder_kind).toBe('agent');
		expect(again.acq.role).toBe('observer');
		expect(again.acq.lease).toBe(lease);
		expect(server.claimsWhileAgent()).toBe(0);

		// Take Back is the person's own choice, and gets the same lease back.
		expect(await again.acq.agent.takeBack()).toBe(true);
		expect(again.acq.role).toBe('controller');
		expect(again.acq.lease).toBe(lease);
		again.client.close();
	});

	it('asks the session first when the connection drops before the hand-off is answered', async () => {
		const server = createControlServer({ speed: 10, agentSeat: SEAT_ON, timeoutS: 5 });
		const storage = memoryStorage();
		const a = await screen(server, 'Shell on bench-pc', storage);
		await a.acq.claim();
		const lease = a.acq.lease;
		// The service hands the seat off, and the connection goes before its answer comes.
		const handOff = server.methods['seat.hand_off'];
		server.methods['seat.hand_off'] = (params, conn) => {
			const res = handOff(params, conn);
			a.client.close();
			return res;
		};
		expect(await a.acq.agent.handOff(HAND)).toBe(false);

		const again = await screen(server, 'Shell on bench-pc', storage);
		const sent = methodsSent(again.client);
		await again.acq.sync();
		expect(sent).toContain('session.state');
		expect(sent).not.toContain('session.claim');
		expect(server.claimsWhileAgent()).toBe(0);
		expect(again.acq.session?.holder_kind).toBe('agent');
		expect(again.acq.lease).toBe(lease);
		again.client.close();
	});
});
