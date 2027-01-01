/** The Calibrate store against a fake control service: what it sends, and what it shows of the answers. */
import { describe, expect, it } from 'vitest';
import { CalibrateStore, defaultDraft, draftProblem, loadDraft, toSetup, type CalibrateClient } from './calibrateStore.svelte';

type Handler = (d: Record<string, unknown>) => void;

function fake(answers: Record<string, unknown | Error> = {}) {
	const sent: [string, unknown][] = [];
	const handlers = new Map<string, Handler>();
	const client = {
		request: async (method: string, params?: unknown) => {
			sent.push([method, params ?? {}]);
			const a = answers[method];
			if (a instanceof Error) throw a;
			return a ?? { run_id: null, state: 'none' };
		},
		on: (topic: string, fn: Handler) => {
			handlers.set(topic, fn);
			return () => handlers.delete(topic);
		}
	} as unknown as CalibrateClient;
	return { client, sent, emit: (t: string, d: unknown) => handlers.get(t)?.(d as Record<string, unknown>) };
}

const running = { run_id: 'calibrate-0001', mode: 'calibrate', state: 'running', waiting: { kind: 'acknowledgment', statements: ['a', 'b'] }, step: 0, steps: 10 };

describe('the Calibrate setup', () => {
	it('names its operator for a record, not for a quick check, and sends numbers as numbers', () => {
		const d = { ...defaultDraft(), operator: ' ', ambient_c: '22.5', warm_up_min: 'x' };
		expect(draftProblem(d)).toMatch(/operator/);
		expect(draftProblem({ ...d, mode: 'quick_check' })).toMatch(/warm-up/);
		expect(draftProblem({ ...d, operator: 'K', warm_up_min: '30' })).toBeNull();
		expect(toSetup({ ...d, operator: ' K ', warm_up_min: '30', meter: '' })).toEqual({ mode: 'calibrate', operator: 'K', ambient_c: 22.5, warm_up_min: 30 });
	});

	it('reads a kept draft, and falls back to the default on anything it cannot read', () => {
		expect(loadDraft('{"mode":"verify","operator":"K"}')).toMatchObject({ mode: 'verify', operator: 'K', meter: '' });
		expect(loadDraft('{"mode":"other"}').mode).toBe('calibrate');
		expect(loadDraft('not json')).toEqual(defaultDraft());
	});
});

describe('the Calibrate store', () => {
	it('configures then starts, and follows the state the service sends', async () => {
		const f = fake({ 'calibrate.configure': { ...running, state: 'configured', waiting: null }, 'calibrate.start': running });
		const s = new CalibrateStore(f.client, { local: null });
		s.draft = { ...defaultDraft(), operator: 'K' };
		expect(await s.begin()).toBe(true);
		expect(f.sent.map((x) => x[0])).toEqual(['calibrate.configure', 'calibrate.start']);
		expect(f.sent[0][1]).toEqual({ mode: 'calibrate', operator: 'K' });
		expect(s.run?.state).toBe('running');
		expect(s.isLive).toBe(true);
		f.emit('calibrate.state', { ...running, state: 'finished', waiting: { kind: 'finished' } });
		expect(s.run?.state).toBe('finished');
		expect(s.isLive).toBe(false);
	});

	it('does not start when the configure is refused, and says why', async () => {
		const err = Object.assign(new Error('the meter is not connected'), { code: 'refused' });
		const f = fake({ 'calibrate.configure': err });
		const s = new CalibrateStore(f.client, { local: null });
		s.draft = { ...defaultDraft(), operator: 'K' };
		expect(await s.begin()).toBe(false);
		expect(f.sent.map((x) => x[0])).toEqual(['calibrate.configure']);
		expect(s.refusal?.message).toMatch(/meter is not connected/);
		expect(s.busy).toBeNull();
	});

	it('sends the acknowledgment, the review, the limits and a manual reading as the service takes them', async () => {
		const f = fake({ 'instrument.action': { answer: null } });
		const s = new CalibrateStore(f.client, { local: null });
		s.draft = { ...defaultDraft(), meter: 'bench meter' };
		await s.acknowledge(['a', 'b']);
		await s.review(false);
		await s.limits('X-100', 0.05, 0.01);
		await s.enterReading(1.25);
		await s.stop();
		await s.abort();
		expect(f.sent).toEqual([
			['calibrate.acknowledge', { statements: ['a', 'b'] }],
			['calibrate.review', { accept: false }],
			['calibrate.limits', { product: 'X-100', pct_reading: 0.05, pct_range: 0.01 }],
			['instrument.action', { instrument: 'bench meter', command: 'enter', args: { value: 1.25 } }],
			['calibrate.stop', {}],
			['calibrate.abort', {}]
		]);
	});

	it('reads the state and the records on sync, and says when it could not', async () => {
		const f = fake({ 'calibrate.records': { records: [], simulated: [], unusable: [] } });
		const s = new CalibrateStore(f.client, { local: null });
		await s.sync();
		expect(s.syncError).toBeNull();
		expect(s.run).toBeNull();
		expect(s.records?.records).toEqual([]);
		const g = fake({ 'calibrate.state': new Error('timed out') });
		const t = new CalibrateStore(g.client, { local: null });
		await t.sync();
		expect(t.syncError).not.toBeNull();
	});

	it('takes the only meter found, and drops a kept choice that is no longer there', async () => {
		const found = { meters: [{ name: 'dmm', title: 'Bench Meter', connected: true }], not_listed: [], outputs: ['A/ao0', 'A/ao1'], bench_meter: false };
		const s = new CalibrateStore(fake({ 'calibrate.choices': found }).client, { local: null });
		s.draft = { ...defaultDraft(), meter: 'BENCH', source: 'B/ao0' };
		expect(await s.scan()).toBe(true);
		expect(s.draft.meter).toBe('dmm');
		expect(s.draft.source).toBe('');
		s.draft.source = 'A/ao1';
		await s.scan();
		expect(s.draft.source).toBe('A/ao1');
	});

	it('leaves the choice open between two meters, and to the bench on the simulator', async () => {
		const m = (name: string) => ({ name, title: null, connected: null });
		const two = { meters: [m('a'), m('b')], not_listed: [], outputs: [], bench_meter: false };
		const s = new CalibrateStore(fake({ 'calibrate.choices': two }).client, { local: null });
		await s.scan();
		expect(s.draft.meter).toBe('');
		const sim = new CalibrateStore(fake({ 'calibrate.choices': { ...two, meters: [m('a')], bench_meter: true } }).client, { local: null });
		await sim.scan();
		expect(sim.draft.meter).toBe('');
	});
});
