/**
 * A single-shaker test started from a stored model: what is sent, what the run's actions wait on,
 * and how the check and a hold are shown. The golden model stands in for the service's.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { RequestError, ServiceClient } from '$lib/protocol/client.svelte';
import type { MimoModelPreview } from '$lib/protocol/mimo';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { AcquireState } from '../store.svelte';
import { mixedPrimary } from '../mixed/mixedVerbs';
import { TwrStore } from '../twr/twrStore.svelte';
import { twrBarActions, type TwrVerbContext } from '../twr/twrVerbs';
import { levelStatus, refusalTitle } from '../words';
import { HOLD_WORDS, VERDICT_WORDS, defaultModelDraft, loadParams, modeNotOffered, refreshWords, seconds, timeRows, type ModelStatus } from './model';
import { NO_MODEL, type StoredModel } from './storedModel.svelte';

const golden = (file: string) => JSON.parse(readFileSync(resolve(process.cwd(), `../schema/golden/${file}.json`), 'utf-8'));
const MODEL = golden('event_random_model').data.model as ModelStatus;
const PREVIEW = golden('response_mimo_random_model_preview').result.preview as MimoModelPreview;
/** The golden's model as it is before any check. */
const fresh = (more: Partial<ModelStatus> = {}): ModelStatus => ({ ...structuredClone(MODEL), checks: [], waiting: null, check_seconds: 0, mode: 'step', mode_in_force: 'step', check_after: false, level: { ...MODEL.level, asked_db: null }, ...more });
const held = (more: Partial<ModelStatus>) => ({ state: 'review', phase: 'model_check', model: { ...structuredClone(MODEL), ...more } });

type Answers = Record<string, (params: Record<string, unknown>) => unknown>;

/** Random's screen in control, its setup applied; `answers` stand in for the service's model verbs. */
async function screen(answers: Answers = {}) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	if (Number.isNaN(acq.setup.control.drive_ceiling_vrms)) acq.setup.control.drive_ceiling_vrms = 10;
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	const sent: { method: string; params: Record<string, unknown> }[] = [];
	const real = client.request.bind(client);
	client.request = (async (method: string, params: Record<string, unknown> = {}) => {
		if (/\.(model\.\w+|configure)$/.test(method)) sent.push({ method, params });
		return answers[method] ? answers[method](params) : real(method, params);
	}) as typeof client.request;
	expect(await acq.apply()).toBe(true);
	sent.length = 0;
	const on = (s: object) => (acq as unknown as { onState(s: object): void }).onState({ ...acq.run!, ...s });
	return { acq, model: acq.model, sent, on };
}

function fill(m: StoredModel) {
	m.draft.source = 'model';
	m.draft.path = MODEL.path;
	m.draft.hash = MODEL.content_hash;
	m.draft.identity.design = 'Bracket';
}

const LOAD: Answers = { 'random.model.load': () => ({ model: fresh() }) };

