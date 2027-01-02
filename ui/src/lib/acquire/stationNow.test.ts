/**
 * What the service says of its station, on every test type's screen: the wait for the sensors on the
 * level card while it arms, and the rates a setup is offered.
 */
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory, type MockConnection } from '$lib/protocol/mock/socket';
import { armingWords, ratesNow, setArming, setRates, startRate, startsOnStation, withArming } from './stationNow.svelte';
import { AcquireState } from './store.svelte';

const HERE = 'src/lib/acquire';
const COMPONENTS = readdirSync(HERE, { recursive: true, encoding: 'utf8' })
	.filter((f) => f.endsWith('.svelte'))
	.map((f) => ({ file: f.replaceAll('\\', '/'), text: readFileSync(join(HERE, f), 'utf8') }));
const SET_UP = { mark: 'idle', text: 'Set up, not started', tone: 'info' } as const;

afterEach(() => {
	setArming(null);
	setRates(null);
});

const until = async (cond: () => boolean) => {
	for (let i = 0; i < 400 && !cond(); i++) await new Promise((r) => setTimeout(r, 5));
	expect(cond()).toBe(true);
};

describe('a station that waits for its sensors', () => {
	it('says which step it is in and for how long, in place of "Set up, not started"', () => {
		setArming({ active: true, step: 'checking', elapsed_s: 4.9 });
		expect(withArming(SET_UP, 'configured').text).toBe('Checking the sensors: 4 s so far, nothing driving');
		setArming({ active: true, step: 'settling', elapsed_s: 21 });
		expect(withArming(SET_UP, 'starting')).toEqual({ mark: 'armed', text: 'Settling the sensors: 21 s so far, nothing driving', tone: 'info' });
		setArming({ active: true, step: null, elapsed_s: 1 });
		expect(armingWords('configured')).toMatch(/^Checking and settling the sensors: 1 s/);
		setArming({ active: false, step: null, elapsed_s: 34 });
		expect(withArming(SET_UP, 'configured')).toEqual(SET_UP);
	});
	it('leaves the words of a run that has no part in it', () => {
		setArming({ active: true, step: 'settling', elapsed_s: 21 });
		for (const state of [null, undefined, 'unconfigured', 'blocked', 'stopping', 'finished']) expect(armingWords(state)).toBeNull();
	});
	it('reaches the level card from the service, and a connection read anew does not keep it', async () => {
		const conns: MockConnection[] = [];
		const server = createControlServer({});
		const attach = server.attach?.bind(server);
		server.attach = (c) => {
			conns.push(c);
			attach?.(c);
		};
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
		const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
		client.connect();
		await client.whenOpen();
		await acq.sync();
		conns[0].emit('station.arming', { active: true, step: 'settling', elapsed_s: 12.5 });
		await until(() => armingWords('configured') !== null);
		expect(armingWords('configured')).toBe('Settling the sensors: 12 s so far, nothing driving');
		await acq.sync();
		expect(armingWords('configured')).toBeNull();
		client.close();
	});
	it('is said on every test type that has a status line', () => {
		const said = COMPONENTS.filter(({ text }) => /\{?(withArming|armingWords)\(/.test(text)).map((c) => c.file);
		expect(said.sort()).toEqual([
			'display/LevelCard.svelte',
			'explorer/ExplorerLevelCard.svelte',
			'mimo/views/MimoLevelCard.svelte',
			'mimomixed/MmixLevelCard.svelte',
			'mimoshock/MsLevelCard.svelte',
			'mimosine/MsineLevelCard.svelte',
			'mimotwr/MtwrLevelCard.svelte',
			'mixed/MixedLevelCard.svelte',
			'modal_test/ModalMeasure.svelte',
			'playback/PlaybackRunView.svelte',
			'recorder/RecorderCard.svelte',
			'shock/ShockLevelCard.svelte',
			'sine/SineLevelCard.svelte',
			'srs/SrsLevelCard.svelte',
			'twr/TwrLevelCard.svelte'
		]);
	});
});

describe('the sample rate of a setup', () => {
	it("follows the station selected, and is the one field of every setup that asks a station's rate", async () => {
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({}), 1) });
		const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
		client.connect();
		await client.whenOpen();
		await acq.sync();
		expect(ratesNow()).toEqual([1024, 2048, 4096, 8192, 12800, 16384, 25600, 51200]);
		client.close();
		// a modal test runs from 256 Hz, under the rates offered, so it is typed there
		const typed = COMPONENTS.filter(({ text }) => /<NumberField[^>]*bind:value=\{[^}]*\.fs_hz\}/.test(text)).map((c) => c.file);
		expect(typed).toEqual(['modal_test/ModalAcquisition.svelte']);
	});
});

describe('a new setup on the station it will run on', () => {
	const NI_9234 = [25, 20, 16, 12, 10, 8, 6, 5, 4, 3, 2, 1].map((n) => 51200 / n);
	const USUAL = [1024, 2048, 4096, 8192, 12800, 16384, 25600, 51200];

	it('starts at the usual rate where the station has it, or the next one it has', () => {
		setRates(null);
		expect(startRate(8192)).toBe(8192);
		setRates(NI_9234);
		expect(startRate(8192)).toBeCloseTo(8533.333, 2);
		expect(startRate(51200)).toBe(51200);
		setRates([1000, 2000]);
		expect(startRate(8192)).toBe(2000);
	});

	it('moves with the station until someone changes it, and never after', () => {
		const fresh = () => ({ title: '', fs: startRate(8192) });
		setRates(USUAL);
		let setup = fresh();
		let locked = false;
		startsOnStation({ get: () => setup, set: (d) => (setup = d), fresh, locked: () => locked });
		setRates(NI_9234);
		expect(setup.fs).toBeCloseTo(8533.333, 2);
		setRates(USUAL);
		expect(setup.fs).toBe(8192);
		locked = true;
		setRates(NI_9234);
		expect(setup.fs).toBe(8192);
		locked = false;
		setRates(USUAL);
		setup = { title: 'Opened from a file', fs: 8192 };
		setRates(NI_9234);
		expect(setup.fs).toBe(8192);
	});
});
