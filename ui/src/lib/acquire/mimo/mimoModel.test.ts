/**
 * Starting MIMO Random from a stored model: what is sent, what waits and why, and the words. The
 * model is the one in the protocol's golden event; the control service's answers are given here.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { RequestError, ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { MimoModelCheck, MimoModelEvent, MimoModelHoldReason, MimoModelPreview, MimoModelStatus, MimoModelVerdict, MimoPhase, MimoStatus, MimoValidation } from '$lib/protocol/mimo';
import type { ChannelRow } from '$lib/protocol/types';
import { AcquireState } from '../store.svelte';
import { refusalTitle } from '../words';
import {
	HOLD_WORDS,
	MODE_WORDS,
	PATTERN_WORDS,
	SETUP_WORDS,
	VERDICT_WORDS,
	burstsWords,
	defaultModelDraft,
	differenceWords,
	extentWords,
	gateWords,
	gaugeReadingWords,
	closedWords,
	openHolds,
	openHoldsEffect,
	identityWhy,
	ledgerWords,
	levelWords,
	levelsWords,
	loadParams,
	loadWhy,
	madeWords,
	modelName,
	alreadyStoredWords, ledgerProblemWords, notRecordedWords, openHoldWords, recordedWords,
	previewParams,
	readModelDraft,
	remember,
	saidByPreview,
	sortingWords,
	startAtLevelWhy,
	storeParams,
	withModel,
	worstGauge
} from '../model/model';
import { defaultMimoSetup, ensureSettings } from './mimoSetup';
import { MimoState } from './mimoStore.svelte';
import { missingList, summarize } from './summary';
import { mimoLevelStatus } from './views/words';

const EVENT = (JSON.parse(readFileSync(resolve(process.cwd(), '../schema/golden/event_mimo_random_model.json'), 'utf-8')) as { data: MimoModelEvent }).data;
const HELD_SETUP = (JSON.parse(readFileSync(resolve(process.cwd(), '../schema/golden/event_mimo_random_setup_hold.json'), 'utf-8')) as { data: MimoStatus }).data;
const PREVIEW = (JSON.parse(readFileSync(resolve(process.cwd(), '../schema/golden/response_mimo_random_model_preview.json'), 'utf-8')) as { result: { preview: MimoModelPreview } }).result.preview;
const HASH = EVENT.model.content_hash;
const PATH = EVENT.model.path;
/** The golden's model as it is before any check. */
const fresh = (more: Partial<MimoModelStatus> = {}): MimoModelStatus => ({ ...structuredClone(EVENT.model), checks: [], waiting: null, check_seconds: 0, mode: 'step', mode_in_force: 'step', check_after: false, level: { ...EVENT.model.level, chosen: 'highest', asked_db: null }, ...more });
const remounted = (): MimoModelStatus => fresh({ declared_by: null, identity: { ...EVENT.model.identity, setup: 'remounted', not_same_because: ['nobody declared the setup untouched since the model was measured'] } });

/** The golden's preview on a setup a person vouches for. */
const vouched = (): MimoModelPreview => ({ ...structuredClone(PREVIEW), comparison: { ...structuredClone(PREVIEW.comparison!), identity: EVENT.model.identity }, modes: { ...PREVIEW.modes, start_at_level: { allowed: true, refusal: null } } });

function row(index: number, role: ChannelRow['role']): ChannelRow {
	return { index, enabled: true, description: `Row ${index}`, role, physical: null, interface: 'single_ended', iepe_bias_v: null, units: role === 'drive' ? 'V' : 'g', sensitivity_mv_per_eu: 100, range_max: 10, polarity: 'positive', control_group: null, abort: { accel_g: null, velocity_ips: null, displacement_mil: null } };
}

const VALID = { ok: true, errors: [], warnings: [], shape: { controls: 2, drives: 1, space: 'physical', dofs: null, shape: 'more_controls_than_drives' }, transforms: { response: null, drive: null }, reference: null, feasibility: [], law: null } as MimoValidation;

/** A screen in control, its setup applied to run m-0003; `answers` stand in for the service's model verbs. */
async function screen(answers: Record<string, () => unknown> = {}) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	const sent: { method: string; params: Record<string, unknown> }[] = [];
	const real = client.request.bind(client);
	let run = 3;
	const status = (more: Partial<MimoStatus>): MimoStatus => ({ run_id: `m-000${run}`, state: 'configured', phase: 'idle', ...more }) as MimoStatus;
	client.request = (async (method: string, params: Record<string, unknown> = {}) => {
		if (!method.startsWith('mimo_random.')) return real(method, params);
		sent.push({ method, params });
		if (answers[method]) return answers[method]();
		if (method === 'mimo_random.setup') {
			run++;
			return { state: status({}), validation: VALID };
		}
		return status({});
	}) as typeof client.request;
	const told: ((e: MimoModelEvent) => void)[] = [];
	const listen = client.on.bind(client);
	client.on = ((topic: string, h: never) => {
		if (topic === 'mimo_random.model') told.push(h);
		return listen(topic, h);
	}) as typeof client.on;
	const mimo = new MimoState(acq, { local: null, checkDelayMs: 0 });
	acq.rows = [row(1, 'control'), row(2, 'control'), row(3, 'drive')];
	acq.baseRows = JSON.parse(JSON.stringify(acq.rows)) as ChannelRow[];
	ensureSettings(acq.rows, mimo.setup);
	mimo.setup.reference.method = 'field';
	mimo.openSetup(mimo.setup, { kind: 'file', path: '/data/ref', sha256: 'd'.repeat(64) });
	mimo.held = { runId: 'm-0003', key: mimo.key };
	mimo.status = status({});
	const on = (s: Partial<MimoStatus>) => (mimo as unknown as { onStatus(s: MimoStatus): void }).onStatus({ ...mimo.status!, ...s });
	const event = (model: MimoModelStatus, run_id: string | null = mimo.status!.run_id) => told.forEach((h) => h({ run_id: run_id!, model }));
	return { acq, mimo, sent, on, event };
}

