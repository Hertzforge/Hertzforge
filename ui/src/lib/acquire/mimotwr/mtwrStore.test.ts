/**
 * The MIMO TWR store over the real client and codec, against the mock control service: the
 * catalog of the twr_mimo world with a law refused for the setup's shape, a reference set imported
 * and refused, a run from identification through the prediction and the ladder to a pass and its
 * repeats, a hold on a tall setup answered both ways, an envelope abort and a limit trip in plain
 * words naming the channel, a law file not checked refused on a hardware station, and a law whose
 * record cap the setup is over.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer, type ControlServerOptions } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { MIMO_TWR_TOPICS, type MimoTwrData } from '$lib/protocol/mimoTwr';
import type { ChannelRow, SpectrumView } from '$lib/protocol/types';
import { AcquireState } from '../store.svelte';
import { MimoTwrStore, widenedGateMin } from './mtwrStore.svelte';
import { endWords, gateWords } from './mtwrWords';
import { assignColumn, fromMtwrConfig, mtwrSectionOf, setInputRole } from './mtwrSetup';

const until = async (cond: () => boolean, ms = 10000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error('timed out waiting');
		await new Promise((r) => setTimeout(r, 5));
	}
};

function row(index: number, role: ChannelRow['role']): ChannelRow {
	return { index, enabled: true, description: `${role} ${index}`, role, physical: null, interface: 'single_ended', iepe_bias_v: null, units: role === 'drive' ? 'V' : 'g', sensitivity_mv_per_eu: role === 'drive' ? 1000 : 100, range_max: 10, polarity: 'positive', control_group: null, abort: { enabled: false } } as unknown as ChannelRow;
}

async function screen(options: ControlServerOptions = {}, controls = 2, drives = 2, monitors = 1) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 40, ...options }), 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	acq.rows = [
		...Array.from({ length: controls }, (_, i) => row(i + 1, 'control')),
		...Array.from({ length: drives }, (_, i) => row(controls + i + 1, 'drive')),
		...Array.from({ length: monitors }, (_, i) => row(controls + drives + i + 1, 'monitor'))
	];
	expect(await acq.applyTable()).toBe(true);
	const mt = new MimoTwrStore(acq, { local: null, checkDelayMs: 0 });
	await mt.sync();
	for (const x of mt.setup.drives) x.ceiling_vpk = 6;
	return { client, acq, mt };
}

async function withReference(mt: MimoTwrStore, name = 'road_4096hz_4col') {
	expect(await mt.importReference(`/data/${name}`)).toBe(true);
	expect(mt.setup.fs_hz).toBe(4096);
	// the set's columns are named for no channel here: each is given by hand
	mt.setup.controls.forEach((c, k) => assignColumn(mt.setup, mt.setup.reference.columns[k].column, c.channel));
}

async function apply(mt: MimoTwrStore) {
	await mt.checkSetup();
	expect(mt.check?.errors).toEqual([]);
	expect(mt.actions.apply.reason).toBeNull();
	expect(await mt.apply()).toBe(true);
}

describe('the MIMO TWR store', () => {
	it('lists what the service says holds Start, each with what to do, and not again among the warnings', async () => {
		const { mt } = await screen();
		await withReference(mt);
		await apply(mt);
		// the mock service sends no list: the shell reads the station itself
		expect(mt.startWaits).toEqual(['Choose the simulated structure MIMO TWR is played on, under Configure.']);
		const rate = `The simulator's structure "a" plays at 8192 Hz; the run asks 4096 Hz.`;
		const rows = `The simulator's structure "a" has 4 responses and 4 drives; the table has 3 enabled inputs and 2 drives. Enable that many rows.`;
		const waits = [rows, rate].map((message) => ({ reason: 'arm_refused', message }));
		mt.check = { ...mt.check!, start_waits: waits, warnings: waits.map((w) => ({ ...w, field: 'station.simulator' })) } as unknown as typeof mt.check;
		const fix = 'Choose another structure under Configure, or change the setup to fit this one.';
		// every structure plays at the one rate, so another would not do: the reference is what changes
		const how = "The rate is the reference's own: take a reference at 8192 Hz under Reference & Conditioning.";
		expect(mt.startWaits).toEqual([`${rows} ${fix}`, `${rate} ${how}`]);
		expect(mt.fieldWarnings).toEqual({});
		expect(mt.actions.start).toEqual({ visible: true, enabled: false, reason: '2 things hold Start, each listed with what to do.' });
		// a check of another table or station is not believed: the shell's own reading stands until the next
		mt.checkedKey = '';
		expect(mt.startWaits).toEqual(['Choose the simulated structure MIMO TWR is played on, under Configure.']);
	});

	it("lists the twr_mimo world's laws, and refuses one for the setup's shape in plain words", async () => {
		const { mt } = await screen({}, 2, 4);
		expect(mt.laws?.map((l) => l.id)).toEqual(['matrix', 'gradient', 'paired']);
		expect(mt.offeredLaws.map((l) => l.id)).toEqual(['matrix', 'gradient']);
		expect(mt.refusedLaws.map((r) => [r.law.id, r.why])).toEqual([['paired', 'Not for fewer controls than drives: paired does not accept that shape.']]);
		expect(mt.setup.law.id).toBe('matrix');
		mt.chooseLaw('paired');
		expect(mt.setup.law.id).toBe('matrix');
	});

	it("imports a reference set, offers its columns, and says why a set is refused", async () => {
		const { mt } = await screen();
		expect(mt.fieldErrors['reference.sha256']).toEqual(['Import the reference set.']);
		expect(await mt.importReference('/data/road_4096hz_4col')).toBe(true);
		expect(mt.reference?.columns.length).toBe(4);
		// no column is named for a channel, so none is given one by its place
		expect(mt.setup.reference.columns.map((c) => c.channel)).toEqual([null, null, null, null]);
		expect(mt.fieldErrors['reference.columns']?.[0]).toMatch(/no reference column/);
		expect(await mt.importReference('/data/road_nonfinite')).toBe(false);
		expect(mt.refusal?.message).toBe('Column rear_z holds a value that is not a finite number at frame 1204.');
		expect(await mt.importReference('relative/path')).toBe(false);
		expect(mt.refusal?.reason).toBe('bad_params');
	});

	it('ends what a seed said of its reference set when another is imported over it', async () => {
		const { mt } = await screen();
		await withReference(mt);
		mt.setup.title = 'Road Record, revision A';
		mt.setup.record = { ...mt.setup.record, document: 'Road Record', clause: 'revision A' };
		mt.setup.reference.brought = { title: mt.setup.title, document: 'Road Record', clause: 'revision A', sha256: 'e'.repeat(64) };
		mt.setup.reference.sha256 = 'e'.repeat(64);
		expect(await mt.importReference('/data/road_4096hz_4col')).toBe(true);
		expect(mt.wire).toMatchObject({ title: 'MIMO TWR', specification: null });
		expect(mt.replacedBy).toMatch(/another reference set/);
	});

	it("sends the run record's operator and article, as MIMO Shock's and TWR's do, and reads them back", async () => {
		const { mt } = await screen();
		await withReference(mt);
		expect(mtwrSectionOf('operator')).toBe('record');
		expect(mtwrSectionOf('article')).toBe('record');
		mt.setup.record = { operator: 'J. Operator', article: 'Bracket', notes: '', document: 'Test Method 516', clause: '4.2', streams: true };
		await apply(mt);
		expect(mt.served?.config?.operator).toBe('J. Operator');
		expect(mt.served?.config?.article).toBe('Bracket');
		expect(mt.served?.config?.specification).toEqual({ document: 'Test Method 516', clause: '4.2' });
		const back = fromMtwrConfig(mt.served!.config!).record;
		expect([back.operator, back.article]).toEqual(['J. Operator', 'Bracket']);
	});

	it('runs a square setup: identification, the prediction, the ladder with falling errors, a pass and its repeats', async () => {
		const { mt, client } = await screen();
		const frames: MimoTwrData[] = [];
		client.on(MIMO_TWR_TOPICS.data, (d) => frames.push(d as unknown as MimoTwrData));
		await client.request('mimo_twr.subscribe', { rate_hz: 5, plots: [{ id: 'err', quantity: 'control_error' }] });
		await withReference(mt);
		mt.setup.ladder.rungs_db = [-6, 0];
		mt.setup.ladder.repeats = { kind: 'count', count: 2, duration_s: 60 };
		await apply(mt);
		expect(await mt.start()).toBe(true);
		await until(() => mt.status?.state === 'review');
		expect(mt.status?.prediction?.held).toBe(false);
		expect(await mt.proceed()).toBe(true);
		await until(() => mt.status?.state === 'finished', 20000);
		expect(mt.status?.end?.outcome).toBe('completed');
		await mt.loadPlays(mt.status!.run_id);
		const plays = mt.plays.filter((p) => p.kind === 'play');
		expect(plays.length).toBeGreaterThan(1);
		const first = plays
			.filter((p) => p.rung === 0)
			.map((p) => {
				// A whole play always has its global error; only one cut short has none.
				expect(p.verdict.global_rms_error_pct).not.toBeNull();
				return p.verdict.global_rms_error_pct as number;
			});
		expect(first[first.length - 1]).toBeLessThan(first[0]);
		expect(mt.plays.filter((p) => p.kind === 'repeat').length).toBe(2);
		// the last play's error by frequency: its controls about a flat target, no bounds drawn
		const error = frames.at(-1)!.plots[0].views[0] as SpectrumView;
		expect(error.title).toBe('Control Error');
		expect(error.series.map((s) => s.name)).toEqual(['Control 1', 'Control 2', 'Target']);
	});

	it('holds a tall setup on its prediction, and goes on once every held control is answered, either way', async () => {
		const { mt } = await screen({}, 4, 2);
		await withReference(mt);
		await apply(mt);
		expect(await mt.start()).toBe(true);
		await until(() => mt.status?.state === 'held');
		const held = mt.heldControls.map((c) => c.channel);
		expect(held.length).toBe(2);
		expect(mt.own.resolve.enabled).toBe(false);
		expect(mt.own.resolve.reason).toBe(`Choose for control ${held[0]}: judge it against the reachable reference, or widen its gate.`);
		expect(mt.actions.reset.enabled).toBe(true);
		mt.choose(held[0], 'judge_reachable');
		mt.choose(held[1], 'widen_tolerance', 1);
		expect(mt.own.resolve.reason).toMatch(/widened gate must be over its [\d.]+ % out of reach/);
		// the gate the engine takes is over the two parts together, not the unreachable part alone
		const c = mt.heldControls[1];
		mt.choose(held[1], 'widen_tolerance', Math.ceil(c.unreachable_pct));
		expect(mt.own.resolve.enabled).toBe(false);
		const need = widenedGateMin(c);
		mt.choose(held[1], 'widen_tolerance', need);
		expect(await mt.resolveHold()).toBe(true);
		expect(mt.status?.state).toBe('review');
		expect(mt.log.some((e) => e.text.includes('judged against the reachable reference'))).toBe(true);
	});

	it('passes a held control within its widened gate, and completes the run', async () => {
		const { mt } = await screen({}, 4, 2);
		await withReference(mt);
		mt.setup.ladder.rungs_db = [-6, 0];
		await apply(mt);
		await mt.start();
		await until(() => mt.status?.state === 'held');
		const [first, second] = mt.heldControls;
		const unreachable = second.unreachable_pct;
		mt.choose(first.channel, 'judge_reachable');
		mt.choose(second.channel, 'widen_tolerance', 40);
		expect(await mt.resolveHold()).toBe(true);
		expect(await mt.proceed()).toBe(true);
		await until(() => mt.status?.state === 'finished', 20000);
		await mt.loadPlays(mt.status!.run_id);
		const last = mt.plays[mt.plays.length - 1].verdict.controls.find((c) => c.channel === second.channel)!;
		// the widened control's error falls to what no drive can reach, not to its new gate
		expect(last.rms_error_pct).toBeLessThan(unreachable + 1);
		expect(last.passed).toBe(true);
		expect(mt.status?.end?.outcome).toBe('completed');
	});

	it('judges a tall setup against the reachable reference without holding when the setup says so', async () => {
		const { mt } = await screen({}, 4, 2);
		await withReference(mt);
		mt.setup.prediction.judge_reachable = true;
		await apply(mt);
		await mt.start();
		await until(() => mt.status?.state === 'review');
		// The prediction says which holds the switch skipped, by its name, and marks those controls over their gate.
		const controls = mt.status?.prediction?.controls ?? [];
		expect(controls.every((c) => c.choice === 'judge_reachable' && !c.held)).toBe(true);
		const skipped = controls.filter((c) => c.note?.includes('prediction.judge_reachable'));
		expect(skipped.length).toBeGreaterThan(0);
		for (const c of skipped) expect(gateWords(c).words).toBe('Over its gate: judged on the reachable reference');
	});

	it("aborts on a control leaving its envelope, and says so naming the control", async () => {
		const { mt } = await screen({ mimoTwrTrip: 'envelope' });
		await withReference(mt);
		mt.setup.ladder.rungs_db = [-6, 0];
		await apply(mt);
		await mt.start();
		await until(() => mt.status?.state === 'review');
		await mt.proceed();
		await until(() => mt.status?.state === 'finished', 20000);
		expect(mt.status?.end?.outcome).toBe('aborted');
		expect(endWords(mt.status!.end, mt.setup.fs_hz)).toMatch(/^Aborted by a Protection\. Control 1 left its envelope's abort band: .* s into the record\.$/);
	});

	it("reports the play's worst excursion on an envelope trip, in the end and the play's row", async () => {
		const { mt } = await screen({ mimoTwrTrip: 'envelope' });
		await withReference(mt);
		mt.setup.ladder.rungs_db = [-6, 0];
		await apply(mt);
		await mt.start();
		await until(() => mt.status?.state === 'review');
		await mt.proceed();
		await until(() => mt.status?.state === 'finished', 20000);
		const w = mt.status?.end?.trip?.worst;
		expect(w).toBeTruthy();
		expect(w!.value / w!.bound).toBeGreaterThanOrEqual(mt.status!.end!.trip!.value / mt.status!.end!.trip!.bound);
		expect(endWords(mt.status!.end, mt.setup.fs_hz)).toMatch(/; the play's worst was .* times the band, on control \d+, .* s into the record\.$/);
		expect(mt.plays.at(-1)?.trip?.worst).toEqual(w);
	});

	it("gives each play's drive rms at full level in its row, and the prediction's three numbers per control", async () => {
		const { mt } = await screen();
		await withReference(mt);
		mt.setup.ladder.rungs_db = [-6, 0];
		await apply(mt);
		await mt.start();
		await until(() => mt.status?.state === 'review');
		for (const c of mt.status!.prediction!.controls) {
			expect(c.untrusted_pct).toBeGreaterThanOrEqual(0);
			expect(c.unreachable_total_pct).toBeCloseTo(Math.hypot(c.unreachable_pct, c.untrusted_pct), 1);
		}
		await mt.proceed();
		await until(() => mt.status?.state === 'finished', 20000);
		expect(mt.plays.length).toBeGreaterThan(0);
		for (const r of mt.plays) expect(r.full_level_drive_rms).toBeGreaterThan(0);
	});

	it('takes a configuration that leaves the tolerances and guards out, at 1 point out and a first drive bound of 2', async () => {
		const { client, mt } = await screen();
		await withReference(mt);
		const config = JSON.parse(JSON.stringify(mt.wire));
		delete config.tolerances;
		delete config.limits;
		const res = await client.request('mimo_twr.configure', { config });
		expect(res).toBeTruthy();
		const back = (await client.request('mimo_twr.config', {})) as { config: { tolerances: { envelope_points_out: number }; limits: { first_drive_ratio: number } } };
		expect(back.config.tolerances.envelope_points_out).toBe(1);
		expect(back.config.limits.first_drive_ratio).toBe(2);
	});

	it('trips on a limit channel over its bound, naming the channel', async () => {
		const { mt } = await screen({ mimoTwrTrip: 'limit' });
		setInputRole(mt.setup, 5, 'limit');
		mt.setup.inputs[0].peak = 2;
		await withReference(mt);
		mt.setup.ladder.rungs_db = [-6, 0];
		await apply(mt);
		await mt.start();
		await until(() => mt.status?.state === 'review');
		await mt.proceed();
		await until(() => mt.status?.state === 'finished', 20000);
		expect(mt.status?.end?.trip?.kind).toBe('limit_peak');
		expect(endWords(mt.status!.end, mt.setup.fs_hz)).toMatch(/Limit channel 5 went over its peak bound/);
	});

	it('refuses to arm a law file not checked on a hardware station, and a setup over a law file\'s record cap', async () => {
		const { client, acq, mt } = await screen({ niReal: true });
		await client.request('station.select', { kind: 'ni', devices: ['cDAQ1Mod1', 'cDAQ1Mod2'] });
		await acq.sync();
		acq.rows = [
			{ ...row(1, 'control'), physical: { device: 'cDAQ1Mod1', channel: 'ai0' } },
			{ ...row(2, 'control'), physical: { device: 'cDAQ1Mod1', channel: 'ai1' } },
			{ ...row(3, 'drive'), physical: { device: 'cDAQ1Mod2', channel: 'ao0' } },
			{ ...row(4, 'drive'), physical: { device: 'cDAQ1Mod2', channel: 'ao1' } }
		] as ChannelRow[];
		expect(await acq.applyTable()).toBe(true);
		await mt.sync();
		for (const x of mt.setup.drives) x.ceiling_vpk = 6;
		await withReference(mt);
		expect(await mt.importLaw('/laws/site_twr_mimo')).toBe(true);
		expect(mt.setup.law.id).not.toBe('matrix');
		await apply(mt);
		expect(mt.source?.source).toBe('HARDWARE');
		expect(await mt.arm()).toBe(false);
		expect(mt.refusal?.reason).toBe('law_not_checked');
		// a law file that takes records of at most 65536 frames, on a set whose record is longer
		expect(await mt.importLaw('/laws/unsegmented_twr_mimo')).toBe(true);
		expect(await mt.importReference('/data/road_8192hz_4col')).toBe(true);
		mt.setup.controls.forEach((c, k) => assignColumn(mt.setup, mt.setup.reference.columns[k].column, c.channel));
		await mt.checkSetup();
		expect(mt.fieldErrors['law.id']?.[0]).toMatch(/takes records of at most 65536 frames; this record is 131072/);
		expect(mt.fieldErrors['law.id']?.length).toBe(1);
		expect(mt.counts.law.errors).toBe(1);
	});

	it('says the law file is being timed while Arm waits, and says nothing of it for a built-in law', async () => {
		const first = (await screen()).mt;
		await withReference(first);
		await apply(first);
		expect(first.heldLawIsFile).toBe(false);
		const builtin = first.arm();
		expect(first.note?.text ?? '').not.toMatch(/Timing the law file/);
		expect(await builtin).toBe(true);
		const { mt } = await screen();
		await withReference(mt);
		expect(await mt.importLaw('/laws/site_twr_mimo')).toBe(true);
		await apply(mt);
		expect(mt.heldLawIsFile).toBe(true);
		const file = mt.arm();
		expect(mt.note).toEqual({ tone: 'info', text: 'Timing the law file on this record before the run is armed. Arm waits for it; this takes some seconds.' });
		expect(await file).toBe(true);
		expect(mt.note?.text ?? '').not.toMatch(/Timing the law file/);
	});

	it("does not count a drive row's advisory note as a Channels warning", async () => {
		const { mt } = await screen();
		await withReference(mt);
		// The service's check carries the table's warnings; a drive row's is advisory, shown as a note.
		const note = { reason: 'drive_channel_present', message: 'channel 3 is a drive output; a hardware station checks Range x Sensitivity at arming', channel: 3 };
		mt.check = { errors: [], warnings: [note], derived: null, views: [] } as unknown as typeof mt.check;
		mt.checkedKey = mt.key;
		expect(mt.counts.channels.warnings).toBe(0);
		mt.check = { errors: [], warnings: [{ ...note, reason: 'range_over_input' }], derived: null, views: [] } as unknown as typeof mt.check;
		expect(mt.counts.channels.warnings).toBe(1);
	});

	it("refuses to arm a drive with no ceiling on a hardware station, saying why and marking the drive's ceiling", async () => {
		const { client, acq, mt } = await screen({ niReal: true });
		await client.request('station.select', { kind: 'ni', devices: ['cDAQ1Mod1', 'cDAQ1Mod2'] });
		await acq.sync();
		acq.rows = [
			{ ...row(1, 'control'), physical: { device: 'cDAQ1Mod1', channel: 'ai0' } },
			{ ...row(2, 'control'), physical: { device: 'cDAQ1Mod1', channel: 'ai1' } },
			{ ...row(3, 'drive'), physical: { device: 'cDAQ1Mod2', channel: 'ao0' } },
			{ ...row(4, 'drive'), physical: { device: 'cDAQ1Mod2', channel: 'ao1' } }
		] as ChannelRow[];
		expect(await acq.applyTable()).toBe(true);
		await mt.sync();
		for (const x of mt.setup.drives) x.ceiling_vpk = 6;
		await withReference(mt);
		await apply(mt);
		// A setup sent by another screen, or kept from before, with the second drive's ceiling left out.
		const config = structuredClone(mt.wire);
		const i = config.channels.findIndex((x) => x.channel === '4');
		config.channels[i] = { ...config.channels[i], ceiling_vpk: null };
		await client.request('mimo_twr.configure', { config });
		await mt.sync();
		expect(await mt.arm()).toBe(false);
		expect(mt.refusal?.reason).toBe('ceiling_missing');
		expect(mt.refusal?.message).toMatch(/hardware station needs a ceiling on every drive; drive 4 has none/);
		expect(mt.armFindings).toEqual({ 'drives.1.ceiling_vpk': ['Drive 4 has no ceiling; a hardware station needs one.'] });
		expect(mt.fieldErrors['drives.1.ceiling_vpk']).toContain('Drive 4 has no ceiling; a hardware station needs one.');
		expect(mt.counts.channels.errors).toBeGreaterThan(0);
	});

	it('lists matrix with growth limits of 120, 120 and 40 dB by default, and gradient and paired with 6, 6 and 40', async () => {
		const { mt } = await screen();
		const limits = (id: string) => {
			const law = (mt.laws ?? []).find((l) => l.id === id)!;
			const p = (key: string) => law.params.find((x) => x.key === key) as { default: number; max: number };
			return [p('max_db_per_play'), p('max_peak_db_per_play'), p('growth_floor_db')].map((x) => [x.default, x.max]);
		};
		expect(limits('matrix')).toEqual([[120, 120], [120, 120], [40, 120]]);
		for (const id of ['gradient', 'paired']) expect(limits(id)).toEqual([[6, 9], [6, 12], [40, 120]]);
	});

	it('arms the built-in matrix on hardware, and keeps gradient and paired on the simulator, saying why', async () => {
		const { client, acq, mt } = await screen({ niReal: true });
		await client.request('station.select', { kind: 'ni', devices: ['cDAQ1Mod1', 'cDAQ1Mod2'] });
		await acq.sync();
		acq.rows = [
			{ ...row(1, 'control'), physical: { device: 'cDAQ1Mod1', channel: 'ai0' } },
			{ ...row(2, 'control'), physical: { device: 'cDAQ1Mod1', channel: 'ai1' } },
			{ ...row(3, 'drive'), physical: { device: 'cDAQ1Mod2', channel: 'ao0' } },
			{ ...row(4, 'drive'), physical: { device: 'cDAQ1Mod2', channel: 'ao1' } }
		] as ChannelRow[];
		expect(await acq.applyTable()).toBe(true);
		await mt.sync();
		for (const x of mt.setup.drives) x.ceiling_vpk = 6;
		await withReference(mt);
		const byId = Object.fromEntries((mt.laws ?? []).map((l) => [l.id, l.check]));
		expect(byId.matrix.hardware).toBe(true);
		expect(byId.matrix.status).toBe('built_in');
		for (const id of ['gradient', 'paired']) {
			expect(byId[id].hardware).toBe(false);
			expect(byId[id].message).toMatch(/^Built in, on the simulator only: /);
		}
		expect(byId.gradient.message).not.toBe(byId.paired.message);
		mt.chooseLaw('gradient');
		await apply(mt);
		expect(mt.source?.source).toBe('HARDWARE');
		expect(await mt.arm()).toBe(false);
		expect(mt.refusal?.reason).toBe('law_simulator_only');
		mt.chooseLaw('matrix');
		await apply(mt);
		expect(await mt.arm()).toBe(true);
	});
});
