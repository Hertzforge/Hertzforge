/**
 * The shared setup bar, over every test's real store against the mock control service and an
 * analysis service kept in memory: a setup saved from each test's draft opens back as the same
 * configuration; a setup from each golden run folder fills the draft only after every difference
 * the draft cannot hold, and every channel table difference, is named; a setup for another module
 * or protocol is refused before the draft is touched; opening sends nothing to the control service
 * but its dry runs; the service's refusals are shown in its words; and the origin the Arm verb
 * shows holds until the operator edits the draft.
 */
import { fileURLToPath } from 'node:url';
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { AppState } from '$lib/app/state.svelte';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { ChannelRow, ProjectSummary } from '$lib/protocol/types';
import { AcquireState } from '../store.svelte';
import { SineStore } from '../sine/sineStore.svelte';
import { MixedStore } from '../mixed/mixedStore.svelte';
import { ShockStore } from '../shock/shockStore.svelte';
import { SrsStore } from '../srs/srsStore.svelte';
import { twrReferenceName } from '../twr/twrSetup';
import { TwrStore } from '../twr/twrStore.svelte';
import { ExplorerStore } from '../explorer/explorerStore.svelte';
import { RecorderStore } from '../recorder/recorderStore.svelte';
import { PlaybackStore } from '../playback/playbackStore.svelte';
import { ModalTestStore } from '../modal_test/modalTestStore.svelte';
import { MimoShockStore } from '../mimoshock/msStore.svelte';
import { MimoSineStore } from '../mimosine/msineStore.svelte';
import { MimoMixedStore } from '../mimomixed/mmixStore.svelte';
import { MimoTwrStore } from '../mimotwr/mtwrStore.svelte';
import { ModelFinderStore } from '../modelfinder/finderStore.svelte';
import { MimoState } from '../mimo/mimoStore.svelte';
import { newRow } from '../table';
import { canonical, configDifferences, heldFrom, originWords, savedWords, SETUP_MODULES, tableDifferences, vetSetup, type SetupModule, type TestSetupObject } from './setupFile';
import { SetupFiles, type AnalysisClient } from './setupFiles.svelte';
import { hostFor, type SetupHost } from './setupHosts';
import { knownOrigin, originFor, SetupOriginState } from './setupOrigin.svelte';

type Config = Record<string, unknown>;

const GOLDEN = [resolve(process.cwd(), '../schema/golden'), resolve(process.cwd(), 'schema/golden')].find((p) => existsSync(p))!;
const golden = (path: string) => JSON.parse(readFileSync(resolve(GOLDEN, path), 'utf8'));

/** Each module's configure request golden, and the member of its params that is the setup. */
const REQUESTS: Record<SetupModule, [string, string]> = {
	random: ['request_random_configure', 'config'],
	sine: ['request_sine_configure', 'config'],
	mixed: ['request_mixed_configure', 'config'],
	classical_shock: ['request_shock_configure', 'config'],
	srs: ['request_srs_configure', 'config'],
	twr: ['request_twr_configure', 'config'],
	explorer: ['request_explorer_configure', 'config'],
	recorder: ['request_recorder_configure', 'config'],
	mimo_random: ['request_mimo_random_setup', 'setup'],
	mimo_shock: ['request_mimo_shock_configure', 'config'],
	mimo_sine: ['request_mimo_sine_configure', 'config'],
	mimo_mixed: ['request_mimo_mixed_configure', 'config'],
	mimo_twr: ['request_mimo_twr_configure', 'config'],
	playback: ['request_playback_configure', 'config'],
	modal_test: ['request_modal_test_configure', 'config'],
	model_finder: ['request_model_finder_configure', 'config']
};

const GOLDEN_RUNS: SetupModule[] = ['random', 'sine', 'mixed', 'classical_shock', 'srs', 'twr', 'explorer', 'recorder', 'mimo_random', 'mimo_mixed', 'playback'];

/** The analysis service's project, in memory: saved setups and run records. */
class FakeAnalysis implements AnalysisClient {
	isOpen = true;
	setups = new Map<string, TestSetupObject>();
	runs = new Map<string, TestSetupObject>();
	sent: { method: string; params: Record<string, unknown> }[] = [];
	summary: ProjectSummary = { title: 'p', file: null, modified: false, objects: [] } as unknown as ProjectSummary;

