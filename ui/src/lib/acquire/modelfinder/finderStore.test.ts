/**
 * The Model Finder store over the real client and codec, against the mock control service: a setup
 * checked and planned, a climb to its stored model, an abrupt step that holds until a person
 * releases it, Stop from a screen without control, and the refusals by name.
 */
import { readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer, type ControlServerOptions } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { MimoReference } from '$lib/protocol/mimo';
import type { ChannelRow } from '$lib/protocol/types';
import { recentModels } from '../model/storedModel.svelte';
import { AcquireState } from '../store.svelte';
import { ModelFinderStore } from './finderStore.svelte';
import { CEILING_FIRST } from './finderVerbs';
import { ceilingInForce, typedCeilingWords } from './finderWords';

const until = async (cond: () => boolean, ms = 10000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error('timed out waiting');
		await new Promise((r) => setTimeout(r, 5));
	}
};
const DIR = `${dirname(fileURLToPath(import.meta.url))}/../../../../../schema/golden/`;
const REFERENCE = JSON.parse(readFileSync(`${DIR}request_model_finder_configure.json`, 'utf-8')).params.config.series[0].reference as MimoReference;

const row = (index: number, role: ChannelRow['role']) => ({ index, enabled: true, description: `${role} ${index}`, role, physical: null, interface: 'single_ended', iepe_bias_v: null, units: role === 'drive' ? 'V' : 'g', sensitivity_mv_per_eu: role === 'drive' ? 1000 : 100, range_max: 10, polarity: 'positive', control_group: null, abort: { enabled: false } }) as unknown as ChannelRow;

async function screen(options: ControlServerOptions = {}) {
	const server = createControlServer(Object.assign(options, { speed: options.speed ?? 200 }));
	const connect = async () => {
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
		const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
		client.connect();
		await client.whenOpen();
		await acq.sync();
		return { client, acq };
	};
	const { client, acq } = await connect();
	await acq.claim();
	acq.rows = [row(1, 'control'), row(2, 'control'), row(3, 'monitor'), row(4, 'drive'), row(5, 'drive')];
	expect(await acq.applyTable()).toBe(true);
	const mf = new ModelFinderStore(acq, { local: null, checkDelayMs: 0, mimoReference: () => REFERENCE });
	await mf.sync();
	mf.setup.identity.design = 'Bracket';
	mf.setup.levels.ladder_db = [-6, -3, 0];
	mf.setup.tests[0].source = 'held';
	expect(mf.takeMimoReference(0)).toBe(true);
	return { client, acq, mf, connect };
}

async function applied(mf: ModelFinderStore) {
	await mf.checkSetup();
	expect(mf.current?.errors).toEqual([]);
	expect(mf.actions.apply.reason).toBeNull();
	expect(await mf.apply()).toBe(true);
	expect(mf.setupStatus).toBe('applied');
}

