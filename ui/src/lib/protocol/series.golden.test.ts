/**
 * The series goldens (schema/golden/series/) through the shell's codec and types. The frames are
 * written by the runner's own test, so the Rust, Python and TypeScript sides read the same ones; a
 * frame added there is checked here without a list to update.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { decodeFrame, encodeFrame } from './codec';
import type { Event, Request, ResponseErr, ResponseOk } from './types';
import { SERIES_CHOICES, SERIES_RULES, SERIES_TOPIC, type SeriesChoice, type SeriesCurves, type SeriesPastStop, type SeriesProposal, type SeriesWhole, type SeriesLoadParams, type SeriesRecord, type SeriesReleaseParams, type SeriesSignParams, type SeriesStatus } from './series';

const DIR = fileURLToPath(new URL('../../../../schema/golden/', import.meta.url));
const text = (name: string) => readFileSync(`${DIR}${name}`, 'utf-8');
const frame = <T>(name: string) => decodeFrame(text(`series/${name}.json`)) as T;
const NAMES = readdirSync(`${DIR}series`).map((f) => f.replace('.json', '')).sort();

/** Every member of the type and no other: a member added to it fails to compile here. */
const keysOf = <T extends object>(keys: Record<keyof T, true>) => Object.keys(keys).sort();
const STATUS = keysOf<SeriesStatus>({
	state: true, name: true, digest: true, step: true, steps: true, runs: true, stops: true, model: true, untouched: true, stop: true, to_sign: true,
	started_unix: true, started_by: true, signatures: true, folder: true, check_s: true, run_id: true, takes: true, given: true, tests: true, outcome: true, same_person: true
});

const statuses = (): [string, SeriesStatus][] => [
	['response_load', frame<ResponseOk<SeriesStatus>>('response_load').result],
	['response_status', frame<ResponseOk<SeriesStatus>>('response_status').result],
	['event_changed', frame<Event<SeriesStatus>>('event_changed').data]
];

describe('Series goldens', () => {
	for (const name of NAMES) {
		it(`${name} decodes and re-encodes as the same frame`, () => {
			const whole = JSON.parse(text(`series/${name}.json`));
			const message = decodeFrame(text(`series/${name}.json`));
			expect(message).toEqual(whole);
			expect(JSON.parse(encodeFrame(message) as string)).toEqual(whole);
		});
	}

	it('hold a status with the members of its type', () => {
		for (const [name, s] of statuses()) {
			expect(Object.keys(s).sort(), name).toEqual(STATUS);
			for (const step of s.steps) expect(Object.keys(step).sort(), name).toEqual(['by', 'detail', 'index', 'state', 'step', 'test']);
		}
		expect(frame<Event<SeriesStatus>>('event_changed').topic).toBe(SERIES_TOPIC);
	});

	it('send the words being signed, one for each term and each test', () => {
		const [, loaded] = statuses()[0];
		expect(loaded.to_sign?.phase).toBe('series');
		expect(loaded.to_sign?.terms.map((t) => [t.term, t.test])).toEqual([['on_drifted', null], ['on_compared', null], ['two_people', null], ['start_mode', 'A']]);
		for (const t of loaded.to_sign?.terms ?? []) expect(t.words.length).toBeGreaterThan(40);
		const sign = frame<Request<SeriesSignParams>>('request_sign').params;
		expect(sign.digest).toBe(loaded.to_sign?.digest);
		expect(sign.operator).toBeTruthy();
	});

	it('stop with a rule and releases the types know, and release with one of them', () => {
		const stop = frame<Event<SeriesStatus>>('event_changed').data.stop;
		expect(stop?.rule).toBe('before_changed');
		expect(stop?.saw?.outcome).toBe('checked');
		const release = frame<Request<SeriesReleaseParams>>('request_release').params;
		expect(stop?.choices).toContain(release.choice);
		expect(release.reason).toBeTruthy();
		expect(release.operator).toBeTruthy();
	});

	it('list the releases from the most cautious to the least, in the order of the type', () => {
		const rules = JSON.parse(text('series_rules.json')) as { rule: string; choices: SeriesChoice[] }[];
		for (const { rule, choices } of rules) {
			const places = choices.map((c) => SERIES_CHOICES.indexOf(c));
			expect(places, rule).toEqual([...places].sort((a, b) => a - b));
		}
	});

	it('hold an agent\u2019s proposal, the series whole and both curves with the members of their types', () => {
		const proposed = frame<ResponseOk<SeriesStatus>>('response_propose').result.stop?.proposals ?? [];
		expect(Object.keys(proposed[0]).sort()).toEqual(keysOf<SeriesProposal>({ seq: true, by: true, at_unix: true, choice: true, reason: true }));
		const whole = frame<ResponseOk<SeriesWhole>>('response_read').result;
		expect(Object.keys(whole).sort()).toEqual(keysOf<SeriesWhole>({ digest: true, given: true, terms: true, signatures: true, model: true, tests: true, stops: true, folder: true, path: true }));
		expect(Object.keys(whole.stops[0]).sort()).toEqual(
			keysOf<SeriesPastStop>({ seq: true, at_unix: true, rule: true, step: true, kind: true, test: true, did: true, saw: true, choices: true, proposals: true, release: true })
		);
		expect(whole.stops[0].proposals.map((p) => p.put_aside_by)).toEqual(['A. Engineer', null]);
		expect(whole.stops[0].release).toMatchObject({ by: 'A. Engineer', seat: 'Station 1', proposal: whole.stops[0].proposals[1].seq });
		const curves = frame<ResponseOk<SeriesCurves>>('response_read_test').result;
		expect(Object.keys(curves).sort()).toEqual(keysOf<SeriesCurves>({ test: true, revision: true, changes: true, gauges: true }));
		for (const g of curves.gauges) expect([g.issued.length, g.tailored?.length]).toEqual([g.frequency_hz.length, g.frequency_hz.length]);
	});

	it('name every rule and release the runner has, in its order', () => {
		const rules = JSON.parse(text('series_rules.json')) as { rule: string; choices: string[] }[];
		expect(rules.map((r) => r.rule)).toEqual([...SERIES_RULES]);
		expect(new Set(rules.flatMap((r) => r.choices))).toEqual(new Set(SERIES_CHOICES));
	});

	it('load by a folder, keep a record in order and refuse an agent by name', () => {
		expect(Object.keys(frame<Request<SeriesLoadParams>>('request_load').params)).toEqual(['path']);
		const record = frame<ResponseOk<SeriesRecord>>('response_record').result;
		const numbers = record.entries.map((e) => e.seq);
		expect(numbers).toEqual([...numbers].sort((a, b) => a - b));
		expect(numbers.at(-1)).toBe(record.last);
		expect(frame<ResponseErr>('response_sign_refused').error).toMatchObject({ code: 'refused', reason: 'person_only' });
	});
});