	async request<R>(method: string, params: Record<string, unknown> = {}): Promise<R> {
		this.sent.push({ method, params: structuredClone(params) });
		if (method === 'project.setups') {
			const setups = [...this.setups].map(([name, s]) => ({ name, module: s.module, title: s.title, protocol: s.protocol, origin: s.origin, holds: `${s.module} setup` }));
			const runs = [...this.runs].map(([name, s]) => ({ name, module: s.module, title: s.title, run_uid: 'uid', run_id: 'r-0001', outcome: 'completed', source: 'SIM', has_config: true, holds: '' }));
			return { setups, runs } as R;
		}
		if (method === 'project.save_setup') {
			const name = params.name as string;
			if (this.setups.has(name) && !params.replace) throw new Error(`the project already holds an object named '${name}'`);
			this.setups.set(name, structuredClone(params.setup) as TestSetupObject);
			return { name, project: { ...this.summary, modified: true } } as R;
		}
		if (method === 'project.open_setup') {
			const found = this.setups.get(params.name as string) ?? this.runs.get(params.name as string);
			if (!found) throw new Error(`the project has no object named '${params.name}'`);
			return { setup: structuredClone(found) } as R;
		}
		throw new Error(`unexpected ${method}`);
	}
}

async function shell() {
	const server = createControlServer({ speed: 20 });
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	const opts = { local: null, checkDelayMs: 0 };
	const stores = {
		sine: new SineStore(acq, opts),
		mixed: new MixedStore(acq, opts),
		shock: new ShockStore(acq, opts),
		srs: new SrsStore(acq, opts),
		twr: new TwrStore(acq, opts),
		explorer: new ExplorerStore(acq, opts),
		recorder: new RecorderStore(acq, opts),
		mimoShock: new MimoShockStore(acq, opts),
		mimoSine: new MimoSineStore(acq, opts),
		mimoTwr: new MimoTwrStore(acq, opts),
		mimoMixed: new MimoMixedStore(acq, opts),
		mimo: new MimoState(acq, opts),
		playback: new PlaybackStore(acq, opts),
		modalTest: new ModalTestStore(acq, opts),
		modelFinder: new ModelFinderStore(acq, opts)
	};
	await Promise.all(Object.values(stores).map((s) => s.sync()));
	// what the control service is asked from here on: opening a setup must ask nothing but dry runs
	const asked: { method: string; params: Record<string, unknown> }[] = [];
	const request = client.request.bind(client);
	client.request = ((method: string, params?: Record<string, unknown>, options?: { timeoutMs?: number }) => {
		asked.push({ method, params: params ?? {} });
		return request(method, params, options);
	}) as typeof client.request;
	const analysis = new FakeAnalysis();
	const project = { summary: analysis.summary as ProjectSummary | null, apply(s: ProjectSummary) { this.summary = s; } };
	const app = { control: client, acquire: acq, ...stores, analysis, project, config: { popout: false } } as unknown as AppState;
	const bar = (module: SetupModule) => {
		const host = hostFor(app, module);
		return new SetupFiles(host, analysis, project, originFor(host.store, () => new SetupOriginState(() => host.key())));
	};
	return { app, acq, analysis, asked, bar };
}

/** Nothing but checks reached the control service: no configure that is not a dry run, no arm, no start. */
const onlyChecks = (asked: { method: string; params: Record<string, unknown> }[]) =>
	asked.filter((a) => /\.(arm|start|fire|record|proceed)$/.test(a.method) || ((/\.configure$/.test(a.method) || a.method === 'mimo_random.setup') && !a.params.dry_run));

function asSetup(module: SetupModule, config: Config, rows: ChannelRow[] | null, protocol = 'sds/1'): TestSetupObject {
	return { module, protocol, config, table: rows ? { rows, revision: 1 } : {}, title: String(config.title ?? ''), notes: '', origin: { kind: 'typed' } };
}