describe('choosing and loading', () => {
	it('identifies unless told otherwise: Start waits for nothing new', async () => {
		const { acq, model } = await screen();
		expect(model.draft.source).toBe('identify');
		expect(model.gate).toEqual(NO_MODEL);
		expect(acq.actions.start).toMatchObject({ enabled: true, reason: null });
	});

	it('holds Start until the chosen model is loaded, and again when an entry changes', async () => {
		const { acq, model, sent } = await screen(LOAD);
		fill(model);
		expect(acq.actions.start.reason).toBe('Load the stored model first, on the Control tab.');
		expect(acq.model.host.places.article).toBe('on the Run Record tab');
		model.draft.mode = 'step';
		expect(await model.load()).toBe(true);
		expect(sent.map((s) => s.method)).toEqual(['random.model.load']);
		expect(sent[0].params).toMatchObject({ path: MODEL.path, content_hash: MODEL.content_hash, mode: 'step' });
		expect(acq.actions.start.enabled).toBe(true);
		model.draft.identity.serial = 'SN 2';
		expect(acq.actions.start.reason).toMatch(/has changed since it was loaded/);
	});

	it('configures a run that ended before it loads, though the setup is the same', async () => {
		const { model, sent, on } = await screen(LOAD);
		on({ state: 'finished', phase: 'stopped' });
		fill(model);
		expect(model.applyBeforeLoad).toBe(true);
		expect(await model.load()).toBe(true);
		expect(sent.map((s) => s.method)).toEqual(['random.configure', 'random.model.load']);
	});

	it('will not start on a model the operator turned off, and Apply Setup removes it', async () => {
		const { acq, model } = await screen(LOAD);
		fill(model);
		await model.load();
		model.draft.source = 'identify';
		expect(model.toRemove).toBe(true);
		expect(acq.actions.start.enabled).toBe(false);
		expect(acq.actions.apply.enabled).toBe(true);
		expect(acq.primary).toBe('apply');
	});

	it('previews without loading, and forgets the hash with the folder', async () => {
		const { model, sent } = await screen({ 'random.model.preview': () => ({ preview: PREVIEW }) });
		fill(model);
		expect(await model.preview()).toBe(true);
		expect(sent.map((s) => s.method)).toEqual(['random.model.preview']);
		expect(sent[0].params).not.toHaveProperty('content_hash');
		expect(model.draft.hash).toBe(PREVIEW.content_hash);
		model.setPath('/models/other');
		expect([model.previewed, model.draft.hash]).toEqual([null, '']);
	});

	it('asks to apply the setup when the preview says the table changed since', async () => {
		const read = structuredClone(PREVIEW);
		read.comparison = { ...read.comparison!, table_changed: true };
		const { model } = await screen({ 'random.model.preview': () => ({ preview: read }) });
		fill(model);
		expect(model.setupDiffers).toBe(false);
		await model.preview();
		expect([model.setupDiffers, model.applyBeforeLoad]).toEqual([true, true]);
	});

	it('asks for the check after the run only when it is ticked, in Compare too', () => {
		const d = { ...defaultModelDraft(), path: '/m', hash: MODEL.content_hash, mode: 'compare' as const };
		expect(d.check_after).toBe(false);
		expect(loadParams(d, null, '', [1], true)).not.toMatchObject({ check_after: true });
		expect(loadParams({ ...d, check_after: true }, null, '', [1], true)).toMatchObject({ check_after: true });
		expect(loadParams({ ...d, check_after: true }, null, '', [1], false)).not.toMatchObject({ check_after: true });
	});

	it('says again for every run that nothing was touched', async () => {
		const { model } = await screen();
		model.untouched = 'Nothing was moved';
		model.vouchedBy = 'Robin Person';
		model.draft.mode = 'start_at_level';
		model.started();
		expect([model.untouched, model.vouchedBy, model.draft.mode]).toEqual([null, '', 'compare']);
	});
});

describe('the check and a hold', () => {
	it('opens the check over the plots while the run holds for it, and closes it as the run goes on', async () => {
		const { acq, model, on } = await screen();
		on(held({ checks: [], waiting: 'check' }));
		expect([model.page, model.holding]).toEqual(['check', true]);
		expect(acq.actions.proceed).toMatchObject({ enabled: false });
		expect(acq.actions.proceed.reason).toMatch(/holds for the check of the stored model/);
		on({ state: 'running', phase: 'check_burst' });
		expect([model.page, model.playing]).toEqual(['check', true]);
		on({ state: 'running', phase: 'engaged' });
		expect(model.page).toBeNull();
	});

	it('is let go only with a reason, and offers no other check while it waits for one', async () => {
		const { model, sent, on } = await screen({ 'random.model.acknowledge': () => ({ state: 'running', phase: 'engaged' }) });
		on(held({ waiting: 'acknowledge' }));
		expect(model.checkWhy).toMatch(/does not take the place/);
		expect(await model.check()).toBe(false);
		expect(await model.acknowledge('Robin Person', '  ')).toBe(false);
		expect(await model.acknowledge(' ', 'The mass is meant')).toBe(false);
		expect(sent).toEqual([]);
		expect(await model.acknowledge(' Robin Person ', ' The mass is meant ')).toBe(true);
		expect(sent[0]).toEqual({ method: 'random.model.acknowledge', params: { reason: 'The mass is meant', operator: 'Robin Person' } });
	});

	it('takes the last check in place of a burst, and asks once when it is refused', async () => {
		const { model, sent, on } = await screen({
			'random.model.check': () => {
				throw new RequestError('refused', 'Five minutes have passed.', 'random.model.check', 'no_recent_check' as never, {});
			}
		});
		const last = { ...MODEL.history.last!, kind: 'before_test' };
		on(held({ checks: [], waiting: 'check', history: { ...MODEL.history, last } }));
		expect(model.recentWhy).toMatch(/^No check was made after the last test/);
		on(held({ checks: [], waiting: 'check', history: { ...MODEL.history, last: { ...last, kind: 'after_test' } } }));
		expect(model.recentWhy).toBeNull();
		expect(await model.useLastCheck()).toBe(false);
		expect(sent[0].params).toEqual({ recent: true });
		expect(model.recentWhy).toMatch(/would not take the last check/);
		expect(model.checkWhy).toBeNull();
	});

	it('does not offer the last check when it read Changed', async () => {
		const { model, on } = await screen();
		on(held({ checks: [], waiting: 'check', history: { ...MODEL.history, last: { ...MODEL.history.last!, kind: 'after_test', verdict: 'changed' } } }));
		expect(model.recentWhy).toMatch(/last check read Changed, so it cannot stand/);
	});

	it('stores only what a run measured itself', async () => {
		const { model, on } = await screen();
		on({ state: 'finished', phase: 'stopped', model: fresh({ held: true }) });
		expect(model.nothingToStore).toMatch(/holds a stored model/);
		on({ model: undefined });
		expect(model.nothingToStore).toBeNull();
		expect(model.storeWhy).toBe('Give a new folder for the model.');
	});

	it("puts the service's newer word on the present run's model", async () => {
		const { acq, model, on } = await screen();
		on({ model: fresh() });
		model.host.setModel(fresh({ waiting: 'acknowledge' }));
		expect(acq.run?.model?.waiting).toBe('acknowledge');
	});
});

