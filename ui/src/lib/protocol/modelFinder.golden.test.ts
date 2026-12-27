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
import { FINDER_PROTECTIONS, isFinderRun, type FinderBurstSpectra, type FinderConfig, type FinderFrf, type FinderLive, type FinderMatrix, type FinderRun, type FinderState } from './modelFinder';
import type { ChannelRow, Event, Request, ResponseOk } from './types';

const DIR = fileURLToPath(new URL('../../../../schema/golden/', import.meta.url));
const FILES = readdirSync(DIR).filter((f) => /_model_finder_.*\.json$/.test(f)).sort();
const readJson = (name: string) => JSON.parse(readFileSync(`${DIR}${name}`, 'utf-8'));
const keys = (o: object) => Object.keys(o).sort();

/** Every member a state carries, as the shell's type names them. */
const STATE_KEYS = ['bursts', 'ceiling', 'clock', 'closing', 'end', 'exposure', 'hold', 'identity', 'model', 'model_problem', 'next', 'part', 'plan', 'playing', 'progress', 'protections', 'record', 'released', 'repeat', 'resonances', 'run_id', 'source', 'state', 'station_class', 'surveys', 'title', 'upcoming'];
const BURST_KEYS = ['asked_db', 'ceiling_s', 'controls', 'drives', 'headroom', 'highest', 'kind', 'level', 'lowered_lines', 'measured_db', 'n', 'outcome', 'over_limit', 'reached_db', 'response_db', 'stages_db', 'time_s', 'verdict', 'worst_expected', 'worst_measured'];

const CLOSING_KEYS = ['after_s', 'again', 'changed_above', 'current_below', 'label', 'may_survey_again', 'message', 'original', 'reading', 'set_aside', 'size', 'stage_db', 'surveys', 'verdict'];

const row = (index: number, role: ChannelRow['role']) => ({ index, role, enabled: true, description: `${role} ${index}` }) as unknown as ChannelRow;