describe('the shared setup bar on every test', () => {
	it('saves each test draft into the project and opens it back as the same configuration, filling the draft only', async () => {
		const { analysis, asked, bar, acq } = await shell();
		for (const module of SETUP_MODULES) {
			const files = bar(module);
			const host = files.host;
			const rows = acq.rows;
			if (module === 'mimo_random' || module === 'model_finder') {
				// these drafts make no setup before they have a reference: they start from the protocol's
				const [name, member] = REQUESTS[module];
				analysis.setups.set('start', asSetup(module, golden(`${name}.json`).params[member], acq.server!.channels));
				await files.openSaved('start');
				if (files.pending) files.confirm();
			}
			if (module === 'mimo_random') {
				const [name, member] = REQUESTS[module];
				// its reference is for four controls, and goes to no other number of them
				expect(host.config()).toBeNull();
				const ours = golden(`${name}.json`).params[member].channels.controls.map((c: { channel: number }) => c.channel) as number[];
				acq.rows = [...ours.map((i) => ({ ...newRow(i, 'control'), description: acq.server!.channels.find((r) => r.index === i)?.description ?? '' })), ...golden(`${name}.json`).params[member].channels.drives.map((d: { channel: number }) => newRow(d.channel, 'drive'))];
			}
			const typed = host.config();
			expect(typed, module).not.toBeNull();
			await files.refresh();
			files.saveName = `${module} saved`;
			expect(await files.save(), module).toBe(true);
			const saved = analysis.setups.get(`${module} saved`)!;
			expect(saved.config, module).toEqual(typed);
			expect(saved.module).toBe(module);
			expect(saved.table.rows).toEqual(acq.server!.channels);
			expect(files.originWords).toBe(`Setup from the saved setup "${module} saved"`);

			// the operator changes the draft; the origin says what, a title being of the run record
			host.fill({ ...typed!, title: 'Changed here' });
			expect(files.origin.edited, module).toBe(true);
			expect(files.originWords).toBe(`Setup from the saved setup "${module} saved". The run record was filled in here.`);
			expect(files.origin.recorded).toEqual({ kind: 'typed' });

			expect(await files.openSaved(`${module} saved`), module).toBe(true);
			expect(files.pending, module).toBeNull();
			expect(host.config(), module).toEqual(typed);
			expect(files.origin.edited).toBe(false);
			acq.rows = rows;
		}
		expect(onlyChecks(asked)).toEqual([]);
	});

	it('keeps what a TWR reference is called through save and reopen, and names none for a setup that kept none', async () => {
		const { app, analysis, bar } = await shell();
		const files = bar('twr');
		const text = Array.from({ length: 512 }, (_, i) => `${i / 2048},${Math.sin(i / 5)}`).join('\n');
		expect(await app.twr.importReference({ text }, { name: 'Truck Ride', units: 'g' })).toBe(true);
		files.saveName = 'Ride';
		expect(await files.save()).toBe(true);
		expect(analysis.setups.get('Ride')!.reference_name).toBe('Truck Ride');
		expect(JSON.stringify(analysis.setups.get('Ride')!.config)).not.toContain('Truck Ride');

		// a new shell: nothing but the file knows the name
		app.twr.setup = { ...app.twr.setup, reference: { sha256: '', path: null }, facts: null };
		expect((await files.openSaved('Ride')) || files.confirm()).toBe(true);
		expect(app.twr.setup.facts).toBeNull();
		expect(twrReferenceName(app.twr.setup)).toBe('Truck Ride');
		// saved again before anything is read, it still has the name; another reference does not take it
		files.saveName = 'Again';
		await files.save();
		expect(analysis.setups.get('Again')!.reference_name).toBe('Truck Ride');

		const old = structuredClone(analysis.setups.get('Ride')!);
		delete old.reference_name;
		analysis.setups.set('Old', old);
		expect((await files.openSaved('Old')) || files.confirm()).toBe(true);
		expect(twrReferenceName(app.twr.setup)).toBe('');
	});

	it('opens the setup of each golden run only after naming every difference the draft cannot hold', async () => {
		const { analysis, asked, bar, acq } = await shell();
		for (const module of GOLDEN_RUNS) {
			const files = bar(module);
			const host = files.host;
			const config = golden(`runs/${module}/setup.json`).config as Config;
			const table = golden(`runs/${module}/table.json`);
			analysis.runs.set(`${module} run`, { ...asSetup(module, config, table.rows), origin: { kind: 'run', run_uid: `golden-${module}`, run_id: 'r-0001', name: `${module} run` } });
			const before = host.key();
			const ours = host.roundTrip(config)!;
			const opened = await files.openRun(`${module} run`);
			expect(files.refused, module).toBeNull();
			const exact = canonical(ours) === canonical(config);
			const p = files.pending;
			if (!opened) {
				// waiting on the operator: the draft is untouched, and each difference is named
				expect(p, module).not.toBeNull();
				expect(host.key(), module).toBe(before);
				expect(p!.vetting.config.length > 0, module).toBe(!exact);
				// a list too long for the panel names what the screen leaves out in its first line
				const said = p!.vetting.config.join('\n');
				for (const line of configDifferences(config, ours)) {
					const left = /^(.*): in the setup \((.*)\); this screen does not keep it$/.exec(line);
					expect(said.includes(line) || (!!left && said.includes(`${left[1]} (${left[2]})`)), `${module}: ${line}`).toBe(true);
				}
				expect(files.confirm()).toBe(true);
			} else expect(exact, module).toBe(true);
			if (module === 'mimo_random' || module === 'mimo_mixed') {
				// the station's controls are not the run's, so its reference is not theirs to use
				expect(host.config()?.reference ?? null, module).not.toEqual(ours.reference);
				const kept = (c: Config | null) => ({ ...c, reference: null });
				if (module === 'mimo_mixed') expect(kept(host.config()), module).toEqual(kept(ours));
				else {
					const rows = acq.rows;
					acq.rows = table.rows;
					expect(host.config()).toEqual(host.roundTrip(config));
					acq.rows = rows;
				}
			} else expect(host.config(), module).toEqual(ours);
			expect(files.originWords).toBe('Setup from run r-0001');
		}
		expect(onlyChecks(asked)).toEqual([]);
	});

	it('refuses a setup for another module or another protocol before the draft is touched', async () => {
		const { analysis, bar } = await shell();
		const files = bar('random');
		const before = files.host.key();
		analysis.setups.set('a sweep', asSetup('sine', golden('request_sine_configure.json').params.config, null));
		expect(await files.openSaved('a sweep')).toBe(false);
		expect(files.refused).toBe('This setup is for Sine, not Random. Open it on the Sine screen.');
		const random = golden('request_random_configure.json').params.config;
		analysis.setups.set('older', asSetup('random', random, null, 'sds/0'));
		expect(await files.openSaved('older')).toBe(false);
		expect(files.refused).toBe('This setup was written under protocol sds/0; the control service speaks sds/1. It is not opened, since its members may not mean the same.');
		expect(files.host.key()).toBe(before);
		expect(files.originWords).toBe('New setup, not saved to a file');
	});

	it('names every law setting a screen no longer has at the head of the list, and fills nothing until told', async () => {
		const { analysis, acq, bar } = await shell();
		const files = bar('mimo_random');
		const config = golden('request_mimo_random_setup.json').params.setup as Config;
		const gone = Object.fromEntries(Array.from({ length: 20 }, (_, i) => [`gone_${i}`, i]));
		analysis.setups.set('older laws', asSetup('mimo_random', { ...config, law: { ...(config.law as Config), params: gone } }, acq.server!.channels));
		const before = files.host.key();
		expect(await files.openSaved('older laws')).toBe(false);
		// the panel shows the head of a long list only
		const [head, ...rest] = files.pending!.vetting.config;
		expect(head).toMatch(/^In the setup and not used here; each is left out: /);
		for (const [k, v] of Object.entries(gone)) expect(head).toContain(`law.params.${k} (${v})`);
		expect(rest.join(' ')).not.toContain('gone_');
		expect(files.host.key()).toBe(before);
	});

	it('flags a setup made with another channel table and opens it only when told', async () => {
		const { analysis, acq, bar } = await shell();
		const files = bar('random');
		const config = files.host.config()!;
		const rows = structuredClone(acq.server!.channels);
		rows[0].role = rows[0].role === 'control' ? 'monitor' : 'control';
		rows[0].sensitivity_mv_per_eu = 9.5;
		analysis.setups.set('other table', asSetup('random', { ...config, title: 'Other table' }, rows));
		const before = files.host.key();
		expect(await files.openSaved('other table')).toBe(false);
		expect(files.pending!.vetting.table).toEqual(tableDifferences(rows, acq.server!.channels));
		expect(files.pending!.vetting.table[0]).toMatch(/^Channel 1: role ".*" in the setup, ".*" here; sensitivity 9.5 in the setup, .* here$/);
		expect(files.host.key()).toBe(before);
		files.cancel();
		expect(files.host.key()).toBe(before);
		expect(await files.openSaved('other table')).toBe(false);
		expect(files.confirm()).toBe(true);
		expect(files.host.config()!.title).toBe('Other table');
	});
});