describe('the other test types', () => {
	const verbs = (more: Partial<TwrVerbContext>) => ({ run: { state: 'configured', mode: 'auto' }, connected: true, controller: true, setup: 'applied', setupErrors: 0, busy: null, pending: null, ...more }) as TwrVerbContext;

	it('TWR and Mixed Mode wait on the same gate', () => {
		const wait = { remove: false, startWhy: 'Load the stored model first.', proceedWhy: null };
		expect(twrBarActions(verbs({})).start.enabled).toBe(true);
		expect(twrBarActions(verbs({ model: wait })).start).toMatchObject({ enabled: false, reason: 'Load the stored model first.' });
		expect(mixedPrimary({ ...verbs({ model: { ...wait, remove: true } }) } as never)).toBe('apply');
	});

	it('TWR has no Start at Level, and names its own section', () => {
		const acq = new AcquireState(new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) }), { session: null, local: null });
		const twr = new TwrStore(acq, { local: null });
		expect([twr.model.host.startAtLevel, acq.model.host.startAtLevel]).toEqual([false, true]);
		expect(twr.model.host.places.source).toBe('in the Identification section');
	});
});

describe('the words', () => {
	it('tells every verdict apart by a word and a shape', () => {
		const all = Object.values(VERDICT_WORDS);
		expect(new Set(all.map((v) => v.word)).size).toBe(all.length);
		expect(all.every((v) => v.mark && v.word)).toBe(true);
	});

	it('has a line for every reason to hold, and a title for every refusal', () => {
		expect(HOLD_WORDS).toMatchObject({ added_up: expect.any(String), changed_in_run: expect.any(String), earlier_hold: expect.any(String) });
		for (const r of ['model_is_refresh', 'model_other_structure', 'model_hardware_off', 'no_recent_check', 'start_at_level_not_offered']) expect(refusalTitle(r)).not.toBe(refusalTitle(null, 'refused'));
	});

	it('gives the time with and without the burst as the service gives it', () => {
		const t = MODEL.time!;
		const rows = timeRows(t);
		expect(rows.map((r) => r.id)).toEqual(['identify', 'model']);
		expect(rows[1].burst).not.toBe(rows[1].without);
		expect(seconds(40)).toMatch(/40/);
	});

	it('says which refresh a run starts from, and nothing when there is none', () => {
		expect(refreshWords(undefined)).toBeNull();
		expect(refreshWords({ used: null, problem: null }, 'step')).toBe('The run starts from the model as it was measured.');
		expect(refreshWords({ used: null, problem: null }, 'compare')).toBe('The run is compared with the model as it was measured.');
	});

	it('knows a mode the test type does not offer from one that waits', () => {
		const no = { allowed: false, refusal: { reason: 'start_at_level_not_offered', message: 'TWR has none.' } };
		const p = { ...PREVIEW, modes: { ...PREVIEW.modes, start_at_level: no } } as MimoModelPreview;
		expect([modeNotOffered(p, 'start_at_level'), modeNotOffered(p, 'step')]).toEqual([true, false]);
	});

	it('names the hold for the check on the level card, not a review', () => {
		expect(levelStatus({ state: 'review', phase: 'model_check' } as never, null as never).text).toMatch(/check of the stored model/);
	});
});