/** The fields a load needs, filled in. */
function fill(mimo: MimoState, mode: 'compare' | 'step' = 'step') {
	mimo.model.draft.mode = mode;
	mimo.model.draft.source = 'model';
	mimo.model.draft.path = ` ${PATH} `;
	mimo.model.draft.hash = HASH;
	mimo.model.draft.identity.design = 'Bracket';
	mimo.model.draft.identity.serial = 'SN 1';
}

describe('what is sent for a stored model', () => {
	it('sends only what is stated, and a setting only for a drive of the test', () => {
		const d = defaultModelDraft();
		d.store_path = ' /models/bracket ';
		d.identity = { ...d.identity, design: 'Bracket', serial: 'SN 1', torque: '12 N m', gains: { '3': '80 %', '9': 'left over' } };
		expect(storeParams(d, [3])).toEqual({ path: '/models/bracket', identity: { design: { name: 'Bracket' }, unit: { serial: 'SN 1' }, mounting: { torque: '12 N m' }, amplifier_gains: [{ channel: 3, setting: '80 %' }] } });
	});

	it('reads the highest level and declares nothing unless told to', () => {
		const d = { ...defaultModelDraft(), path: PATH, hash: HASH };
		expect(loadParams(d, null, '', [])).toEqual({ path: PATH, content_hash: HASH, mode: 'compare', identity: {}, check_after: false });
		expect([loadParams({ ...d, check_after: true, mode: 'step' }, null, '', []).check_after, loadParams({ ...d, check_after: true }, null, '', []).check_after]).toEqual([true, false]);
		expect(loadParams({ ...d, level_db: -18.5 }, 'Not moved', ' A. Person ', [])).toMatchObject({ level: { overall_db: -18.5 }, untouched: { reason: 'Not moved' }, operator: 'A. Person' });
	});

	it('says what is missing before a load', () => {
		const d = defaultModelDraft();
		expect(loadWhy(d, null, '', 'Bracket', 'on the Run Record tab')).toBe("Give the model's folder.");
		d.path = PATH;
		expect(loadWhy(d, null, '', 'Bracket', 'on the Run Record tab')).toMatch(/^Preview the model first/);
		d.hash = HASH;
		expect(loadWhy(d, null, '', 'Bracket', 'on the Run Record tab')).toBeNull();
		expect(loadWhy(d, '  ', '', 'Bracket', 'on the Run Record tab')).toMatch(/^Say how you know/);
		expect(loadWhy(d, 'Not moved', ' ', 'Bracket', 'on the Run Record tab')).toMatch(/^Give the name of the person/);
		expect(loadWhy({ ...d, level_db: NaN }, null, '', 'Bracket', 'on the Run Record tab')).toMatch(/level in dB/);
		expect(identityWhy(d.identity, '', 'on the Run Record tab')).toMatch(/^Name the article's design/);
		expect(identityWhy({ ...d.identity, fixture_serial: 'F 1' }, 'Bracket', 'on the Run Record tab')).toMatch(/^Name the fixture/);
	});

	it('keeps the entries across a reload, but not Start at Level', () => {
		const d = { ...defaultModelDraft(), source: 'model' as const, path: PATH, mode: 'start_at_level' as const };
		const back = readModelDraft(JSON.stringify(d));
		expect([back.source, back.path, back.mode]).toEqual(['model', PATH, 'compare']);
		expect(readModelDraft(JSON.stringify({ ...d, hash: HASH })).hash).toBe('');
		expect(readModelDraft('{').source).toBe('identify');
		expect(readModelDraft(null).source).toBe('identify');
	});

	it('lists a recent model once, newest first', () => {
		const m = (path: string, name = path) => ({ path, name });
		expect(remember([m('a'), m('b')], m('b', 'new'))).toEqual([m('b', 'new'), m('a')]);
		expect(remember(Array.from({ length: 8 }, (_, i) => m(String(i))), m('x'))).toHaveLength(8);
	});
});

describe('Start at Level', () => {
	const said = { key: 'k', setup: 'same' as const, because: [] };
	it('is offered only after the service said the setup is the same', () => {
		expect(startAtLevelWhy({ said: null, key: 'k', manual: false, refused: null })).toMatch(/^Preview the model with the setup applied first/);
		expect(startAtLevelWhy({ said, key: 'k', manual: false, refused: null })).toBeNull();
		expect(startAtLevelWhy({ said, key: 'other', manual: false, refused: null })).toMatch(/has changed since/);
		expect(startAtLevelWhy({ said, key: 'k', manual: true, refused: null })).toMatch(/manual/);
		expect(startAtLevelWhy({ said, key: 'k', manual: false, refused: { key: 'k', message: "The service's words." } })).toBe("The service's words.");
	});
	it('gives the reason the service gave for every other setup', () => {
		for (const setup of ['remounted', 'other_unit', 'partial'] as const) {
			expect(startAtLevelWhy({ said: { key: 'k', setup, because: ['another unit (serial: SN 1, SN 2)'] }, key: 'k', manual: false, refused: null })).toContain('Another unit (serial: SN 1, SN 2).');
			expect(startAtLevelWhy({ said: { key: 'k', setup, because: [] }, key: 'k', manual: false, refused: null })).toContain(SETUP_WORDS[setup].text);
		}
	});
	it('stands on the preview as the service gave it, and on nothing without a setup', () => {
		const why = (p: MimoModelPreview) => startAtLevelWhy({ said: saidByPreview(p, 'k'), key: 'k', manual: false, refused: null });
		expect(why(PREVIEW)).toContain('Nobody declared the setup untouched');
		expect(why(vouched())).toBeNull();
		expect(why({ ...vouched(), comparison: null })).toMatch(/with the setup applied first/);
		const unnamed = "Name the article's design.";
		expect(startAtLevelWhy({ said: null, key: 'k', manual: false, refused: null, unnamed })).toBe(`${unnamed} Then preview the model again.`);
		const refusal = { reason: 'model_incomplete_lines', message: 'The model does not know 3 lines.' };
		expect(why({ ...vouched(), modes: { ...PREVIEW.modes, start_at_level: { allowed: false, refusal } } })).toBe(refusal.message);
		// The last run ended: the setup is applied again before the load, which is judged then.
		expect(why({ ...vouched(), modes: { ...PREVIEW.modes, start_at_level: { allowed: false, refusal: { reason: 'wrong_state', message: 'Finished.' } } } })).toBeNull();
	});
});

describe('a preview', () => {
	it('asks with what is entered, and never sends a hash or a mode', () => {
		const d = { ...defaultModelDraft(), path: ` ${PATH} `, hash: HASH, level_db: -6 };
		d.identity.serial = 'SN 1';
		expect(previewParams(d, null, [])).toEqual({ path: PATH, level: { overall_db: -6 }, identity: { unit: { serial: 'SN 1' } } });
		expect(previewParams(d, ' Not moved ', []).untouched).toEqual({ reason: 'Not moved' });
	});

	it('of an article nobody named asks for its design and not for a setup that is applied', async () => {
		const { mimo } = await screen({ 'mimo_random.model.preview': () => ({ preview: { ...PREVIEW, comparison: null } }) });
		mimo.model.setPath(PATH);
		mimo.model.draft.identity.design = '';
		await mimo.model.preview();
		expect(mimo.model.startAtLevelWhy).toMatch(/^Name the article's design.*Then preview the model again\.$/);
		mimo.model.draft.identity.design = 'Bracket';
		expect(mimo.model.startAtLevelWhy).toMatch(/^Preview the model/);
	});

	it('gives the load the hash of the model seen, and loads nothing itself', async () => {
		const { mimo, sent } = await screen({ 'mimo_random.model.preview': () => ({ preview: PREVIEW }), 'mimo_random.model.load': () => ({ model: remounted() }) });
		fill(mimo);
		mimo.model.setPath('/models/other');
		expect(mimo.model.loadWhy).toMatch(/^Preview the model first/);
		expect(await mimo.model.load()).toBe(false);
		mimo.model.setPath(PATH);
		expect(await mimo.model.preview()).toBe(true);
		expect(sent.map((s) => s.method)).toEqual(['mimo_random.model.preview']);
		expect(mimo.status?.model).toBeUndefined();
		expect(mimo.actions.start.enabled).toBe(false);
		expect(mimo.model.startAtLevelWhy).toContain('Nobody declared the setup untouched');
		expect(await mimo.model.load()).toBe(true);
		expect(sent.at(-1)!.params.content_hash).toBe(PREVIEW.content_hash);
	});

	it('is forgotten with its hash when another folder is entered, or the folder is refused', async () => {
		let damaged = false;
		const { mimo } = await screen({
			'mimo_random.model.preview': () => {
				if (damaged) throw new RequestError('refused', 'The model was not loaded: a file changed.', 'mimo_random.model.preview', 'model_damaged' as never, {});
				return { preview: vouched() };
			}
		});
		fill(mimo);
		await mimo.model.preview();
		mimo.model.setPath('/models/other');
		expect([mimo.model.previewed, mimo.model.draft.hash]).toEqual([null, '']);
		mimo.model.setPath(PATH);
		await mimo.model.preview();
		expect(mimo.model.draft.hash).toBe(HASH);
		damaged = true;
		expect(await mimo.model.preview()).toBe(false);
		expect([mimo.model.previewed, mimo.model.draft.hash, mimo.refusal?.verb]).toEqual([null, '', 'Preview Model']);
		expect(mimo.model.startAtLevelWhy).not.toBeNull();
	});

	it('offers Start at Level only for what it compared', async () => {
		const { mimo } = await screen({ 'mimo_random.model.preview': () => ({ preview: vouched() }) });
		fill(mimo);
		mimo.model.untouched = 'Nothing was moved';
		mimo.model.vouchedBy = 'A. Person';
		await mimo.model.preview();
		expect([mimo.model.startAtLevelWhy, mimo.model.previewStale]).toEqual([null, false]);
		mimo.model.draft.identity.serial = 'SN 2';
		expect(mimo.model.previewStale).toBe(true);
		expect(mimo.model.startAtLevelWhy).toMatch(/has changed since/);
	});

	it('waits for a folder and for the reason of a statement made', async () => {
		const { mimo } = await screen();
		expect(mimo.model.previewWhy).toBe("Give the model's folder.");
		mimo.model.setPath(PATH);
		expect(mimo.model.previewWhy).toBeNull();
		mimo.model.untouched = ' ';
		expect(mimo.model.previewWhy).toMatch(/^Say how you know/);
	});
});

describe('the store with a stored model', () => {
	it('identifies unless told otherwise: Start waits for nothing new', async () => {
		const { mimo } = await screen();
		expect(mimo.model.draft.source).toBe('identify');
		expect(mimo.actions.start).toMatchObject({ enabled: true, reason: null });
	});

	it('holds Start until the chosen model is loaded, and again when an entry changes', async () => {
		const { mimo, sent } = await screen({ 'mimo_random.model.load': () => ({ model: remounted() }) });
		fill(mimo);
		expect(mimo.actions.start.reason).toBe('Load the stored model first, on the Identification tab.');
		expect(await mimo.model.load()).toBe(true);
		expect(sent.map((s) => s.method)).toEqual(['mimo_random.model.load']);
		expect(sent[0].params).toMatchObject({ path: PATH, content_hash: HASH, mode: 'step' });
		expect(mimo.actions.start.enabled).toBe(true);
		expect(mimo.model.missing).toBeNull();
		mimo.model.draft.identity.serial = 'SN 2';
		expect(mimo.actions.start.reason).toMatch(/has changed since it was loaded/);
		expect(mimo.model.missing).toMatch(/load the stored model again/);
	});

	it('applies a changed setup before it loads, since a new setup drops the model', async () => {
		const { mimo, sent } = await screen({ 'mimo_random.model.load': () => ({ model: remounted() }) });
		fill(mimo);
		mimo.setup.title = 'Changed';
		expect(mimo.model.applyBeforeLoad).toBe(true);
		expect(await mimo.model.load()).toBe(true);
		expect(sent.map((s) => s.method)).toEqual(['mimo_random.setup', 'mimo_random.model.load']);
	});

	it('tells a run that ended from a setup that differs', async () => {
		const { mimo, on } = await screen();
		on({ state: 'finished', phase: 'stopped' });
		expect([mimo.model.applyBeforeLoad, mimo.model.host.setupDiffers]).toEqual([true, false]);
		mimo.setup.title = 'Changed';
		expect(mimo.model.host.setupDiffers).toBe(true);
	});

	it('will not send Start at Level until the service has said the setup is the same', async () => {
		let answer = remounted();
		const { mimo, sent } = await screen({ 'mimo_random.model.load': () => ({ model: answer }) });
		fill(mimo);
		mimo.model.draft.mode = 'start_at_level';
		expect(await mimo.model.load()).toBe(false);
		expect(sent).toEqual([]);
		mimo.model.draft.mode = 'step';
		await mimo.model.load();
		expect(mimo.model.startAtLevelWhy).toContain('Nobody declared the setup untouched');
		mimo.model.untouched = 'Nothing was moved';
		mimo.model.vouchedBy = 'A. Person';
		answer = fresh();
		await mimo.model.load();
		expect(sent.at(-1)!.params.untouched).toEqual({ reason: 'Nothing was moved' });
		expect(mimo.model.startAtLevelWhy).toBeNull();
		mimo.model.draft.mode = 'start_at_level';
		expect(mimo.model.loadWhy).toBeNull();
	});

	it('says before the load what the preview says a load in Compare is refused with', async () => {
		const no = { allowed: false, refusal: { reason: 'model_resolution', message: 'The lines are too far apart.' } };
		const { mimo, sent } = await screen({ 'mimo_random.model.preview': () => ({ preview: { ...vouched(), modes: { ...PREVIEW.modes, compare: no } } }) });
		fill(mimo);
		await mimo.model.preview();
		mimo.model.draft.mode = 'compare';
		expect(mimo.model.loadWhy).toBe('The lines are too far apart.');
		expect(await mimo.model.load()).toBe(false);
		expect(sent.filter((x) => x.method.endsWith('model.load'))).toEqual([]);
		mimo.model.draft.mode = 'step';
		expect(mimo.model.loadWhy).toBeNull();
	});

	it("shows the service's refusal of Start at Level as the reason it is unavailable", async () => {
		let refuse = false;
		const { mimo } = await screen({
			'mimo_random.model.load': () => {
				if (refuse) throw new RequestError('refused', 'Start at level is for the same setup only.', 'mimo_random.model.load', 'start_at_level_refused' as never, {});
				return { model: fresh() };
			}
		});
		fill(mimo);
		await mimo.model.load();
		mimo.model.draft.mode = 'start_at_level';
		refuse = true;
		expect(await mimo.model.load()).toBe(false);
		expect(mimo.refusal?.title).toBe('Start at Level Is Not Allowed Here');
		expect(mimo.model.startAtLevelWhy).toBe('Start at level is for the same setup only.');
	});

	it('asks for the untouched statement again for every run', async () => {
		const { mimo } = await screen({ 'mimo_random.model.load': () => ({ model: fresh() }), 'mimo_random.start': () => ({ run_id: 'm-0003', state: 'running', phase: 'sysid_noise' }) });
		fill(mimo);
		mimo.model.untouched = 'Nothing was moved';
		mimo.model.vouchedBy = 'A. Person';
		await mimo.model.load();
		mimo.model.draft.mode = 'start_at_level';
		await mimo.start();
		expect([mimo.model.untouched, mimo.model.draft.mode]).toEqual([null, 'compare']);
		expect(mimo.model.startAtLevelWhy).not.toBeNull();
	});

	it('will not start on a model the operator turned off, and offers Apply to remove it', async () => {
		const { mimo } = await screen({ 'mimo_random.model.load': () => ({ model: fresh() }) });
		fill(mimo);
		await mimo.model.load();
		mimo.model.draft.source = 'identify';
		expect(mimo.actions.start.enabled).toBe(false);
		expect(mimo.primary).toBe('apply');
		expect(mimo.actions.apply.enabled).toBe(true);
		expect(await mimo.apply()).toBe(true);
		expect(mimo.actions.start.enabled).toBe(true);
	});

	it('shows a model another client loaded as the choice, and leaves it when turned off here', async () => {
		const { mimo, on } = await screen();
		on({ model: fresh({ mode: 'compare' }) });
		expect([mimo.model.draft.source, mimo.model.draft.path, mimo.model.draft.mode]).toEqual(['model', PATH, 'compare']);
		expect(mimo.actions.start.enabled).toBe(true);
		mimo.model.draft.source = 'identify';
		on({ model: fresh({ mode: 'compare' }) });
		expect(mimo.model.draft.source).toBe('identify');
	});

	it('keeps the check on the Predict page and goes to the run when it engages', async () => {
		const { mimo, on, event, sent } = await screen();
		mimo.step = 'run';
		on({ state: 'review', phase: 'model_check', model: fresh({ waiting: 'check' }) });
		expect(mimo.step).toBe('predict');
		expect(mimo.actions.proceed).toMatchObject({ visible: true, enabled: false });
		expect(mimo.model.checkWhy).toBeNull();
		await mimo.model.check();
		expect(sent.at(-1)!.method).toBe('mimo_random.model.check');
		on({ state: 'running', phase: 'check_burst', model: fresh() });
		expect(mimo.step).toBe('predict');
		expect(mimo.model.checkWhy).not.toBeNull();
		event(structuredClone(EVENT.model), 'm-other');
		expect(mimo.status?.model?.checks).toHaveLength(0);
		event(structuredClone(EVENT.model));
		expect(mimo.status?.model?.checks[0].verdict).toBe('changed');
		on({ state: 'running', phase: 'engaged' });
		expect(mimo.step).toBe('run');
	});

	it('goes on past Changed only with a reason, and only when the run waits for one', async () => {
		const { mimo, on, sent } = await screen();
		on({ state: 'review', phase: 'model_check', model: fresh({ waiting: 'check' }) });
		expect(await mimo.model.acknowledge('A. Person', 'The mass is intended')).toBe(false);
		on({ state: 'review', phase: 'model_check', model: structuredClone(EVENT.model) });
		expect(mimo.actions.proceed.reason).toMatch(/Give a reason on the Predict page/);
		expect(await mimo.model.acknowledge('A. Person', '   ')).toBe(false);
		expect(sent).toEqual([]);
		expect(await mimo.model.acknowledge('A. Person', ' The mass is intended ')).toBe(true);
		expect(sent.at(-1)).toEqual({ method: 'mimo_random.model.acknowledge', params: { reason: 'The mass is intended', operator: 'A. Person' } });
	});

	it('stays on the page of a hold that the service told before it answered the start', async () => {
		let told = () => {};
		const { mimo, on } = await screen({ 'mimo_random.start': () => (told(), { ...mimo.status!, state: 'running', phase: 'sysid_noise' }) });
		told = () => on({ state: 'review', phase: 'earlier_hold', setup_hold: structuredClone(HELD_SETUP.setup_hold!) });
		expect(await mimo.start()).toBe(true);
		expect(mimo.status!.phase).toBe('earlier_hold');
		expect(mimo.step).toBe('predict');
	});

	it('goes on past a hold on the setup only with a reason, and only while the run waits for one', async () => {
		const { mimo, on, sent } = await screen();
		on({ state: 'running', phase: 'sysid', setup_hold: { ...HELD_SETUP.setup_hold!, waiting: false } });
		expect(await mimo.acknowledgeSetupHold('A. Person', 'It was looked at')).toBe(false);
		expect(mimo.setupHoldWhy).toMatch(/does not wait/);
		on({ state: 'review', phase: 'earlier_hold', setup_hold: structuredClone(HELD_SETUP.setup_hold!) });
		expect(mimo.step).toBe('predict');
		expect(mimo.actions.proceed).toMatchObject({ visible: true, enabled: false });
		expect(mimo.actions.proceed.reason).toMatch(/earlier hold is open on this setup/);
		expect(mimo.setupHoldWhy).toBeNull();
		expect(await mimo.acknowledgeSetupHold('A. Person', '  ')).toBe(false);
		expect(sent).toEqual([]);
		expect(await mimo.acknowledgeSetupHold('A. Person', ' It was looked at ')).toBe(true);
		expect(sent.at(-1)).toEqual({ method: 'mimo_random.model.acknowledge', params: { reason: 'It was looked at', operator: 'A. Person' } });
		expect(mimoLevelStatus(HELD_SETUP)).toEqual({ mark: 'hold', text: 'Held: an earlier hold on this setup was not acknowledged', tone: 'warn' });
	});

	it('offers no second check while a person is waited for, and none past the last', async () => {
		const { mimo, on, sent } = await screen();
		on({ state: 'review', phase: 'model_check', model: structuredClone(EVENT.model) });
		expect(mimo.model.checkWhy).toMatch(/does not take the place of a person's reason/);
		expect(mimo.model.acknowledgeWhy).toBeNull();
		expect(await mimo.model.check()).toBe(false);
		on({ model: fresh({ waiting: 'check', bursts: { played: 3, left: 0 } }) });
		expect(mimo.model.checkWhy).toMatch(/every check burst/);
		expect(mimo.model.acknowledgeWhy).not.toBeNull();
		expect(await mimo.model.check()).toBe(false);
		expect(sent).toEqual([]);
		on({ model: fresh({ waiting: 'check', bursts: { played: 2, left: 1 } }) });
		expect(mimo.model.checkWhy).toBeNull();
	});

	it('offers a person one way on besides stopping once the bursts are spent', async () => {
		const { mimo, on, sent } = await screen();
		const hold = { because: ['over_prediction' as const], message: 'No check burst is left in this run.', recorded: true };
		on({ state: 'review', phase: 'model_check', model: fresh({ waiting: 'identify', hold, bursts: { played: 3, left: 0 } }) });
		expect(mimo.model.checkWhy).toMatch(/Let it identify instead/);
		expect(mimo.actions.proceed.reason).toMatch(/Let the run identify instead/);
		expect(mimo.model.acknowledgeWhy).toBeNull();
		expect(await mimo.model.acknowledge('A. Person', '')).toBe(false);
		expect(await mimo.model.acknowledge('A. Person', 'The gauge is known to be noisy')).toBe(true);
		expect(sent).toEqual([{ method: 'mimo_random.model.acknowledge', params: { reason: 'The gauge is known to be noisy', operator: 'A. Person' } }]);
	});

	it('stores only an identification the run measured itself, and lists the model for the next load', async () => {
		const stored = { path: PATH, content_hash: HASH, ledger: '', already_stored_at: [], design: { name: 'Bracket' }, unit: { serial: 'SN 1' }, source: 'SIM', overall_db: -20, band_hz: [160, 1500], df_hz: 2 };
		const { mimo, on } = await screen({ 'mimo_random.model.store': () => ({ model: stored }), 'mimo_random.model.preview': () => ({ preview: PREVIEW }) });
		const gates = { coherence_min: 1, coherence_floor: 0.5, condition_max: 5, condition_limit: 1000, passed: true };
		expect(mimo.model.storeWhy).toMatch(/once the run holds for review or has ended/);
		on({ state: 'finished', phase: 'stopped' });
		expect(mimo.model.storeWhy).toMatch(/has none yet/);
		on({ state: 'finished', phase: 'stopped', gates, model: fresh() });
		expect(mimo.model.storeWhy).toMatch(/holds a stored model/);
		expect(mimo.model.nothingToStore).not.toBeNull();
		on({ model: fresh({ held: false, mode: 'compare' }), excluded: [1] });
		expect(mimo.model.storeWhy).toMatch(/excluded/);
		on({ model: undefined, excluded: [] });
		expect(mimo.model.nothingToStore).toBeNull();
		expect(mimo.model.storeWhy).toBe('Give a new folder for the model.');
		mimo.model.draft.store_path = PATH;
		mimo.model.draft.identity.design = 'Bracket';
		expect(await mimo.model.store()).toBe(true);
		expect(mimo.model.storedHere?.path).toBe(PATH);
		mimo.status = { ...mimo.status!, state: 'configured' };
		await mimo.model.useRecent(PATH);
		expect([mimo.model.draft.path, mimo.model.draft.hash]).toEqual([PATH, HASH]);
	});
});

describe('the words of a stored model', () => {
	it('tells every verdict apart without color: a word and a shape each', () => {
		const verdicts: MimoModelVerdict[] = ['current', 'drifted', 'changed', 'not_judged_setup', 'not_judged_burst', 'compared_only'];
		expect(verdicts.map((v) => VERDICT_WORDS[v].word)).toEqual(['Current', 'Drifted', 'Changed', 'Not Judged (Setup)', 'Not Judged (Burst)', 'Compared Only']);
		expect(new Set((['current', 'drifted', 'changed', 'not_judged_setup', 'compared_only'] as const).map((v) => VERDICT_WORDS[v].mark)).size).toBe(5);
	});

	it('uses the words of the test floor', () => {
		const all = JSON.stringify([MODE_WORDS, SETUP_WORDS, VERDICT_WORDS, PATTERN_WORDS, HOLD_WORDS]);
		expect(all).not.toMatch(/\bplant\b|\bshot\b|\brig\b|\u2014/i);
	});

	it('places a reading against the gates it was judged by, and no other', () => {
		const c = EVENT.model.checks[0];
		const at = (value: number, verdict: MimoModelVerdict = 'current') => gateWords({ ...c, verdict, reading: { ...c.reading!, worst_third_octave: { center_hz: 500, value } } } as MimoModelCheck);
		expect([at(0.04), at(0.07), at(0.2)]).toEqual(['Under the lower gate', 'Between the gates', 'Over the upper gate']);
		// Over the upper gate the run holds on any setup, so the row says so there too.
		expect([at(0.2, 'compared_only'), at(0.2, 'not_judged_setup')]).toEqual(['Over the upper gate', null]);
	});

	it('tells each gauge by a word and a shape, and names the worst', () => {
		const c = EVENT.model.checks[0];
		expect(worstGauge(c)?.channel).toBe(1);
		expect(worstGauge({ gauges: [] })).toBeNull();
		const [first, second] = c.gauges;
		const words = [first, { ...first, worst: { center_hz: 500, value: 0.07 } }, second, { ...second, judged: 0.9 }].map((g) => gaugeReadingWords(g, c.gates));
		expect(words.map((w) => w.word)).toEqual(['Over the upper gate', 'Between the gates', 'Not judged: 42% of the lines', 'Under the lower gate']);
		expect(new Set(words.map((w) => w.mark)).size).toBe(4);
		expect(burstsWords({ played: 1, left: 2 })).toBe('1 of 3 played, 2 left');
		expect(burstsWords({ played: 3, left: 0 })).toBe('3 of 3 played, none left');
	});

	it('names what the check sorted and where the change is', () => {
		expect(sortingWords({ pattern: 'one_gauge', gauges: [{ channel: 3, node: 101, direction: 'X+' }] })).toBe("One gauge disagrees with the rest: that sensor, its cable or its mounting (the model's channel 3 at 101X+).");
		expect(sortingWords({ pattern: 'common_gain', gain_change_db: 1.5 })).toContain('+1.5 dB');
		expect(extentWords(EVENT.model.checks[0].extent)).toBe('The change is in one part of the band, 500 to 630 Hz.');
		expect(extentWords(null)).toBeNull();
		expect(extentWords({ kind: 'one_drive', drive: 6 })).toBe('The change is from one drive: the model\'s channel 6.');
	});

	it('says the design, the unit, the level read and a difference', () => {
		expect(modelName(EVENT.model)).toBe('Bracket, B-1, revision A, serial SN 1');
		expect(modelName({ design: { name: 'Bracket' }, unit: null })).toBe('Bracket');
		expect(levelWords(fresh())).toBe("The one level stored, -20.1 dB from the model's own reference");
		expect(levelWords(fresh({ level: { index: 2, of: 3, overall_db: -6, chosen: 'highest', asked_db: null } }))).toBe("Level 2, the highest of the 3 stored, -6.0 dB from the model's own reference");
		expect(differenceWords({ part: 'channels', name: 'serial_number', outcome: 'only_in_test', model: null, test: '77', channel: 2 })).toEqual({ where: 'Channel 2: serial number', model: 'Not stated', test: '77' });
	});

	it('says how a model was made, its levels and its last checks', () => {
		expect(madeWords(PREVIEW.made)).toBe('Stored from a test, on the simulator, run 20261112-120000_mimo_random_m-0002');
		expect(madeWords({ ...PREVIEW.made, by: 'computed', run: null })).toBe("Worked out from a structure's definition, not measured");
		expect(levelsWords(PREVIEW)).toBe("The one level stored, -20.1 dB from the model's own reference");
		expect(levelsWords({ levels: [{ overall_db: -20, seconds: 40 }, { overall_db: -6, seconds: 20 }], level: { index: 1, of: 2, overall_db: -6, chosen: 'highest', asked_db: null } })).toBe("-20.0, -6.0 dB. Level 1, the highest of the 2 stored, -6.0 dB from the model's own reference");
		expect(ledgerWords(PREVIEW.ledger.last_own!)).toBe('1.6% off in the band at 500 Hz on channel 1, serial SN 1');
		expect(ledgerWords({ ...PREVIEW.ledger.last!, unit_serial: null, worst_third_octave: null, decided: null })).toBe('serial number not stated');
	});

	it('merges an event only into its own run', () => {
		const s = { run_id: 'm-0003' } as MimoStatus;
		expect(withModel(s, EVENT)?.model).toBe(EVENT.model);
		expect(withModel({ run_id: 'm-0004' } as MimoStatus, EVENT)?.model).toBeUndefined();
		expect(withModel(null, EVENT)).toBeNull();
	});

	it('titles every refusal the model verbs give', () => {
		for (const r of ['no_model', 'model_held', 'model_incomplete', 'model_exists', 'model_damaged', 'model_unreadable', 'model_hash_mismatch', 'model_mismatch', 'model_grid', 'model_incomplete_lines', 'start_at_level_refused', 'refresh_not_built', 'acknowledgment_awaited', 'check_playing', 'no_check_left', 'model_simulated', 'model_computed', 'model_hardware_off', 'person_only'])
			expect(refusalTitle(r), r).not.toBe('Not Done');
	});

	it('says on the level card that the run holds for the check, or for a person', () => {
		const at = (phase: MimoPhase, waiting: MimoModelStatus['waiting']) => mimoLevelStatus({ state: 'review', phase, model: fresh({ waiting }) } as MimoStatus);
		expect(at('model_check', 'check')).toEqual({ mark: 'hold', text: 'Held for the check of the stored model', tone: 'info' });
		expect(at('model_check', 'acknowledge')).toEqual({ mark: 'hold', text: 'Held: the response has changed from the stored model', tone: 'warn' });
		expect(at('check_burst', null).mark).toBe('identify');
		const spent = (left: number) => mimoLevelStatus({ state: 'review', phase: 'model_check', model: fresh({ waiting: 'identify', bursts: { played: 3 - left, left } }) } as MimoStatus).text;
		expect(spent(0)).toBe('Held: no check burst is left, and none could be judged');
		expect(spent(2)).toBe('Held: another check burst would read no better');
		// Held only for what an earlier run left open, nothing is said to have changed.
		const hold = (because: MimoModelHoldReason[]) => fresh({ waiting: 'acknowledge', hold: { because, message: 'Held.', recorded: true } });
		const words = (because: MimoModelHoldReason[]) => mimoLevelStatus({ state: 'review', phase: 'model_check', model: hold(because) } as MimoStatus).text;
		expect(words(['earlier_hold'])).toBe('Held: an earlier check of the stored model was not acknowledged');
		expect(words(['resonance', 'earlier_hold'])).toMatch(/has changed/);
		// A burst ended early says that, whatever else holds, and so does a comparison.
		expect(words(['over_prediction', 'earlier_hold'])).toBe('Held: a response read far over what the stored model predicts');
		const compared = { ...hold(['one_gauge', 'polarity']), mode: 'compare' as const };
		expect(mimoLevelStatus({ state: 'review', phase: 'model_check', model: compared } as MimoStatus).text).toBe('Held: a gauge disagrees with the stored model');
		expect(words(['ledger_unusable'])).toBe("Held: the record of the stored model's earlier checks cannot be used");
		expect(words(['resonance', 'ledger_unusable'])).toMatch(/has changed/);
	});

	it('says what a ledger that cannot be used and a hold that was not written do to the next run', () => {
		expect(ledgerProblemWords('The ledger beside the folder is another model\'s.')).toMatch(/^The ledger beside the folder is another model's\. So a hold .* holds for a person after its check\. .* starts a new ledger, and the old file is kept\.$/);
		expect(notRecordedWords('It held because of X.')).toMatch(/^It held because of X\. Each load in Step or Start at Level tries again\. Compare .* can be loaded\.$/);
	});

	it('says where an acknowledgment was kept, and which folders have the same measurement', () => {
		expect(recordedWords(['/m/a.ledger.json', '/d/model_holds/1.json'])).toBe('Recorded in /m/a.ledger.json and /d/model_holds/1.json.');
		expect(recordedWords(['/d/model_holds/1.json'])).toMatch(/ledger could not take it\. Recorded in the service's register of holds only, \/d\/model_holds\/1\.json\.$/);
		expect(recordedWords(['/d/model_holds/1.json'], true)).toBe("Recorded in the service's register of holds, /d/model_holds/1.json.");
		expect(recordedWords([])).toBe('');
		expect(alreadyStoredWords(['/m/a', '/m/b'])).toBe('The same measurement is already stored in /m/a, /m/b. A hold on one of these folders is a hold on all of them.');
	});

	it('says every hold that is open before a run, where each is kept, and what they do to the next', () => {
		const [h] = openHolds({ history: PREVIEW.ledger });
		expect(openHoldWords(h)).toMatch(/: read Changed, .* on serial SN 1\. The reading is over the upper gate\. Model in \/home\/operator\/hertzforge\/models\/bracket, ledger entry \d+\.$/);
		expect(openHoldWords({ ...h, seq: null, unit_serial: null, why: null })).toMatch(/on a unit whose serial number was not stated\. Model in .*bracket, not in its ledger\.$/);
		// one that a Model Finder run left is told as that, not as a check of a model
		expect(openHoldWords({ ...h, test: 'model_finder', seq: null, folder: '/data/mf-1', run_uid: 'mf-1', unit_serial: '0007', why: 'the last step was abrupt' })).toMatch(/: a Model Finder run held, on serial 0007\. The last step was abrupt\. Run mf-1, in \/data\/mf-1\.$/);
		expect(openHoldsEffect(2)).toMatch(/whichever model it uses, whatever that reads and whichever unit is on the station/);
		expect(closedWords([{ seq: 2, run_uid: 'u-1', folder: '/m/a' }, { seq: null, run_uid: 'u-2', folder: '/m/b' }])).toBe('It closed 2 holds: ledger entry 2 of /m/a; run u-2 of /m/b.');
	});

	it('lists the load in the setup summary only when a model is chosen and not loaded', () => {
		const zero = { errors: 0, warnings: 0 };
		const of = (model: { ready: boolean } | null) =>
			missingList(summarize({ draft: defaultMimoSetup(), channels: { controls: [], drives: [], limits: [] } as never, space: { kind: 'physical', dofs: [], response: null, drive: null, from: 'operator' }, labels: [], ref: null, refBusy: false, law: null, lawsLoaded: true, check: null, counts: { channels: zero, reference: zero, control: zero, schedule: zero, record: zero, identification: zero, limits: zero }, setupStatus: 'none', model })).filter((m) => m.text.includes('stored model')).length;
		expect([of(null), of({ ready: true }), of({ ready: false })]).toEqual([0, 0, 1]);
	});
});