describe('the Model Finder store', () => {
	it("plans on the dry run, and puts the service's findings where they belong", async () => {
		const { mf } = await screen();
		await mf.checkSetup();
		expect(mf.plan?.rows.map((r) => r.part)).toEqual(['opening_survey_1', 'opening_survey_2', 'level', 'level', 'level', 'closing_survey']);
		expect(mf.now).toBeNull();
		// a note on the plan as a whole is on the Levels tab, not on every one and counted on Channels
		expect(mf.fieldWarnings.levels).toEqual(['A drive has no shaker record: its force, velocity and stroke are not checked.']);
		expect(mf.fieldWarnings.setup).toBeUndefined();
		expect(mf.counts.levels.warnings).toBe(1);
		mf.setup.levels.ladder_db = [-3, -6];
		expect(mf.plan).toBeNull(); // the old plan is not shown for a new draft
		await mf.checkSetup();
		expect(mf.fieldErrors['levels.ladder_db']).toHaveLength(1);
		expect(mf.counts.levels.errors).toBe(1);
		expect(mf.actions.apply.enabled).toBe(false);
		mf.setup.levels = { ...mf.setup.levels, ladder_db: [-6, 0], ceiling_percent: 90 };
		await mf.checkSetup();
		expect(mf.fieldErrors['levels.ceiling_percent'][0]).toMatch(/person/);
	});

	it('puts the model a run stored among the recent models of every test type, once and by its own folder', async () => {
		const { acq, mf } = await screen();
		const kept = new Map<string, string>();
		const local = { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v) } as unknown as Storage;
		await applied(mf);
		await mf.arm();
		await mf.start();
		await until(() => mf.now?.state === 'finished');
		const stored = mf.now!.model!;
		const again = new ModelFinderStore(acq, { local, checkDelayMs: 0 });
		recentModels(local).add({ path: '/models/later', name: 'Later' });
		await again.sync();
		await again.sync();
		expect(recentModels(local).list.map((r) => r.path)).toEqual([stored.folder, '/models/later']);
		expect(recentModels(local).list[0].name).toMatch(/^Bracket/);
		recentModels(local).add({ path: '/models/later', name: 'Later' });
		await again.sync();
		expect(recentModels(local).list[0].path).toBe('/models/later');
	});

	it('counts the time driven on through a survey, with its frame', async () => {
		const { mf } = await screen();
		await applied(mf);
		const now = mf.now!;
		const part = 'opening_survey_1';
		const whole = now.plan.rows.find((r) => r.part === part)!.time_s;
		mf.status = { ...now, state: 'running', part, surveys: [], bursts: [], clock: { ...now.clock, driven_s: 0, left_s: 100 } };
		expect(mf.driven).toEqual({ driven_s: 0, left_s: 100, frame: null, frames: null });
		mf.live = { run_id: now.run_id, what: 'survey', part, frames: 5 } as never;
		const played = Math.min(whole, 5 * now.plan.grid.frame_s);
		expect(mf.driven.driven_s).toBeCloseTo(played);
		expect(mf.driven.left_s).toBeCloseTo(100 - played);
		expect(mf.driven.frame).toBe(5);
		mf.status = { ...mf.now!, part: 'climb' };
		expect(mf.driven.frame).toBeNull();
	});

	it('climbs to its ceiling, each burst with a verdict, and names the model it stored', async () => {
		const { mf } = await screen();
		await applied(mf);
		expect(await mf.start()).toBe(true);
		expect(mf.step).toBe('run');
		await until(() => mf.now?.state === 'finished');
		expect(mf.now?.end?.outcome).toBe('completed');
		expect(mf.now?.bursts.map((b) => b.verdict?.what)).toEqual(['as_predicted', 'as_predicted', 'as_predicted']);
		expect(mf.now?.model?.content_hash).toMatch(/^sha256:/);
		expect(mf.record?.folder).toMatch(/model_finder/);
		await mf.loadFrf(1, 4);
		expect(mf.frf?.levels.map((l) => l.level_db)).toEqual([null, -6, -3, 0]);
		await mf.loadSpectra(2, 1);
		expect(mf.spectra?.burst).toBe(2);
		await mf.loadSpectra(9, 1);
		expect([mf.spectra, mf.spectraError]).toEqual([null, 'There is no burst 9.']);
		expect(await mf.reset()).toBe(true);
		expect([mf.now?.state, mf.setupStatus, mf.now?.bursts.length]).toEqual(['configured', 'applied', 0]);
	});

	it('holds after an abrupt step until a person says why it goes on', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 2 });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(mf.now?.hold?.reasons.length).toBeGreaterThan(0);
		expect(await mf.releaseHold('continue', '  ', 'R. Example')).toBe(false);
		expect(mf.now?.state).toBe('held');
		expect(await mf.releaseHold('continue', 'The bolt settled.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect(mf.now?.bursts).toHaveLength(3);
		expect(mf.log.some((e) => e.text.includes('The bolt settled.'))).toBe(true);
	});

	it('ends the climb from a hold and stores what was measured', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 1 });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(await mf.releaseHold('end_climb', 'Far enough.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect([mf.now?.end?.outcome, mf.now?.bursts.length, mf.now?.model?.levels]).toEqual(['climb_ended', 1, 2]);
	});

	it('is stopped by a screen that does not hold control', async () => {
		const { mf, connect } = await screen({ modelFinderAbruptAt: 1 });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		const other = new ModelFinderStore((await connect()).acq, { local: null, checkDelayMs: 0 });
		await other.sync();
		expect(other.isController).toBe(false);
		expect(other.actions.stop.enabled).toBe(true);
		expect(await other.releaseHold('continue', 'why', 'R. Example')).toBe(false);
		expect(await other.stop()).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect(mf.now?.end?.outcome).toBe('operator_stop');
	});

	it('stores no model on Abort, and says so', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 1 });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(await mf.abort()).toBe(true);
		expect([mf.now?.end?.outcome, mf.now?.model]).toEqual(['aborted', null]);
		expect(mf.now?.model_problem).toBeTruthy();
	});

	it('turns a protection off and raises the ceiling on the applied setup, with a reason, and a new setup has all of them on', async () => {
		const { mf } = await screen();
		expect(await mf.setProtection('widened_dips', false, 'why')).toBe(false); // nothing applied
		await applied(mf);
		expect(await mf.setProtection('widened_dips', false, ' ')).toBe(false);
		expect(mf.refusal).toBeNull(); // not sent, so the service had nothing to refuse
		expect(mf.now?.protections.widened_dips.on).toBe(true);
		expect(await mf.setProtection('widened_dips', false, 'Its dips are known.')).toBe(true);
		expect(mf.now?.protections.widened_dips).toMatchObject({ on: false, changed: { reason: 'Its dips are known.' } });
		expect(await mf.setCeiling(100, 'The article is a spare.')).toBe(true);
		expect(mf.now?.ceiling.percent).toBe(100);
		expect(mf.setupStatus).toBe('applied');
		mf.setup.title = 'Another';
		await applied(mf);
		expect(mf.now?.protections.widened_dips.on).toBe(true);
		expect(mf.now?.ceiling.percent).toBe(75);
	});

	it('arms a station that needs one only with a ceiling a person typed, with their name', async () => {
		const plain = await screen();
		await applied(plain.mf);
		expect(plain.mf.actions.arm.enabled).toBe(true); // optional on the simulator
		const { mf } = await screen({ modelFinderNeedsCeiling: true });
		await applied(mf);
		for (const verb of [mf.actions.arm, mf.actions.start]) expect(verb).toMatchObject({ enabled: false, reason: CEILING_FIRST });
		expect(await mf.arm()).toBe(false);
		expect(await mf.setCeiling(50, 'why', ' ')).toBe(false);
		expect(await mf.setCeiling(50, 'why', ' A. Person ')).toBe(true);
		expect(mf.now?.ceiling.typed?.given).toMatchObject([{ percent: 50, by: 'A. Person', reason: 'why' }]);
		expect(typedCeilingWords(mf.now!.ceiling)).toBe('Ceiling typed by A. Person: 50% of the highest test. No level was played.');
		expect(await mf.arm()).toBe(true);
	});

	it('lowers the typed ceiling in a live run, with a name and a reason, and never raises it', async () => {
		const { mf } = await screen({ modelFinderNeedsCeiling: true, modelFinderAbruptAt: 1 });
		await applied(mf);
		await mf.setCeiling(50, 'why', 'A. Person');
		expect(mf.lowering.visible).toBe(false); // before the run is armed it is typed on the Levels tab
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(mf.lowering).toMatchObject({ visible: true, enabled: true });
		for (const [to, why, name] of [[50, 'why', 'A. Person'], [60, 'why', 'A. Person'], [NaN, 'why', 'A. Person'], [40, ' ', 'A. Person'], [40, 'why', ' ']] as const) expect(await mf.lowerCeiling(to, why, name)).toBe(false);
		expect(mf.refusal).toBeNull(); // none was sent
		expect(await mf.lowerCeiling(40, ' The fixture rattles. ', ' A. Person ')).toBe(true);
		expect(mf.now?.ceiling.typed?.given.at(-1)).toMatchObject({ percent: 40, by: 'A. Person', reason: 'The fixture rattles.' });
		expect(ceilingInForce(mf.now!.ceiling)).toBe(40);
		expect(await mf.lowerCeiling(45, 'why', 'A. Person')).toBe(false);
		await mf.abort();
		expect(mf.lowering.visible).toBe(false);
	});

	it('refuses an agent by name what only a person may do', async () => {
		const { mf } = await screen({ modelFinderAgent: true, modelFinderAbruptAt: 1 });
		await applied(mf);
		expect(await mf.setProtection('measured_limit', false, 'why')).toBe(false);
		expect([mf.refusal?.reason, mf.refusal?.title]).toEqual(['person_only', 'Only a Person Can Do This']);
		expect(mf.now?.protections.measured_limit.on).toBe(true);
		expect(await mf.setCeiling(90, 'why')).toBe(false);
		expect(mf.refusal?.reason).toBe('person_only');
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(await mf.releaseHold('continue', 'why', 'R. Example')).toBe(false);
		expect(mf.refusal?.reason).toBe('person_only');
		expect(mf.now?.state).toBe('held');
	});

	it("neither arms nor starts on a hardware station, in the service's own words", async () => {
		const { mf, acq, client } = await screen({ dt9837Emulator: true });
		acq.chooseStation('dt9837');
		expect(await acq.useStation()).toBe(true);
		acq.rows = acq.rows.filter((r) => r.index !== 5); // this station has one drive output
		expect(await acq.applyTable()).toBe(true);
		await mf.checkSetup();
		expect(mf.runsHere).toMatchObject({ allowed: false, reason: 'simulator_only' });
		await applied(mf);
		expect(mf.actions.start).toMatchObject({ enabled: false, reason: mf.runsHere?.message });
		expect([await mf.arm(), await mf.start()]).toEqual([false, false]);
		// asked past the screen, the service refuses it too
		await expect(client.request('model_finder.arm')).rejects.toMatchObject({ reason: 'simulator_only' });
		expect(mf.now?.state).toBe('configured');
	});

	it('reads the running response while a burst plays, and counts its clock on through a hold', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 1, modelFinderHold: 'not_judged', speed: 20 });
		await applied(mf);
		expect(mf.elapsed).toBeNull();
		const stop = mf.watch();
		await mf.start();
		const seen = new Set<string>();
		const t0 = Date.now();
		while (mf.now?.state !== 'held' && Date.now() - t0 < 10000) {
			if (mf.live) seen.add(mf.live.what);
			if (mf.now?.playing) expect(mf.now.upcoming).toHaveLength(2);
			await new Promise((r) => setTimeout(r, 5));
		}
		expect([...seen]).toEqual(expect.arrayContaining(['survey', 'burst']));
		expect(mf.live).toBeNull(); // nothing plays at a hold
		expect(mf.now?.hold).toMatchObject({ what: 'not_judged', actions: ['continue', 'end_climb'] });
		// no state comes during a hold, and the clock goes on
		const [state, at] = [mf.now, mf.elapsed!];
		await until(() => mf.elapsed! > at + 0.4);
		expect(mf.now).toBe(state);
		expect(await mf.releaseHold('end_climb', 'Too noisy.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect(mf.elapsed).toBe(mf.now!.clock.elapsed_s);
		stop();
	});

	it('plays no higher level after a burst far over a limit, whichever word is given', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 1, modelFinderHold: 'far_over' });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(await mf.releaseHold('continue', 'Look at the closing survey.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect([mf.now?.bursts.length, mf.now?.end?.outcome]).toEqual([1, 'climb_ended']);
	});

	it('holds before it drives for a hold an earlier run left, and goes on once it is acknowledged', async () => {
		const { mf } = await screen({ modelFinderEarlierHold: true });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect([mf.now?.hold?.what, mf.now?.surveys.length, mf.now?.exposure.driven_s]).toEqual(['earlier_hold', 0, 0]);
		expect(await mf.releaseHold('continue', 'Looked at the bracket.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect([mf.now?.end?.outcome, mf.now?.released[0].hold]).toEqual(['completed', 'earlier_hold']);
	});

	it('takes the closing survey again after one over a limit, and keeps the level it stayed at', async () => {
		const { mf } = await screen({ modelFinderClosingOverLimit: true, modelFinderClosingStage: -6 });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(mf.now?.hold).toMatchObject({ what: 'survey_over_limit', part: 'closing_survey', actions: ['continue'] });
		expect(await mf.releaseHold('continue', 'The gauge is on.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect([mf.now?.closing?.stage_db, mf.now?.surveys.at(-1)?.stage_db, mf.now?.surveys[0].stage_db]).toEqual([-6, -6, 0]);
	});

	it('ends by name when the first survey cannot be used', async () => {
		const { mf } = await screen({ modelFinderFails: 'survey_too_low' });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'finished');
		expect(mf.now?.end).toMatchObject({ outcome: 'failed', reason: 'survey_too_low' });
		expect([mf.now?.model, mf.now?.bursts.length, mf.now?.identity.design.name]).toEqual([null, 0, 'Bracket']);
	});

	it('has no prediction until the second opening survey, then one for each level, which a played level keeps', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 1 });
		await applied(mf);
		const of = () => mf.now!.plan.rows.filter((r) => r.part === 'level').map((r) => r.predicted);
		expect(of()).toEqual([null, null, null]);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(of().every((p) => p !== null && p.drives.length === 2)).toBe(true);
		expect(mf.now!.plan.rows[0].predicted).toBeNull();
		const kept = of()[0];
		await mf.loadMatrix([0, 1]);
		expect([mf.matrix?.levels.length, mf.matrix?.gauges.length]).toEqual([2, 3]);
		await mf.loadMatrix([7]);
		expect(mf.matrixError).toMatch(/not measured/);
		await mf.releaseHold('end_climb', 'Enough.', 'R. Example');
		await until(() => mf.now?.state === 'finished');
		expect(mf.now?.end?.reason).toBe('ended_at_hold');
		expect(of()[0]).toEqual(kept);
	});

	it('surveys a finished run again with Stop in reach, and keeps the reading it ended with', async () => {
		const { mf } = await screen({ modelFinderDiffers: 1, speed: 20 });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'finished', 20000);
		const [end, elapsed] = [mf.now!.end, mf.elapsed];
		expect(mf.again).toEqual({ visible: true, enabled: true, reason: null });
		expect(await mf.surveyAgain('R. Example')).toBe(true);
		// the drives are on: the screen must be live, or nothing could stop them
		await until(() => mf.now?.state === 'running');
		expect([mf.isLive, mf.actions.stop.enabled, mf.actions.abort.enabled, mf.again.visible]).toEqual([true, true, true, false]);
		expect([mf.run?.end, mf.now?.end, mf.elapsed]).toEqual([null, end, elapsed]);
		// a state from before the run ended is still too old to show
		const live = mf.now;
		await until(() => mf.now?.state === 'finished');
		(mf as unknown as { onStatus(s: unknown): void }).onStatus({ ...live, end: null });
		expect(mf.now?.state).toBe('finished');
		expect(mf.now?.closing).toMatchObject({ verdict: 'different', size: 'changed', original: null, may_survey_again: true });
		expect(mf.now?.closing?.again.map((a) => a.verdict)).toEqual(['different']);
		// one that is stopped is not measured, and the run may still be surveyed
		await mf.surveyAgain('R. Example');
		await until(() => mf.now?.state === 'running');
		expect(await mf.stop()).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect(mf.now?.closing?.again.at(-1)?.verdict).toBe('not_measured');
		expect(mf.now?.end).toEqual(end);
		await mf.surveyAgain('R. Example');
		await until(() => mf.now?.state === 'finished' && mf.now.closing?.verdict === 'came_back');
		expect(mf.now?.closing?.original).toMatchObject({ verdict: 'different', size: 'changed' });
		expect(mf.again.visible).toBe(false);
		expect(await mf.surveyAgain('R. Example')).toBe(false);
	}, 40000);

	it("refuses an agent's survey, and one with nothing to survey, by name", async () => {
		const { mf, client } = await screen();
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'finished');
		await expect(client.request('model_finder.survey_again', { operator: 'R. Example' })).rejects.toMatchObject({ reason: 'nothing_to_survey' });
		const agent = await screen({ modelFinderAgent: true });
		await applied(agent.mf);
		await expect(agent.client.request('model_finder.survey_again', { operator: 'R. Example' })).rejects.toMatchObject({ reason: 'person_only' });
	});

	it('plays no higher level after a limit gauge reads far too low', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 1, modelFinderHold: 'limit_gauge' });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(mf.now?.hold?.what).toBe('limit_gauge');
		expect(await mf.releaseHold('continue', 'See what the closing survey says.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect([mf.now?.bursts.length, mf.now?.end?.outcome, mf.now?.end?.reason]).toEqual([1, 'climb_ended', 'limit_gauge']);
	});

	it('plays no higher level after a control gauge falls, and a stop at the hold leaves it open', async () => {
		const { mf } = await screen({ modelFinderAbruptAt: 1, modelFinderHold: 'control_gauge' });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'held');
		expect(mf.now?.hold?.what).toBe('control_gauge');
		expect(await mf.releaseHold('continue', 'The gauge came off.', 'R. Example')).toBe(true);
		await until(() => mf.now?.state === 'finished');
		expect([mf.now?.bursts.length, mf.now?.end?.outcome, mf.now?.end?.reason, mf.now?.end?.hold]).toEqual([1, 'climb_ended', 'control_gauge', null]);
		const other = (await screen({ modelFinderAbruptAt: 1, modelFinderHold: 'control_gauge' })).mf;
		await applied(other);
		await other.start();
		await until(() => other.now?.state === 'held');
		await other.stop();
		await until(() => other.now?.state === 'finished');
		expect(other.now?.end?.hold).toEqual({ what: 'control_gauge', part: 'climb', recorded: true });
	});

	it('says why nothing is armed while the register of holds cannot be written', async () => {
		const { mf } = await screen({ modelFinderNoRegister: true });
		await applied(mf);
		await mf.start();
		expect(mf.refusal).toMatchObject({ reason: 'model_hold_not_recorded', title: 'The Register of Holds Cannot Be Written' });
		expect(mf.refusal?.facts.join(' ')).toMatch(/Nothing was played.*has room/);
	});

	it('refuses the start of a run armed before the register failed, plays nothing and leaves it armed', async () => {
		const options: ControlServerOptions = {};
		const { mf } = await screen(options);
		await applied(mf);
		expect(await mf.arm()).toBe(true);
		options.modelFinderNoRegister = true;
		expect(await mf.start()).toBe(false);
		expect([mf.refusal?.reason, mf.now?.state]).toEqual(['model_hold_not_recorded', 'armed']);
		expect(mf.refusal?.facts.join(' ')).toMatch(/Nothing was played.*has room/);
		options.modelFinderNoRegister = false;
		expect(await mf.start()).toBe(true);
	});

	it('names what a stop or an abort broke off', async () => {
		for (const [end, how] of [['stop', 'stop'], ['abort', 'abort']] as const) {
			const { mf } = await screen({ speed: 20 });
			await applied(mf);
			await mf.start();
			await until(() => !!mf.now?.playing && mf.now.part === 'climb');
			await mf[end]();
			await until(() => mf.now?.state === 'finished');
			expect(mf.now?.end?.left_out).toMatchObject({ part: 'climb', burst: mf.now!.bursts.length + 1, ended_by: how });
		}
	});

	it('tells an article on its way back from one that changed', async () => {
		const { mf } = await screen({ modelFinderComingBack: true });
		await applied(mf);
		await mf.start();
		await until(() => mf.now?.state === 'finished');
		expect(mf.now?.closing).toMatchObject({ verdict: 'coming_back', surveys: 12 });
		expect(mf.now?.end?.reason).toBeNull();
	});
});
