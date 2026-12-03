/**
 * The MIMO TWR goldens (schema/golden/) through the shell's codec, types and setup rules. The
 * files are read from the folder itself, so a golden added there is checked here without a list
 * to update.
 */
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { decodeFrame, encodeFrame } from './codec';
import type { Event, Request, ResponseOk } from './types';
import type { MimoTwrConfigureParams, MimoTwrData, MimoTwrLevelParams, MimoTwrLevelResult, MimoTwrLive, MimoTwrState, MimoTwrSubscribeResult } from './mimoTwr';
import { MIMO_TWR_CHANNEL_QUANTITIES } from './mimoTwr';
import { canonical } from '$lib/acquire/mimo/mimoSetup';
import { fromMtwrConfig, toMtwrConfig } from '$lib/acquire/mimotwr/mtwrSetup';
import { MTWR_CHANNEL_QUANTITIES } from '$lib/acquire/mimotwr/mtwrLayout';

const DIR = fileURLToPath(new URL('../../../../schema/golden/', import.meta.url));
const ALL = existsSync(DIR) ? readdirSync(DIR).filter((f) => /mimo_twr/.test(f)) : [];
const TEXT = ALL.filter((f) => f.endsWith('.json') && !f.endsWith('.expected.json')).sort();
const BIN = ALL.filter((f) => f.endsWith('.bin')).sort();
const readJson = (name: string) => JSON.parse(readFileSync(`${DIR}${name}`, 'utf-8'));

/** Every member a state carries, as the shell's type names them. */
const STATE_KEYS = ['alarm', 'clock', 'controls', 'drives', 'end', 'grid', 'identification', 'last_play', 'law', 'level_db', 'levels_db', 'limits', 'misses', 'mode', 'monitors', 'phase', 'plays', 'prediction', 'progress', 'record', 'run_id', 'rung', 'segmenting', 'shape', 'source', 'state', 'station', 'structure', 't_s', 'title', 'unseen_hold'];

describe('the MIMO TWR goldens', () => {
	it('are all here', () => {
		expect(TEXT).toEqual(['event_mimo_twr_state.json', 'request_mimo_twr_configure.json', 'request_mimo_twr_level.json', 'request_mimo_twr_subscribe.json', 'response_error_mimo_twr_level_not_available.json', 'response_mimo_twr_level.json', 'response_mimo_twr_subscribe.json']);
		expect(BIN).toEqual(['event_mimo_twr_data.bin', 'event_mimo_twr_live.bin']);
	});

	it('a rung change goes to a rung by its place, and a move the ladder does not offer is refused by name', () => {
		const req = readJson('request_mimo_twr_level.json').params as MimoTwrLevelParams;
		expect(req).toEqual({ rung: 0 });
		expect((readJson('response_mimo_twr_level.json').result as MimoTwrLevelResult).level_db).toBe(-12);
		const err = readJson('response_error_mimo_twr_level_not_available.json').error as { reason: string; detail: { rung: number; asked: number } };
		expect(err.reason).toBe('level_not_available');
		expect(err.detail).toEqual({ rung: 1, asked: 2 });
	});

	it('every text golden decodes through the codec and encodes back the same', () => {
		for (const f of TEXT) {
			const text = readFileSync(`${DIR}${f}`, 'utf-8');
			const msg = decodeFrame(text) as Request | ResponseOk | Event;
			expect(JSON.parse(encodeFrame(msg) as string), f).toEqual(JSON.parse(text));
		}
	});

	it('every binary golden decodes through the codec', () => {
		for (const f of BIN) expect(() => decodeFrame(new Uint8Array(readFileSync(`${DIR}${f}`))), f).not.toThrow();
	});

	it("the configure request's setup opens in the draft and goes out the same", () => {
		const params = readJson('request_mimo_twr_configure.json').params as MimoTwrConfigureParams;
		const again = toMtwrConfig(fromMtwrConfig(params.config), null);
		expect(canonical(toMtwrConfig(fromMtwrConfig(again), null))).toBe(canonical(again));
		expect(again.channels.filter((c) => c.role === 'control').map((c) => c.channel)).toEqual(['1', '2', '3', '4']);
		expect(again.band_hz).toEqual(params.config.band_hz);
	});

	it('the state carries every member the shell reads', () => {
		const s = readJson('event_mimo_twr_state.json').data as MimoTwrState;
		expect(Object.keys(s).sort()).toEqual(STATE_KEYS);
		expect(s.law?.name).toBe('matrix');
	});

	it('the live and data frames count the play in flight from 0, as the rows do', () => {
		const live = readJson('event_mimo_twr_live.expected.json').data as MimoTwrLive;
		expect(live.play?.index).toBe(live.plays.done);
		expect(live.views).toEqual([]);
		const data = readJson('event_mimo_twr_data.expected.json').data as MimoTwrData;
		expect(data.plots.map((p) => p.id)).toEqual(['ref', 'drv', 'frf', 'coh', 'cond', 'pred', 'conv', 'law', 'run', 'plays', 'resp']);
		const plays = data.plots.find((p) => p.id === 'plays')!.views[0] as unknown as { rows: string[][] };
		expect(plays.rows.map((r) => r[0])).toEqual(['1', '2']);
	});

	it('the subscription names the quantities the screen draws by channel', () => {
		const r = readJson('response_mimo_twr_subscribe.json').result as MimoTwrSubscribeResult;
		expect([...MTWR_CHANNEL_QUANTITIES]).toEqual([...MIMO_TWR_CHANNEL_QUANTITIES]);
		for (const p of r.plots ?? []) if (p.channel !== undefined) expect(MIMO_TWR_CHANNEL_QUANTITIES).toContain(p.quantity);
		expect(r.quantities).toHaveLength(15);
	});
});

describe("the mock's MIMO TWR state", () => {
	it('carries every member the shell reads, as the protocol names them', async () => {
		const { createControlServer } = await import('./mock/control');
		const { mockSocketFactory } = await import('./mock/socket');
		const { ServiceClient } = await import('./client.svelte');
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({}), 1) });
		client.connect();
		await client.whenOpen();
		const s = await client.request<MimoTwrState>('mimo_twr.state');
		expect(Object.keys(s).sort()).toEqual(STATE_KEYS);
	});
});
