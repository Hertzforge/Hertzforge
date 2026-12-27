/**
 * The MIMO Random store over the real client and codec: the station and table from the mock
 * control service, and the `mimo_random.*` and `laws.*` answers given here. What it shows comes
 * from those answers: the reference the service built (refused until its repair is accepted),
 * the dry run's findings on the field and channel they name, and the law's parameters.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { ChannelRow } from '$lib/protocol/types';
import type { LawEntry, MimoReferenceResult, MimoValidation } from '$lib/protocol/mimo';
import { RequestError } from '$lib/protocol/client.svelte';
import type { MimoStatus } from '$lib/protocol/mimo';
import { RunOpen, workspaceForRun } from '../runOpen.svelte';
import { AcquireState } from '../store.svelte';
import { recordProblem } from '../words';
import { fromMimoSetup } from './mimoOpen';
import { ensureSettings } from './mimoSetup';
import { MimoState } from './mimoStore.svelte';

function row(index: number, role: ChannelRow['role'], description: string): ChannelRow {
	const drive = role === 'drive';
	return {
		index,
		enabled: true,
		description,
		role,
		physical: null,
		interface: 'single_ended',
		iepe_bias_v: null,
		units: drive ? 'V' : 'g',
		sensitivity_mv_per_eu: drive ? 1000 : 100,
		range_max: drive ? 10 : 100,
		polarity: 'positive',
		control_group: null,
		abort: { accel_g: null, velocity_ips: null, displacement_mil: null }
	};
}

const LAW: LawEntry = {
	id: 'pinv_closed',
	world: 'mimo',
	builtin: true,
	name: 'pseudo-inverse, closed loop',
	version: '1.0.0',
	author: 'Hertzforge',
	summary: 'The default law.',
	sha256: null,
	check: { status: 'built_in', date: null, tool_version: null, cases: [], hardware: true, message: 'Built in.' },
	params: [{ key: 'convergence', label: 'Convergence', help: '', kind: 'number', unit: '', min: 0, max: 1, step: 0.05, default: 0.5 }],
	diagnostics: [],
	shapes: ['square'],
	needs: []
};

function refResult(ok: boolean): MimoReferenceResult {
	return {
		ok,
		reference: ok ? { kind: 'file', path: '/data/references/abc', sha256: 'd'.repeat(64) } : null,
		labels: ['Front', 'Rear'],
		unit: 'g',
		df_hz: 2,
		band_hz: [20, 1000],
		lines: 491,
		errors: ok ? [] : [{ reason: 'reference_not_psd', field: 'reference', message: 'On 4 lines the coherences and phases cannot all hold at once.' }],
		warnings: ok ? [{ reason: 'reference_repaired', field: 'reference', message: '4 lines were repaired.' }] : [],
		psd: { violations: 4, min_eigenvalue_ratio: -0.4, worst_hz: 24, lines_hz: [24], repair: { lines: 4, clamped: 4, max_change: 0.3, pairs: [] }, repair_accepted: ok },
		transforms: { response: null, drive: null },
		provenance: null,
		views: []
	};
}

const VALIDATION: MimoValidation = {
	ok: false,
	errors: [{ reason: 'out_of_range', field: 'setup.channels.drives[1].peak_v', message: "A drive's peak is at least its rms ceiling and at most 10 V." }],
	warnings: [],
	shape: { controls: 2, drives: 2, space: 'physical', dofs: null, shape: 'square' },
	transforms: { response: null, drive: null },
	reference: null,
	feasibility: [],
	law: { id: 'pinv_closed', name: 'pseudo-inverse, closed loop', version: '1.0.0', sha256: null, admitted: true }
};

const until = async (cond: () => boolean, ms = 4000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error('timed out waiting');
		await new Promise((r) => setTimeout(r, 5));
	}
};

async function screen() {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer(), 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	const sent: { method: string; params: Record<string, unknown> }[] = [];
	let repairAccepted = false;
	let startRefused = false;
	let validation = VALIDATION;
	let drawn: unknown[] = [];
	let onService: MimoValidation | null = null;
	const real = client.request.bind(client);
	// The MIMO methods answer from here; everything else goes to the mock service.
	client.request = (async (method: string, params: Record<string, unknown> = {}) => {
		sent.push({ method, params });
		if (method === 'laws.list') return { laws: [LAW], problems: [] };
		if (method === 'mimo_random.status') return { run_id: null, state: 'unconfigured', phase: 'idle' };
		if (method === 'mimo_random.report') return { report: null };
		if (method === 'mimo_random.validate') return { validation: onService };
		if (method === 'mimo_random.reference.build_breakpoints') return refResult(repairAccepted || params.repair === true);
		if (method === 'mimo_random.setup') return { validation, reference: { views: drawn } };
		if (method === 'mimo_random.start' && startRefused)
			throw new RequestError('refused', "The run's record could not be written, so the run did not arm: /data/x (Read-only file system). Choose a data folder that can be written.", 'mimo_random.start', 'record_unwritable', { path: '/data/x', reason: 'Read-only file system' });
		return real(method, params);
	}) as typeof client.request;
	const mimo = new MimoState(acq, { local: null, checkDelayMs: 0 });
	acq.rows = [row(1, 'control', 'Front'), row(2, 'control', 'Rear'), row(3, 'drive', 'Shaker A'), row(4, 'drive', 'Shaker B')];
	// What the store's watch does as rows change.
	ensureSettings(acq.rows, mimo.setup);
	await mimo.sync();
	return { client, acq, mimo, sent, accept: () => (repairAccepted = true), refuseStart: () => (startRefused = true), answer: (v: MimoValidation) => (validation = v), draws: (views: unknown[]) => (drawn = views), holds: (v: MimoValidation) => (onService = v) };
}

describe('the MIMO Random store', () => {
	it('reads the law catalog and starts the law at its defaults', async () => {
		const { mimo } = await screen();
		expect(mimo.law?.id).toBe('pinv_closed');
		expect(mimo.setup.law.params.convergence).toBe(0.5);
		mimo.setup.law.params.convergence = 2;
		expect(mimo.fieldErrors['law.params.convergence']).toEqual(['From 0 to 1.']);
	});

	it('shows the service\'s refusal of the reference until the repair is accepted', async () => {
		const { mimo, sent } = await screen();
		for (const l of mimo.labels) mimo.setup.reference.tables[l] ??= [];
		mimo.setup.reference.tables.Front = [{ freq_hz: 20, kind: 'psd', psd_g2_hz: 0.01, slope_db_oct: NaN, alarm_db: null, abort_db: null }];
		mimo.setup.reference.tables.Rear = [{ freq_hz: 20, kind: 'psd', psd_g2_hz: 0.01, slope_db_oct: NaN, alarm_db: null, abort_db: null }];
		await mimo.buildReference();
		const build = sent.filter((s) => s.method === 'mimo_random.reference.build_breakpoints').at(-1)!;
		expect((build.params.tables as { label: string }[]).map((t) => t.label)).toEqual(['Front', 'Rear']);
		expect(build.params.repair).toBe(false);
		expect(mimo.reference).toBeNull();
		expect(mimo.wire).toBeNull();
		expect(mimo.fieldErrors.reference).toEqual(['On 4 lines the coherences and phases cannot all hold at once.']);
		expect(mimo.counts.reference.errors).toBe(1);
		expect(mimo.pending).toBe('The setup needs its reference first.');

		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		expect(mimo.reference).toEqual({ kind: 'file', path: '/data/references/abc', sha256: 'd'.repeat(64) });
		expect(mimo.fieldErrors.reference).toBeUndefined();
		expect(mimo.fieldWarnings.reference).toEqual(['4 lines were repaired.']);
		expect(mimo.wire?.reference.kind).toBe('file');
	});

	it('puts the dry run\'s finding on the drive it names, by channel', async () => {
		const { mimo, sent } = await screen();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		await mimo.checkSetup();
		const dry = sent.filter((s) => s.method === 'mimo_random.setup').at(-1)!;
		expect(dry.params.dry_run).toBe(true);
		expect(mimo.fieldErrors['drive.4.peak_v']).toEqual(["A drive's peak is at least its rms ceiling and at most 10 V."]);
		expect(mimo.counts.channels.errors).toBe(1);
		// The editor and the service on the same value are one error.
		mimo.setup.drives['4'].peak_v = 30;
		await mimo.checkSetup();
		expect(mimo.fieldErrors['drive.4.peak_v']).toHaveLength(1);
		// An edit makes the dry run stale: its finding is no longer shown.
		mimo.setup.drives['4'].peak_v = 5;
		await until(() => mimo.fieldErrors['drive.4.peak_v'] === undefined);
	});

	it("holds back the simulator's size finding while the table's edits are not yet applied", async () => {
		const { acq, mimo, answer } = await screen();
		const size = 'The simulator plays a standard structure of 4 by 4, 12 by 6, 24 by 24 or 72 by 24 (inputs by drives), and this table has 1 input and 1 drive; enable that many rows to run on the simulator.';
		answer({ ...VALIDATION, errors: [{ reason: 'plant_unknown', field: 'setup.channels', message: size }] });
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		await mimo.checkSetup();
		// The dry run counted the service's table; the edited one goes with Apply and is counted then.
		expect(acq.tableDirty).toBe(true);
		expect(mimo.checkErrors).toEqual([]);
		expect(mimo.counts.channels.errors).toBe(0);
		// With the table applied, the finding is about the table the run would use, and it shows.
		acq.baseRows = JSON.parse(JSON.stringify(acq.rows)) as ChannelRow[];
		expect(acq.tableDirty).toBe(false);
		expect(Object.values(mimo.fieldErrors).flat()).toContain(size);
		expect(mimo.counts.channels.errors).toBe(1);
	});

	it('offers Apply first, and Start only once the setup is held', async () => {
		const { mimo } = await screen();
		expect(mimo.actions.apply.visible).toBe(true);
		expect(mimo.actions.start.visible).toBe(false);
		expect(mimo.actions.arm.visible).toBe(false);
		expect(mimo.primary).toBe('apply');
		expect(mimo.actions.apply.enabled).toBe(false);
		expect(mimo.actions.apply.reason).toBe('Take control to apply the setup.');
	});

	it("does not count a drive row's advisory note as a warning on Channels", async () => {
		const { mimo, answer } = await screen();
		answer({
			...VALIDATION,
			ok: true,
			errors: [],
			warnings: [
				{ reason: 'drive_channel_present', field: 'setup.channels', channel: 3, message: 'channel 3 is a drive output; a hardware station checks Range x Sensitivity at arming' },
				{ reason: 'out_of_range', field: 'setup.channels.drives[0].ceiling_vrms', message: 'A real warning.' }
			]
		} as MimoValidation);
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		await mimo.checkSetup();
		expect(Object.values(mimo.fieldWarnings).flat()).toContain('A real warning.');
		expect(Object.values(mimo.fieldWarnings).flat().join(' ')).not.toMatch(/drive output/);
		expect(mimo.counts.channels.warnings).toBe(1);
	});

	it('reads the limits in force from the service, whichever client set them', async () => {
		const { mimo, holds } = await screen();
		expect(mimo.heldCheck).toBeNull();
		const limits = [{ channel: 5, label: 'Tip', unit: 'g', ceiling: 0.1, abort_margin_db: 3 }];
		holds({ ...VALIDATION, ok: true, errors: [], limits });
		await mimo.sync();
		expect(mimo.heldCheck?.limits).toEqual(limits);
		// this screen's own draft has none of them
		expect(mimo.setup.limits).toEqual({});
	});

	it('leaves the limited motions a reference carries alone until told to hold them, and warns', async () => {
		const { mimo, sent, answer } = await screen();
		const sha256 = 'e'.repeat(64);
		const said = "The reference carries limited motions this run does not hold: RZ.";
		answer({ ...VALIDATION, ok: true, errors: [], reference_motions: { sha256, motions: ['RZ'], held: false }, warnings: [{ reason: 'reference_motions_not_held', field: 'setup.channels.reference_limits', message: said }] });
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		await mimo.checkSetup();
		const channels = () => (sent.filter((s) => s.method === 'mimo_random.setup').at(-1)!.params.setup as { channels: Record<string, unknown> }).channels;
		expect('reference_limits' in channels()).toBe(false);
		expect(mimo.fieldWarnings['channels.reference_limits']).toEqual([said]);
		expect(mimo.counts.limits.warnings).toBe(1);
		mimo.holdMotions(true);
		await mimo.checkSetup();
		expect(channels().reference_limits).toEqual({ sha256, abort_margin_db: 3 });
		mimo.holdMotions(false);
		expect(mimo.setup.reference_limits).toBeNull();
	});

	it('shows the headroom warnings on the limit they are of, and does not hold back Apply', async () => {
		const { mimo, answer } = await screen();
		const under = 'The reference itself is over the ceiling of virtual limit "Lean".';
		const far = 'The limit cannot act.';
		answer({
			...VALIDATION, ok: true, errors: [],
			warnings: [
				{ reason: 'virtual_limit_under_reference', field: 'setup.channels.virtual_limits[0]', message: under },
				{ reason: 'virtual_limit_out_of_reach', field: 'setup.channels.virtual_limits[1]', message: far }
			]
		});
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		await mimo.checkSetup();
		expect(mimo.fieldWarnings['channels.virtual_limits.0']).toEqual([under]);
		expect(mimo.fieldWarnings['channels.virtual_limits.1']).toEqual([far]);
		expect(mimo.counts.limits.warnings).toBe(2);
		expect(mimo.setupErrorCount).toBe(0);
	});

	it('shows the false-abort warning on the frames per loop, and does not hold back Apply', async () => {
		const { mimo, answer } = await screen();
		const said = 'A limit held exactly at its ceiling would abort by scatter.';
		answer({ ...VALIDATION, ok: true, errors: [], warnings: [{ reason: 'limit_trips_by_scatter', field: 'setup.estimation.frames_per_loop', message: said }] });
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		await mimo.checkSetup();
		expect(mimo.fieldWarnings['estimation.frames_per_loop']).toEqual([said]);
		expect(mimo.counts.control.warnings).toBe(1);
		expect(mimo.setupErrorCount).toBe(0);
	});

	it('refuses Start while the channel table is restored and not applied, and offers Apply after a run ends', async () => {
		const { acq, mimo } = await screen();
		await acq.claim();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		acq.baseRows = JSON.parse(JSON.stringify(acq.rows)) as ChannelRow[];
		const key = mimo.key;
		mimo.held = { runId: 'm-0001', key };
		mimo.status = { ...(mimo.status ?? {}), run_id: 'm-0001', state: 'configured', phase: 'idle' } as MimoStatus;
		expect(mimo.actions.start.enabled).toBe(true);
		acq.server = { ...acq.server!, restored: { source: 'kept', name: 'channel_table.json', at_unix: 0, at: '2026-12-13 19:44:35 UTC' } };
		expect(mimo.actions.start.enabled).toBe(false);
		expect(mimo.actions.start.reason).toMatch(/^Review and apply the channel table first/);
		acq.server = { ...acq.server!, restored: undefined };
		// The run ended on this setup: Apply makes the next run, not "already held".
		mimo.status = { ...mimo.status!, state: 'finished', phase: 'stopped' } as MimoStatus;
		expect(mimo.primary).toBe('apply');
		expect(mimo.actions.apply.enabled).toBe(true);
	});

	it('offers New Run once a run has ended, for the setup that run had and no other', async () => {
		const { acq, mimo, sent } = await screen();
		await acq.claim();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		acq.baseRows = JSON.parse(JSON.stringify(acq.rows)) as ChannelRow[];
		mimo.held = { runId: 'm-0001', key: mimo.key };
		mimo.status = { ...(mimo.status ?? {}), run_id: 'm-0001', state: 'running', phase: 'full_level' } as MimoStatus;
		expect(mimo.actions.reset.visible).toBe(false);
		mimo.status = { ...mimo.status!, state: 'finished', phase: 'stopped' } as MimoStatus;
		expect(mimo.actions.reset).toEqual({ visible: true, enabled: true, reason: null });
		// Edited since, or another screen's: applying it would replace the run's setup without a word.
		const before = sent.length;
		mimo.setup.schedule.full_level_s += 1;
		expect(mimo.actions.reset.reason).toMatch(/^The setup changed/);
		mimo.held = null;
		expect(mimo.actions.reset.reason).toMatch(/^The run had another setup/);
		expect(await mimo.reset()).toBe(false);
		expect(sent.slice(before).filter((s) => s.method === 'mimo_random.setup')).toEqual([]);
	});

	it('says in the Run card what a hold waits for, whoever has control', async () => {
		const { mimo } = await screen();
		const at = (phase: string, more: object = {}) => {
			mimo.status = { ...(mimo.status ?? {}), run_id: 'm-0001', state: 'review', phase, prediction: null, ...more } as MimoStatus;
			return mimo.reviewWords;
		};
		expect(mimo.isController).toBe(false);
		expect(at('awaiting_review')).toBe('Identification passed. Nothing drives at test level until you proceed.');
		expect(at('gate_failed')).toMatch(/^A gate failed/);
		expect(at('prediction_exceeded')).toMatch(/more than its ceiling/);
		expect(at('awaiting_review', { prediction: { drives_pass: false } })).toMatch(/more than its ceiling/);
		// the stored model's own card says what its check waits for
		expect(at('model_check')).toBeNull();
	});

	it('shows the last run\'s prediction until the draft is another setup', async () => {
		const { mimo } = await screen();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		const s = mimo as unknown as { setHeld(h: { runId: string; key: string }): void };
		const prediction = { drives_pass: true } as MimoStatus['prediction'];
		mimo.status = { ...(mimo.status ?? {}), run_id: 'm-0001', state: 'review', phase: 'awaiting_review', prediction } as MimoStatus;
		s.setHeld({ runId: 'm-0001', key: mimo.key });
		mimo.status = { ...mimo.status, state: 'finished' } as MimoStatus;
		expect(mimo.prediction).toEqual(prediction);
		mimo.setup.schedule.full_level_s += 1;
		expect(mimo.prediction).toBeNull();
		// a run under way shows its own, whatever is edited
		mimo.status = { ...mimo.status, state: 'review' } as MimoStatus;
		expect(mimo.prediction).toEqual(prediction);
	});

	it("sends the run record's words with the setup, and sizes an hour of its streams", async () => {
		const { mimo, sent } = await screen();
		mimo.setup.record = { operator: 'A. Operator', article: 'Bracket', notes: '', document: '', clause: '4.2', streams: true };
		expect(mimo.fieldErrors['specification.document']).toEqual(['Name the document this clause is from.']);
		expect(mimo.counts.record.errors).toBe(1);
		mimo.setup.record.document = 'Test procedure 12';
		expect(mimo.counts.record.errors).toBe(0);
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		await mimo.checkSetup();
		const dry = sent.filter((s) => s.method === 'mimo_random.setup').at(-1)!;
		const setup = dry.params.setup as Record<string, unknown>;
		expect([setup.operator, setup.article, setup.specification, setup.record]).toEqual(['A. Operator', 'Bracket', { document: 'Test procedure 12', clause: '4.2' }, { streams: true }]);
		// four enabled rows at the setup's rate
		expect([mimo.recordChannels, mimo.recordRateHz]).toEqual([4, 12800]);
	});

	it('says in words when the run\'s record cannot be written, and the run does not start', async () => {
		const { mimo, refuseStart } = await screen();
		refuseStart();
		expect(await mimo.start()).toBe(false);
		expect(mimo.refusal?.reason).toBe('record_unwritable');
		expect(mimo.refusal?.title).toBe("The Run's Record Cannot Be Written");
		expect(mimo.refusal?.facts).toEqual(['Path: /data/x', 'Reason: Read-only file system']);
	});

	it('shows the folder from arm on, a problem as a notice, and opens a finished run in the Random workspace', async () => {
		const { mimo } = await screen();
		const record = { folder: '/data/runs/20261113-140000_mimo_random_m-0003', streams: 'on' as const, problem: null };
		mimo.status = { run_id: 'm-0003', state: 'running', phase: 'engaged', record } as unknown as MimoStatus;
		expect(mimo.run?.record?.folder).toBe(record.folder);
		expect(recordProblem(mimo.run?.record, false)).toBeNull();
		mimo.status = { ...mimo.status, record: { ...record, problem: 'the inputs stream stopped: the disk is full' } } as MimoStatus;
		expect(recordProblem(mimo.run?.record, false)?.text).toContain('The inputs stream stopped');
		expect(workspaceForRun('mimo_random')).toBe('random');
		const shown: string[] = [];
		const opener = new RunOpen({ bring: async () => ['Specification', 'identification_frf'], show: (w) => shown.push(w) }, 'mimo_random');
		expect(await opener.open(record.folder)).toBe(true);
		expect(opener.at(record.folder)).toBe('done');
		expect(shown).toEqual(['random']);
	});
});

describe('a drive ceiling left blank', () => {
	it("is one error, in this screen's words, not a second one in the service's", async () => {
		const { mimo, answer } = await screen();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		mimo.setup.drives['4'].ceiling_vrms = NaN;
		answer({ ...VALIDATION, errors: [{ reason: 'out_of_range', field: 'setup.channels.drives[1].ceiling_vrms', message: 'each drive has its own voltage ceiling ("ceiling_vrms")' }] } as never);
		await mimo.checkSetup();
		expect(mimo.check!.errors).toHaveLength(1);
		expect(mimo.fieldErrors['drive.4.ceiling_vrms']).toEqual(['Enter a number.']);
		expect(mimo.counts.channels.errors).toBe(1);
	});
});

describe('a reference held from a setup or a seed', () => {
	const at = (rows: ChannelRow[], ...nodes: number[]) => rows.map((r, i) => (i < nodes.length ? { ...r, node: nodes[i], direction: 'Z+' } : r));

	it('goes only to the controls it was given for, in their order', async () => {
		const { mimo, acq, sent } = await screen();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		acq.rows = at(acq.rows, 1, 2);
		await mimo.buildReference();
		const { draft, reference } = fromMimoSetup(JSON.parse(JSON.stringify(mimo.wire)));
		mimo.openSetup(draft, reference);
		expect(mimo.reference).toEqual(reference);
		expect(mimo.wire?.reference).toEqual(reference);
		// the sensors of channels 1 and 2 are exchanged: the same channels, other DOFs
		acq.rows = at(acq.rows, 2, 1);
		expect(mimo.reference).toBeNull();
		expect(mimo.wire).toBeNull();
		expect(mimo.pending).toMatch(/1Z\+, 2Z\+.*2Z\+, 1Z\+/);
		expect(mimo.fieldErrors.reference?.[0]).toMatch(/take the seed again|keep it/i);
		sent.length = 0;
		await mimo.checkSetup();
		expect(sent.filter((s) => s.method === 'mimo_random.setup')).toEqual([]);
		// the operator maps it to the controls as they are now
		expect(mimo.keepReference()).toBe(true);
		expect(mimo.reference).toEqual(reference);
		// the same sensors on other channels are the same controls
		acq.rows = [...at(acq.rows, 2, 1).slice(0, 1).map((r) => ({ ...r, index: 9 })), ...acq.rows.slice(1)];
		expect(mimo.reference).toEqual(reference);
		// another number of controls cannot be mapped
		acq.rows = acq.rows.slice(1);
		expect(mimo.reference).toBeNull();
		expect(mimo.keepReference()).toBe(false);
	});

	it('is drawn from the dry run of the setup that holds it, and another reference is not shown in its place', async () => {
		const { mimo, acq, draws } = await screen();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		acq.rows = at(acq.rows, 1, 2);
		await mimo.buildReference();
		const held = () => fromMimoSetup(JSON.parse(JSON.stringify(mimo.wire)));
		const { draft, reference } = held();
		const again = held().reference;
		mimo.openSetup(draft, reference);
		draws([{ view: 'spectrum', title: 'Every PSD' }]);
		await mimo.checkSetup();
		expect(mimo.heldViews.map((v) => v.title)).toEqual(['Every PSD']);
		mimo.openSetup(mimo.setup, { ...again });
		expect(mimo.heldViews).toEqual([]);
	});

	it('and an imported one is read again for other controls', async () => {
		const { mimo, acq } = await screen();
		mimo.setup.reference.method = 'import';
		mimo.setup.reference.importPath = '/data/ref';
		mimo.ref = refResult(true);
		mimo.refKey = mimo.refInputKey;
		expect(mimo.reference).not.toBeNull();
		acq.rows = at(acq.rows, 2, 1);
		expect(mimo.reference).toBeNull();
		expect(mimo.pending).toMatch(/Import the reference again/);
	});

	it('and an imported one in its place ends what the setup said of the first, in what a run records', async () => {
		const { mimo, acq } = await screen();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		const { draft, reference } = fromMimoSetup({ ...JSON.parse(JSON.stringify(mimo.wire)), title: 'Flight Life, revision A', specification: { document: 'Flight Life', clause: 'revision A' } });
		mimo.openSetup(draft, reference);
		acq.origins = { mimo_random: { kind: 'seed', object: 'Flight Life', checksum: 'ab', standing: { state: 'issued', words: 'Setup seeded from "Flight Life", revision A, as issued.' } } };
		expect(mimo.wire?.specification).toEqual({ document: 'Flight Life', clause: 'revision A' });
		mimo.setMethod('import');
		expect(mimo.shownRef, 'nothing was imported, so nothing is shown').toBeNull();
		mimo.setup.reference.importPath = '/data/table6';
		mimo.ref = refResult(true);
		mimo.refKey = mimo.refInputKey;
		// run.json takes its title, specification and notes from the setup sent
		expect(mimo.wire).toMatchObject({ title: 'MIMO Random', specification: null });
		expect(mimo.wire?.notes).toMatch(/^Setup seeded from "Flight Life".*; its reference was since replaced by .*table6/);
		mimo.setMethod('field');
		expect(mimo.wire).toMatchObject({ title: 'Flight Life, revision A', specification: { document: 'Flight Life', clause: 'revision A' }, notes: expect.stringMatching(/^Setup seeded from "Flight Life", revision A, as issued\.\n?$/) });
	});

	it('says what it is marked for beside it, the dry run\'s findings on the reference too', async () => {
		const { mimo } = await screen();
		mimo.setup.reference.acceptRepair = true;
		await mimo.buildReference();
		mimo.check = { ...VALIDATION, errors: [{ reason: 'reference_grid' as never, field: 'setup.reference', message: 'Its lines are 1 Hz apart.' }], warnings: [{ reason: 'reference_rank_above_drives', field: 'setup.reference', message: 'Rank 2 on 1 drive.' }] };
		mimo.checkedKey = mimo.key;
		expect(mimo.counts.reference.errors).toBe(1);
		expect(mimo.referenceFindings).toEqual([
			{ level: 'error', message: 'Its lines are 1 Hz apart.' },
			{ level: 'warning', message: 'Rank 2 on 1 drive.' }
		]);
	});
});