/** A host with no store behind it, for the bar's own rules. */
function stub(over: Partial<SetupHost> = {}): SetupHost & { filled: Config[] } {
	let config: Config = { title: 'Stub', level: 1 };
	const filled: Config[] = [];
	return {
		keepOrigin: () => {},
		module: 'random',
		store: {},
		config: () => config,
		key: () => canonical(config),
		title: () => String(config.title),
		roundTrip: (c) => c,
		fill: (c) => {
			filled.push(c);
			config = c;
		},
		findings: () => [],
		checking: () => false,
		locked: () => null,
		rows: () => [],
		table: () => ({ rows: [] }),
		protocol: () => 'sds/1',
		filled,
		...over
	};
}

function barOver(host: SetupHost, analysis = new FakeAnalysis()) {
	const project = { summary: analysis.summary as ProjectSummary | null, apply(s: ProjectSummary) { this.summary = s; } };
	return { files: new SetupFiles(host, analysis, project, new SetupOriginState(() => host.key())), analysis, project };
}

describe('the setup bar on its own', () => {
	it('says how the specification of an open seeded setup stands once another revision is issued', async () => {
		const origin = { kind: 'seed' as const, object: 'Ascent Revision A', checksum: 'ab', standing: { state: 'issued' as const, words: 'Setup seeded from "Ascent", revision A, as issued.' } };
		const later = { state: 'superseded', words: 'Setup seeded from "Ascent", revision A, which is superseded by revision B.' };
		const kept: unknown[] = [];
		const { files, analysis } = barOver(stub({ keepOrigin: (o: unknown) => void kept.push(o) }));
		files.origin.set(origin, files.host.key());
		const asked: unknown[] = [];
		analysis.request = (async (method: string, params: unknown) => (asked.push([method, params]), { setups: [], runs: [], origin: { ...origin, standing: later } })) as never;
		await files.restand();
		expect(asked).toEqual([['project.setups', { origin }]]);
		expect(files.origin.origin.standing).toEqual(later);
		expect(files.origin.edited).toBe(false);
		expect(files.originWords).toBe(later.words);
		await files.restand();
		expect(kept).toHaveLength(1);
	});

	it('shows the service words while the opened setup is as opened, and none once edited', async () => {
		let words = ['The profile needs at least two breakpoints.'];
		const host = stub({ findings: () => words });
		const { files, analysis } = barOver(host);
		expect(files.serviceWords).toEqual([]);
		analysis.setups.set('s', asSetup('random', { title: 'Opened', level: 2 }, []));
		expect(await files.openSaved('s')).toBe(true);
		expect(files.serviceWords).toEqual(['The profile needs at least two breakpoints.']);
		host.fill({ title: 'Opened', level: 3 });
		expect(files.serviceWords).toEqual([]);
		words = [];
	});

	it('says that nothing is applied until the setup is applied to a run', async () => {
		const store: { run: { run_id: string } | null } = { run: { run_id: 'r-0001' } };
		const { files, analysis } = barOver(stub({ store }));
		analysis.setups.set('s', asSetup('random', { title: 'Opened', level: 2 }, []));
		expect(await files.openSaved('s')).toBe(true);
		expect(files.said?.text).toMatch(/^"s" is in the draft\. Nothing is applied or armed/);
		store.run = { run_id: 'r-0002' };
		expect(files.said?.text).toBe('"s" is in the draft.');
	});

	it('opens nothing while the setup is locked or no project or service is there', async () => {
		const host = stub({ locked: () => 'The run is live; the setup is locked until it ends.' });
		const { files, analysis } = barOver(host);
		analysis.setups.set('s', asSetup('random', { title: 'x' }, []));
		expect(await files.openSaved('s')).toBe(false);
		expect(files.refused).toBe('The run is live; the setup is locked until it ends.');
		expect(host.filled).toEqual([]);
		expect(analysis.sent).toEqual([]);

		const off = stub({ protocol: () => null });
		const two = barOver(off);
		two.analysis.setups.set('s', asSetup('random', { title: 'x' }, []));
		expect(await two.files.openSaved('s')).toBe(false);
		expect(two.files.refused).toMatch(/^Connect to the control service first/);
		expect(off.filled).toEqual([]);

		const none = barOver(stub());
		none.project.summary = null;
		expect(none.files.openBlocked).toBe('Open a project first: setups are opened from it.');
		expect(none.files.saveBlocked).toBe('Open or start a project first: a setup is saved into it.');
		expect(await none.files.save()).toBe(false);
	});

	it('asks before replacing a saved setup of the same name', async () => {
		const { files, analysis } = barOver(stub());
		files.saveName = 'Mine';
		expect(await files.save()).toBe(true);
		await files.refresh();
		expect(await files.save()).toBe(false);
		expect(files.replacing).toBe('Mine');
		expect(await files.save(true)).toBe(true);
		expect(analysis.sent.filter((s) => s.method === 'project.save_setup').map((s) => s.params.replace ?? false)).toEqual([false, true]);
	});

	it('names a member the draft would drop, add or change', () => {
		expect(configDifferences({ a: 1, b: { c: 2 }, d: [1] }, { a: 1, b: { c: 3 }, e: true })).toEqual([
			'b.c: 2 in the setup; this screen would send 3',
			'd: in the setup ([1]); this screen does not keep it',
			'e: not in the setup; this screen adds true'
		]);
		const v = vetSetup(asSetup('random', { a: 1 }, null), { module: 'random', protocol: 'sds/1', rows: [], roundTrip: () => ({ a: 2 }) });
		expect(v).toEqual({ refused: null, table: ['The setup does not say which channel table it was made with.'], config: ['a: 1 in the setup; this screen would send 2'] });
		expect(vetSetup(asSetup('random', { a: 1 }, []), { module: 'random', protocol: 'sds/1', rows: [], roundTrip: () => { throw new Error('no profile'); } }).refused).toBe('This screen cannot read the setup: no profile.');
	});
});

