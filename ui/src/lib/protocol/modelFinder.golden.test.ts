/**
 * The Model Finder goldens (schema/golden/) through the shell's codec, types and setup rules. The
 * files are read from the folder itself, so a golden added there fails here until it is read.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { canonical } from '$lib/acquire/mimo/mimoSetup';
import { fromFinderConfig, toFinderConfig } from '$lib/acquire/modelfinder/finderSetup';
import { decodeFrame, encodeFrame } from './codec';
import { FINDER_PROTECTIONS, isFinderRun, type FinderBurstSpectra, type FinderConfig, type FinderFrf, type FinderRun, type FinderState } from './modelFinder';
import type { ChannelRow, Event, Request, ResponseOk } from './types';

const DIR = fileURLToPath(new URL('../../../../schema/golden/', import.meta.url));
const FILES = readdirSync(DIR).filter((f) => /_model_finder_.*\.json$/.test(f)).sort();
const readJson = (name: string) => JSON.parse(readFileSync(`${DIR}${name}`, 'utf-8'));
const keys = (o: object) => Object.keys(o).sort();

/** Every member a state carries, as the shell's type names them. */
const STATE_KEYS = ['bursts', 'ceiling', 'closing', 'end', 'exposure', 'hold', 'model', 'model_problem', 'part', 'plan', 'progress', 'protections', 'record', 'repeat', 'resonances', 'run_id', 'source', 'state', 'station_class', 'surveys', 'title'];
const BURST_KEYS = ['asked_db', 'ceiling_s', 'controls', 'drives', 'headroom', 'kind', 'lowered_lines', 'n', 'outcome', 'reached_db', 'response_db', 'stages_db', 'time_s', 'verdict', 'worst_expected', 'worst_measured'];

const row = (index: number, role: ChannelRow['role']) => ({ index, role, enabled: true, description: `${role} ${index}` }) as unknown as ChannelRow;

describe('the Model Finder goldens', () => {
	it('are all here', () => {
		expect(FILES).toEqual([
			'event_model_finder_finished.json',
			'event_model_finder_status.json',
			...['arm', 'burst', 'configure', 'frf', 'release', 'set_ceiling', 'set_protection', 'start', 'stop'].map((m) => `request_model_finder_${m}.json`),
			'response_error_model_finder_simulator_only.json',
			'response_model_finder_burst.json',
			'response_model_finder_frf.json',
			'response_model_finder_validate.json'
		]);
	});

	it('decode through the codec and encode back the same', () => {
		for (const f of FILES) {
			const text = readFileSync(`${DIR}${f}`, 'utf-8');
			expect(JSON.parse(encodeFrame(decodeFrame(text) as Request | ResponseOk | Event) as string), f).toEqual(JSON.parse(text));
		}
	});

	it("the configure request's setup opens in the draft and goes out the same", () => {
		const c = readJson('request_model_finder_configure.json').params.config as FinderConfig;
		const rows = [row(1, 'control'), row(2, 'control'), row(3, 'monitor'), row(4, 'drive'), row(5, 'drive')];
		const d = fromFinderConfig(c);
		const out = toFinderConfig(d, rows, d.tests.map((t) => t.held!.reference));
		// every member that came in goes out as it was; what was left to the service is now stated
		expect(out.series).toEqual(c.series);
		expect(out.identity).toEqual(c.identity);
		expect(out.estimation).toEqual(c.estimation);
		expect(out.channels.controls).toEqual(c.channels.controls);
		expect(out.channels.limits).toEqual(c.channels.limits);
		expect(out.channels.drives.map((x) => [x.channel, x.ceiling_vrms])).toEqual([[4, 2], [5, 2]]);
		expect(out.levels).toMatchObject(c.levels!);
		expect([out.title, out.operator, out.article]).toEqual([c.title, c.operator, c.article]);
		const again = fromFinderConfig(out);
		expect(canonical(toFinderConfig(again, rows, again.tests.map((t) => t.held!.reference)))).toBe(canonical(out));
	});

	it('a held run carries every member the shell reads, and the words a person may give', () => {
		const s = readJson('event_model_finder_status.json').data as FinderRun;
		expect(isFinderRun(s)).toBe(true);
		expect(keys(s)).toEqual(STATE_KEYS);
		for (const b of s.bursts) expect(keys(b)).toEqual(BURST_KEYS);
		expect(s.state).toBe('held');
		expect(s.hold?.what).toBe('abrupt');
		expect(s.hold?.actions).toEqual(['continue', 'end_climb']);
		expect(s.bursts.at(-1)?.verdict?.what).toBe('abrupt');
		expect(keys(s.protections)).toEqual([...FINDER_PROTECTIONS].sort());
	});

	it('a finished run names the stored model and its hash', () => {
		const s = readJson('event_model_finder_finished.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		expect(s.state).toBe('finished');
		expect(s.model?.content_hash).toMatch(/^sha256:/);
		expect(s.model?.folder).toMatch(/model$/);
		expect(s.closing?.label).toBeTruthy();
		expect(isFinderRun({ run_id: null, state: 'none' } as FinderState)).toBe(false);
	});

	it('the spectra and the responses are on one list of lines each', () => {
		const b = readJson('response_model_finder_burst.json').result as FinderBurstSpectra;
		for (const v of [b.asked, b.predicted, b.measured, b.limit]) expect(v).toHaveLength(b.frequency_hz.length);
		const f = readJson('response_model_finder_frf.json').result as FinderFrf;
		expect(f.levels.map((l) => l.level_db)).toEqual([null, -6, -3]);
		for (const l of f.levels) expect(l.magnitude).toHaveLength(f.frequency_hz.length);
	});
});

describe("the mock's Model Finder state", () => {
	it('carries every member the shell reads, as the protocol names them', async () => {
		const { createModelFinderMock } = await import('./mock/modelFinder');
		const rows = [row(1, 'control'), row(2, 'control'), row(3, 'monitor'), row(4, 'drive'), row(5, 'drive')];
		const mock = createModelFinderMock({ speed: 1, own: () => {}, otherRun: () => null, broadcast: () => {}, rows: () => rows, station: () => ({ source: 'SIM', ref: { kind: 'sim', class: 'sim', devices: [] } }) as never, clientName: () => 'A. Operator', recordFolder: (id) => `/data/${id}` });
		const { config } = readJson('request_model_finder_configure.json').params;
		const res = mock.methods['model_finder.configure']({ config }, {} as never) as { state: FinderRun };
		expect(keys(res.state)).toEqual(STATE_KEYS);
		const real = readJson('event_model_finder_status.json').data as FinderRun;
		expect(keys(res.state.plan)).toEqual(keys(real.plan));
		expect(keys(res.state.plan.rows[0])).toEqual(keys(real.plan.rows[0]));
		expect(keys(res.state.exposure)).toEqual(keys(real.exposure));
		expect(keys(res.state.progress)).toEqual(keys(real.progress));
	});
});