describe('the Model Finder goldens', () => {
	it('are all here', () => {
		expect(FILES).toEqual([
			'event_model_finder_aborted.json',
			'event_model_finder_came_back.json',
			'event_model_finder_earlier_hold.json',
			'event_model_finder_failed.json',
			'event_model_finder_finished.json',
			'event_model_finder_gauge_ended.json',
			'event_model_finder_gauge_held.json',
			'event_model_finder_hold_open.json',
			'event_model_finder_next.json',
			'event_model_finder_playing.json',
			'event_model_finder_status.json',
			'event_model_finder_typed_ceiling.json',
			...['arm', 'burst', 'configure', 'frf', 'frf_matrix', 'live', 'release', 'set_ceiling', 'set_protection', 'start', 'stop', 'survey_again', 'type_ceiling'].map((m) => `request_model_finder_${m}.json`),
			'response_error_model_finder_hold_not_recorded.json',
			'response_error_model_finder_simulator_only.json',
			'response_model_finder_burst.json',
			'response_model_finder_frf.json',
			'response_model_finder_frf_matrix.json',
			'response_model_finder_live.json',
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

	it('a run held for an earlier hold has driven nothing and may only go on', () => {
		const s = readJson('event_model_finder_earlier_hold.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		expect([s.state, s.hold?.what, s.hold?.part, s.hold?.actions, s.exposure.driven_s]).toEqual(['held', 'earlier_hold', 'noise', ['continue'], 0]);
	});

	it('a finished run names the stored model and its hash', () => {
		const s = readJson('event_model_finder_finished.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		expect(s.state).toBe('finished');
		expect(s.model?.content_hash).toMatch(/^sha256:/);
		expect(s.model?.folder).toMatch(/model$/);
		expect(keys(s.closing!)).toEqual(CLOSING_KEYS);
		expect(s.end?.reason).toBe('ended_at_hold');
		expect(isFinderRun({ run_id: null, state: 'none' } as FinderState)).toBe(false);
	});

	it('a run surveyed again keeps the reading it ended with beside each later one', () => {
		const s = readJson('event_model_finder_came_back.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		expect(keys(s.closing!)).toEqual(CLOSING_KEYS);
		expect([s.closing!.verdict, s.closing!.original?.verdict, s.closing!.may_survey_again]).toEqual(['came_back', 'different', false]);
		expect(s.closing!.again.map((a) => a.verdict)).toEqual(['different', 'current']);
		for (const a of s.closing!.again) for (const k of ['by', 'ceiling_s', 'label', 'message', 'reading', 'since_run_s', 'size', 'stage_db', 'started_unix', 'time_s', 'verdict']) expect(a).toHaveProperty(k);
		expect(s.surveys.filter((x) => x.part === 'survey_again')).toHaveLength(2);
	});

	it('a burst that plays says where it is, and the one to come what it is predicted to do', () => {
		const s = readJson('event_model_finder_playing.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		expect(keys(s.playing!)).toEqual(['asked_db', 'burst_frames', 'burst_frames_planned', 'ceiling_s', 'frames', 'frames_planned', 'held', 'highest', 'kind', 'level_db', 'predicted', 'response_db', 'settling', 'stage', 'stages_db', 'time_s']);
		expect(s.next).toBeNull();
		const n = readJson('event_model_finder_next.json').data as FinderRun;
		expect(n.playing).toBeNull();
		expect(keys(n.next!)).toEqual(['asked_db', 'drives', 'gauges', 'kind', 'lowered_lines', 'notches', 'ratings', 'refused', 'response_db']);
		// each level still to come has the same, a survey none
		for (const r of n.plan.rows) expect(r.predicted ? keys(r.predicted) : null).toEqual(r.part === 'level' ? keys(n.next!) : null);
		expect(keys(n.next!.notches[0])).toEqual(['by', 'channel', 'depth_db', 'from_hz', 'hz', 'to_hz']);
		expect(n.upcoming[0]).toEqual({ asked_db: n.next!.asked_db, response_db: n.next!.response_db, kind: n.next!.kind });
		expect(keys(n.clock)).toEqual(['driven_s', 'elapsed_s', 'left_s', 'started_unix']);
	});

	it('a run whose first survey could not be used ends by name', () => {
		const s = readJson('event_model_finder_failed.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		expect([s.end?.outcome, s.end?.reason, s.model, s.bursts.length]).toEqual(['failed', 'poor_coherence', null, 0]);
		expect(keys(s.end!)).toEqual(['at_unix', 'by', 'emergency_stop', 'hold', 'left_out', 'message', 'outcome', 'part', 'reason', 'stopped_at']);
		expect(s.end!.part).toBe('opening_survey_1');
	});

	it('a control gauge that fell holds the run and ends its climb by name', () => {
		const held = readJson('event_model_finder_gauge_held.json').data as FinderRun;
		expect(keys(held)).toEqual(STATE_KEYS);
		expect([held.hold?.what, held.hold?.actions]).toEqual(['control_gauge', ['continue', 'end_climb']]);
		const ended = readJson('event_model_finder_gauge_ended.json').data as FinderRun;
		expect([ended.end?.outcome, ended.end?.reason, ended.end?.hold, ended.closing?.set_aside[0].channel]).toEqual(['climb_ended', 'control_gauge', null, 1]);
	});

	it('an end names what it broke off, with its length, its highest reading and who ended it', () => {
		const s = readJson('event_model_finder_aborted.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		const out = s.end!.left_out!;
		expect(keys(out)).toEqual(['asked_db', 'burst', 'by', 'ended_by', 'highest', 'message', 'part', 'time_s']);
		const last = s.bursts.at(-1)!;
		expect([out.burst, out.asked_db, out.time_s, out.highest]).toEqual([last.n, last.asked_db, last.time_s, last.highest]);
		expect([last.outcome.what, last.verdict, last.controls[0].measured_rms]).toEqual(['stopped', null, null]);
	});

	it('an end names the hold it leaves open, and whether the register has it', () => {
		const s = readJson('event_model_finder_hold_open.json').data as FinderRun;
		expect(keys(s)).toEqual(STATE_KEYS);
		expect(s.end?.hold).toEqual({ what: 'burst_over_limit', part: 'climb', recorded: false });
		expect(readJson('response_error_model_finder_hold_not_recorded.json').error.reason).toBe('model_hold_not_recorded');
	});

	it('the running response is on one list of lines', () => {
		const l = readJson('response_model_finder_live.json').result as FinderLive;
		expect(l.what).toBe('burst');
		for (const v of [l.asked, l.predicted, l.measured, l.limit]) expect(v).toHaveLength(l.frequency_hz.length);
	});

	it('every pair at once is a value to each point of each gauge, drive and level', () => {
		const m = readJson('response_model_finder_frf_matrix.json').result as FinderMatrix;
		for (const l of m.levels) expect(l.magnitude.map((g) => g.map((d) => d.length))).toEqual(m.gauges.map(() => m.drives.map(() => m.frequency_hz.length)));
	});

	it('the spectra and the responses are on one list of lines each', () => {
		const b = readJson('response_model_finder_burst.json').result as FinderBurstSpectra;
		for (const v of [b.asked, b.predicted, b.measured, b.limit]) expect(v).toHaveLength(b.frequency_hz.length);
		const f = readJson('response_model_finder_frf.json').result as FinderFrf;
		expect(f.levels.map((l) => l.level_db)).toEqual([null, -6, -3]);
		for (const l of f.levels) expect(l.magnitude).toHaveLength(f.frequency_hz.length);
		for (const x of f.surveys) expect(x.magnitude).toHaveLength(f.frequency_hz.length);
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
		expect(keys(res.state.clock)).toEqual(keys(real.clock));
		expect(Object.keys(mock.methods)).toEqual(expect.arrayContaining(['model_finder.live', 'model_finder.frf_matrix']));
	});
});
