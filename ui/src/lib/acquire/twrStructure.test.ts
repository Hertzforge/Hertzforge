/**
 * MIMO TWR's structure, chosen with the station as the other simulator models are: listed with
 * the table size it plays, put in use with `station.select`, named on the selection only when it
 * is set; a MIMO TWR state names none until a run is configured on it.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer, SIM_MODELS } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { MimoTwrState } from '$lib/protocol/mimoTwr';
import { modelWords, TWR_STRUCTURE_WORDS } from './simModels';
import { AcquireState } from './store.svelte';

async function controller() {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 40 }), 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	return { client, acq };
}

describe("MIMO TWR's structure, with the station", () => {
	it('is listed with its size and words, and goes into use with the station', async () => {
		const { acq } = await controller();
		const sim = acq.stations?.stations[0];
		const listed = sim?.kind === 'sim' ? (sim.models.twr_structure ?? []) : [];
		expect(listed.map((m) => m.name)).toEqual((SIM_MODELS.twr_structure ?? []).map((m) => m.name));
		for (const m of listed) expect(TWR_STRUCTURE_WORDS[m.name], m.name).toBeTruthy();
		expect(modelWords(listed.find((m) => m.name === 'twr-base-article-5x4')!, TWR_STRUCTURE_WORDS)).toBe('Base and Article, With a Limit Response, 5 inputs by 4 drives');
		// unset, the selection does not name it
		expect(acq.selected?.simulator?.twr_structure).toBeUndefined();

		acq.chooseModel('twr_structure', 'twr-tall-6x3');
		expect(acq.stationDirty).toBe(true);
		expect(await acq.useStation()).toBe(true);
		expect(acq.selected?.simulator?.twr_structure).toBe('twr-tall-6x3');
		expect(acq.stationDirty).toBe(false);

		// put back to none, the selection no longer names it and nothing is left to use
		acq.chooseModel('twr_structure', null);
		expect(acq.stationDirty).toBe(true);
		expect(await acq.useStation()).toBe(true);
		expect(acq.selected?.simulator?.twr_structure).toBeUndefined();
		expect(acq.stationDirty).toBe(false);
	});

	it('is refused by name when the simulator has no such structure, and no run names one before it is configured', async () => {
		const { client, acq } = await controller();
		const e = await client.request('station.select', { kind: 'sim', simulator: { twr_structure: 'twr-nothing' } }).then(
			() => null,
			(x: { reason?: string; detail?: { param?: string } }) => [x.reason, x.detail?.param]
		);
		expect(e).toEqual(['bad_params', 'simulator.twr_structure']);
		acq.chooseModel('twr_structure', 'twr-linear-4x4');
		expect(await acq.useStation()).toBe(true);
		const s = await client.request<MimoTwrState>('mimo_twr.state');
		expect(s.structure).toBeNull();
	});
});