describe('the origin the Arm verb shows', () => {
	it('says typed, a saved setup by name, a run by its id, or a seed, until the operator edits', () => {
		let key = 'a';
		const o = new SetupOriginState(() => key);
		expect(o.words).toBe('New setup, not saved to a file');
		o.set({ kind: 'setup', name: 'Qualification' }, 'a');
		expect(o.words).toBe('Setup from the saved setup "Qualification"');
		o.set({ kind: 'run', run_uid: 'u-1', run_id: 'r-0007' }, 'a');
		expect(o.words).toBe('Setup from run r-0007');
		key = 'b';
		expect(o.edited).toBe(true);
		expect(o.words).toBe('Setup edited here, after opening run r-0007');
		expect(originWords({ kind: 'seed', object: 'Spec 1', checksum: 'ab', fills: 'profile' }, false)).toBe('Setup with profile seeded from "Spec 1"');
		const standing = { state: 'superseded', words: 'Setup seeded from "Spec 1", revision A, which is superseded by revision B.' } as const;
		expect(originWords({ kind: 'seed', object: 'Spec 1', checksum: 'ab', fills: 'profile', standing }, false)).toBe(standing.words);
		expect(originWords({ kind: 'seed', object: 'Spec 1', checksum: 'ab', fills: 'profile', standing }, true)).toBe(`${standing.words} Edited here since.`);
	});

	it('does not call a setup edited when only its run record or its limits were typed', () => {
		const opened = { profile: [1], operator: '', control: { max_sigma: 3, drive_ceiling_vrms: null } };
		let now: object = { ...opened, operator: 'A. Person', article: 'Bracket' };
		const o = new SetupOriginState(() => JSON.stringify(now));
		o.set({ kind: 'setup', name: 'Qualification' }, JSON.stringify(opened));
		expect(o.words).toBe('Setup from the saved setup "Qualification". The run record was filled in here.');
		now = { ...opened, control: { max_sigma: 3, drive_ceiling_vrms: 2 } };
		expect(o.words).toBe('Setup from the saved setup "Qualification". The limits were filled in here.');
		now = { ...opened, article: 'Bracket', control: { max_sigma: 3, drive_ceiling_vrms: 2 } };
		expect(o.words).toBe('Setup from the saved setup "Qualification". The limits and the run record were filled in here.');
		now = { ...opened, operator: 'A. Person' };
		expect(o.edited).toBe(false);
		expect(o.words).toBe('Setup from the saved setup "Qualification"');
		now = { ...opened, operator: 'A. Person', profile: [2] };
		expect(o.words).toBe('Setup edited here, after opening the saved setup "Qualification"');
	});

	it('says in the one sentence what a reference that was not measured is from', () => {
		const origin = { kind: 'seed', object: 'Levels Reference (2)', checksum: 'ab', issued: { specification: 'Legacy Levels', revision: 'B' }, standing: { state: 'issued', words: 'Setup seeded from "Legacy Levels", revision B, as issued.' }, reference_from: 'The reference was made from levels, not from a measured spectral matrix; its cross terms: one coherence, 0.3.' } as const;
		const said = 'Setup seeded from "Legacy Levels", revision B, as issued; the reference was made from levels, not from a measured spectral matrix; its cross terms: one coherence, 0.3.';
		expect(originWords(origin, false)).toBe(said);
		expect(originWords(origin, true)).toBe(`${said} Edited here since.`);
		// the reference's own heading has the name given at issue, not the object's
		expect(heldFrom(origin)).toBe('Seeded from "Legacy Levels", revision B');
	});

	it('heads a reference held with the setup by the object it came from, never by a way it may not have been made', () => {
		expect(heldFrom({ kind: 'seed', object: 'Typed Levels', checksum: 'ab' })).toBe('Seeded from "Typed Levels"');
		expect(heldFrom({ kind: 'setup', name: 'A' })).toBe('From the setup opened');
		expect(heldFrom(null)).toBe('From the setup opened');
		for (const screen of ['mimo/MimoReference.svelte', 'mimomixed/MmixReference.svelte', 'mimo/sections.ts']) expect(readFileSync(fileURLToPath(new URL('../' + screen, import.meta.url)), 'utf8'), screen).toMatch(/heldFrom\(knownOrigin\(/);
	});

	it('is found from the store the run verbs are given, and kept across a reload', () => {
		const store = {};
		const memory = new Map<string, string>();
		const storage = { getItem: (k: string) => memory.get(k) ?? null, setItem: (k: string, v: string) => void memory.set(k, v) } as unknown as Storage;
		expect(knownOrigin(store)).toBeNull();
		const made = originFor(store, () => new SetupOriginState(() => 'k', storage, 'origin'));
		expect(knownOrigin(store)).toBe(made);
		made.set({ kind: 'setup', name: 'Kept' }, 'k');
		expect(new SetupOriginState(() => 'k', storage, 'origin').words).toBe('Setup from the saved setup "Kept"');
		expect(new SetupOriginState(() => 'other', storage, 'origin').words).toBe('Setup edited here, after opening the saved setup "Kept"');
	});
});

describe('a saved setup in the list', () => {
	it('says what the specification it was seeded from is, before it is opened', () => {
		const words = 'Setup seeded from "A", a specification that is not issued.';
		const entry = { name: 'Kept', module: 'mimo_shock' as const, title: '', protocol: 'sds/1', holds: 'mimo_shock setup, typed' };
		expect(savedWords({ ...entry, origin: { kind: 'typed', standing: { state: 'not_issued', words } } }, 'mimo_shock')).toBe(`MIMO Shock setup. ${words}`);
		expect(savedWords({ ...entry, origin: { kind: 'typed', standing: { state: 'not_issued', words } } }, 'random')).toBe(`for MIMO Shock. ${words}`);
		expect(savedWords({ ...entry, origin: { kind: 'typed' } }, 'mimo_shock')).toBe('mimo_shock setup, typed');
	});
});
