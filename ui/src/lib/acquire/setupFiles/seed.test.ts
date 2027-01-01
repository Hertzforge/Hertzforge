/**
 * Seeds through the shared setup bar, over each test's real store against the mock control service:
 * the seed `project.seed` answers for each seeded module (`schema/golden/seeds/<module>.json`, made
 * by the analysis side from a project object) fills the draft only after every member it changes
 * is named, and only once each protective number it gives has been typed; the draft is then the
 * seeded setup the control service ran on the simulator; nothing but dry runs (and, for TWR, the
 * reference the seed stores) reaches the control service; and the Arm line says which object, by
 * its SHA-256, the setup was seeded from.
 */
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';
import type { AppState } from '$lib/app/state.svelte';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { ChannelRow, ProjectSummary, View } from '$lib/protocol/types';
import { AcquireState } from '../store.svelte';
import { newRow } from '../table';
import { flushSync } from 'svelte';
import { SineStore } from '../sine/sineStore.svelte';
import { MixedStore } from '../mixed/mixedStore.svelte';
import { MimoState } from '../mimo/mimoStore.svelte';
import { ShockStore } from '../shock/shockStore.svelte';
import { SrsStore } from '../srs/srsStore.svelte';
import { TwrStore } from '../twr/twrStore.svelte';
import { MimoShockStore } from '../mimoshock/msStore.svelte';
import { MimoSineStore } from '../mimosine/msineStore.svelte';
import { MimoMixedStore } from '../mimomixed/mmixStore.svelte';
import { MimoTwrStore } from '../mimotwr/mtwrStore.svelte';
import { SINE_SECTIONS } from '../sine/sineSetup';
import { SRS_SECTIONS } from '../srs/srsSetup';
import { TWR_SECTIONS } from '../twr/twrSetup';
import { MIXED_SECTIONS } from '../mixed/mixedSetup';
import { MIMO_SECTIONS } from '../mimo/mimoSetup';
import { MSINE_SECTIONS } from '../mimosine/msineSetup';
import { MS_SECTIONS } from '../mimoshock/msSetup';
import { MMIX_SECTIONS } from '../mimomixed/mmixSetup';
import { MTWR_SECTIONS } from '../mimotwr/mtwrSetup';
import { feeds } from '../mimotwr/mtwrSetup';
import { PlaybackStore } from '../playback/playbackStore.svelte';
import { ALARM_AT, applySets, markOf, noteWords, notesOf, putsOf, notFilledOf, notFilledWords, offerLine, pathWords, readBy, SEED_MODULES, seedList, tableChanges, tableToSet, typedForm, typedHelp, typedMatches, typeFirst, unclassed, vetSeed, type SeedAnswer } from './seed';
import { holdForLimits } from '../actions';
import { wireLeaves } from './wireLeaves';
import { afterLayout, showTop, TestFrom } from './testFrom.svelte';
import { canonical, configDifferences, MODULE_TITLES, type SetupModule, type TestSetupObject } from './setupFile';
import { SetupFiles, type AnalysisClient } from './setupFiles.svelte';
import { hostFor, suitSine, sweepsNeed } from './setupHosts';
import type { ReferenceShelf } from '../referenceShelf';
import { knownOrigin, originFor, SetupOriginState } from './setupOrigin.svelte';

// the test environment gives `svelte` its server build, whose untrack does not untrack and whose flushSync does nothing
vi.mock('svelte', async (original) => {
	const client = (await import('svelte/internal/client' as string)) as { untrack: unknown; flush: unknown };
	return { ...(await original<object>()), untrack: client.untrack, flushSync: client.flush };
});

type Config = Record<string, unknown>;

const GOLDEN = [resolve(process.cwd(), '../schema/golden'), resolve(process.cwd(), 'schema/golden')].find((p) => existsSync(p))!;
const seeded = (module: SetupModule) => JSON.parse(readFileSync(resolve(GOLDEN, `seeds/${module}.json`), 'utf8')) as { config: Config; base: Config; answer: SeedAnswer };

/** The analysis service, answering each module's seed as the analysis side made it. */
class FakeAnalysis implements AnalysisClient {
	isOpen = true;
	converted: Record<string, unknown>[] = [];
	/** The table the next seed asks for, where it is not the station's. */
	wanted: ChannelRow[] | null = null;
	summary = { title: 'p', file: null, modified: false, objects: [] } as unknown as ProjectSummary;

	async request<R>(method: string, params: Record<string, unknown> = {}): Promise<R> {
		const module = params.module as SetupModule;
		if (method === 'project.seeds') {
			if (!SEED_MODULES.includes(module)) return { seeds: [] } as R;
			const a = seeded(module).answer;
			const tones = a.origin.also?.[0]?.object;
			return { seeds: [{ name: a.origin.object, kind: 'Specification', fills: a.origin.fills, holds: '', channels: ['1Z+'], ...(tones ? { tones } : {}) }] } as R;
		}
		if (method === 'project.seed') {
			const a = seeded(module).answer;
			if (params.name !== a.origin.object) throw new Error(`the project has no object named '${params.name}'`);
			if (a.origin.also && params.tones !== a.origin.also[0].object) throw new Error('the floor is read without its tones');
			const said = structuredClone(a);
			// the analysis side names the set it wrote by its whole path
			for (const imp of said.imports) if (typeof imp.params.path === 'string') imp.params.path = resolve(GOLDEN, '../..', imp.params.path);
			// the golden answer was given with no station table to compare; the station's here is the
			// one the golden setup ran with, whose controls are the seed's
			if (params.table && said.channel_table) this.match(said, (this.wanted ?? params.table) as ChannelRow[], !!this.wanted);
			return said as R;
		}
		if (method === 'drive.convert') {
			// the drive file the analysis side wrote for the golden setup
			const drive = seeded('playback').config.drive as { folder: string; sha256: string };
			this.converted.push(params);
			return { folder: drive.folder, drive: { sha256: drive.sha256, channels: [{}] } } as R;
		}
		throw new Error(`unexpected ${method}`);
	}

	/** The answer with its controls on the control rows of `rows`, in order. */
	private match(said: SeedAnswer, rows: ChannelRow[], added: boolean): void {
		const controls = rows.filter((r) => r.enabled && r.role === 'control');
		const table = said.channel_table!;
		table.rows = rows;
		table.compared = true;
		table.controls = said.controls!.map((control, i) => ({ control, channel: controls[i]?.index ?? null, matched: 'dof' }));
		if (!added) table.unmatched = [];
		const columns = said.sets.find((s) => s.path === 'reference.columns');
		if (columns) columns.value = said.controls!.map((column, i) => ({ column, channel: String(controls[i]?.index ?? '') }));
		said.mapping = said.mapping!.map((m, i) => ({ ...m, channel: controls[i]?.index ?? null, matched: 'dof', name: controls[i]?.description ?? '' }));
	}
}

/** A browser's storage, for a screen that is loaded again. */
function storage(): Storage {
	const kept = new Map<string, string>();
	return { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) } as unknown as Storage;
}

/** The browser's database, for the same. */
function shelf(): ReferenceShelf {
	const kept = new Map<string, unknown>();
	return { get: async (slot) => (structuredClone(kept.get(slot)) ?? null) as never, put: async (slot, v) => void (v ? kept.set(slot, structuredClone(v)) : kept.delete(slot)) };
}

async function shell(local: Storage | null = null, references: ReferenceShelf | null = null, server = createControlServer({ speed: 20 })) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
	const acq = new AcquireState(client, { session: null, local, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	const opts = { local, checkDelayMs: 0, shelf: references };
	const analysis = new FakeAnalysis();
	const stores = { sine: new SineStore(acq, opts), mixed: new MixedStore(acq, opts), mimo: new MimoState(acq, opts), shock: new ShockStore(acq, opts), srs: new SrsStore(acq, opts), twr: new TwrStore(acq, opts), mimoShock: new MimoShockStore(acq, opts), mimoSine: new MimoSineStore(acq, opts), mimoTwr: new MimoTwrStore(acq, opts), mimoMixed: new MimoMixedStore(acq, opts), playback: new PlaybackStore(acq, { ...opts, analysis: analysis as never }) };
	await Promise.all(Object.values(stores).map((s) => s.sync()));
	const asked: { method: string; params: Record<string, unknown> }[] = [];
	const request = client.request.bind(client);
	client.request = ((method: string, params?: Record<string, unknown>, options?: { timeoutMs?: number }) => {
		asked.push({ method, params: params ?? {} });
		return request(method, params, options);
	}) as typeof client.request;
	const project = { summary: analysis.summary as ProjectSummary | null, apply(s: ProjectSummary) { this.summary = s; } };
	const app = { control: client, acquire: acq, ...stores, analysis, project, config: { popout: false } } as unknown as AppState;
	const bar = (module: SetupModule) => {
		const host = hostFor(app, module);
		return new SetupFiles(host, analysis, project, originFor(host.store, () => new SetupOriginState(() => host.key(), local, `hertzforge.acquire.${module}.setup.origin.v1`)));
	};
	return { asked, bar, acq, stores, analysis };
}

/** Anything that could configure, arm or start a run. */
const notChecks = (asked: { method: string; params: Record<string, unknown> }[]) =>
	asked.filter((a) => /\.(arm|start|fire|record|proceed)$/.test(a.method) || ((/\.configure$/.test(a.method) || a.method === 'mimo_random.setup') && !a.params.dry_run));

const withoutReference = (c: Config | null) => {
	const out = structuredClone(c ?? {});
	delete out.reference;
	return out;
};

/** The golden seed of `module` as an issued specification gives it: with nothing to mark. */
const asIssued = (module: SetupModule): SeedAnswer => {
	const { answer } = seeded(module);
	return { ...answer, origin: { ...answer.origin, standing: { state: 'issued', words: 'Setup seeded from "Floor Spec", revision A, as issued.' } } } as SeedAnswer;
};

describe('a project object seeds a test setup', () => {
	it('writes the title nobody typed from the target the seed gave, and keeps a typed one', async () => {
		for (const typed of ['', 'Acceptance Shock']) {
			const { bar, stores } = await shell();
			const files = bar('srs');
			const { answer } = seeded('srs');
			stores.srs.setup.title = typed;
			if (typed) stores.srs.setup.record.document = 'Test Plan 12';
			const before = files.host.title();
			await files.chooseSeed(answer.origin.object);
			for (const n of answer.protective) files.seedPending!.typed[n.path] = typedForm(n.value);
			expect(await files.takeSeed(), files.refused ?? '').toBe(true);
			expect(stores.srs.setup.title).toBe(typed);
			expect(stores.srs.setup.record.document, 'the document the operator named').toBe(typed ? 'Test Plan 12' : '');
			if (typed) expect(files.host.title()).toBe(typed);
			else expect(files.host.title(), 'the old target is not named').not.toBe(before);
		}
	});

	for (const module of SEED_MODULES) {
		it(`${module}: names the specification it was last seeded from, issued or not, and nothing of the one before`, async () => {
			const { bar, acq, stores, analysis } = await shell();
			const { channels } = JSON.parse(readFileSync(resolve(GOLDEN, `seeds/${module}.json`), 'utf8')) as { channels: unknown[] };
			if (module.startsWith('mimo_') || module === 'playback') {
				acq.rows = channels as never;
				expect(await acq.applyTable()).toBe(true);
				await Promise.all([stores.mimo, stores.mimoShock, stores.mimoSine, stores.mimoTwr, stores.mimoMixed, stores.playback].map((s) => s.sync()));
			}
			const files = bar(module);
			const { base, answer } = seeded(module);
			files.host.fill(base);
			const request = analysis.request.bind(analysis);
			let next: 'issued' | 'not_issued' = 'issued';
			analysis.request = (async (method: string, params: Record<string, unknown> = {}) => {
				const said = await request<SeedAnswer>(method, params);
				if (method !== 'project.seed' || next === 'not_issued') return said;
				// what the service adds for an issued one
				const sets = [...said.sets, { path: 'title', value: 'Gust, revision A' }, { path: 'specification.document', value: 'Gust, revision A' }];
				return { ...said, sets, origin: { ...said.origin, marks: ['simulated data'], issued: { specification: 'Gust', revision: 'A' }, standing: { state: 'issued', words: 'Setup seeded from "Gust", revision A, as issued.' } } };
			}) as typeof analysis.request;
			const tones = answer.origin.also?.[0]?.object;
			const own = `${answer.origin.object}, not issued`;
			for (const [issue, called] of [['issued', 'Gust, revision A'], ['not_issued', own], ['issued', 'Gust, revision A']] as const) {
				next = issue;
				expect(await files.chooseSeed(answer.origin.object, tones ? { tones } : {}), files.refused ?? '').toBe(true);
				const p = files.seedPending!;
				for (const n of answer.protective) p.typed[n.path] = typedForm(n.value);
				if (issue === 'not_issued') expect(p.vetting.unsaid.filter((l) => l.includes(own)).length, 'said before it is taken').toBeGreaterThanOrEqual(2);
				expect(await files.takeSeed(), files.refused ?? '').toBe(true);
				const held = files.host.config()!;
				expect(held.title).toBe(called);
				expect((held.specification as { document: string }).document).toBe(called);
				if (issue === 'not_issued') {
					expect(JSON.stringify([held, files.origin.recorded]), 'nothing of the seed before').not.toMatch(/Gust|revision A/);
					expect(held.notes).toContain(answer.origin.standing!.words);
					expect(files.origin.recorded).toEqual(answer.origin);
				} else expect(String(held.notes ?? '')).not.toContain('not issued');
			}
		});
	}

	for (const module of SEED_MODULES) {
		it(`${module}: fills the draft only after naming every change and the typed protective numbers`, async () => {
			const { asked, bar, acq, stores, analysis } = await shell();
			const { channels } = JSON.parse(readFileSync(resolve(GOLDEN, `seeds/${module}.json`), 'utf8')) as { channels: unknown[] };
			if (module.startsWith('mimo_') || module === 'playback') {
				// a setup for several shakers names its controls by the table's channels: the table it ran with
				acq.rows = channels as never;
				expect(await acq.applyTable()).toBe(true);
				await Promise.all([stores.mimo, stores.mimoShock, stores.mimoSine, stores.mimoTwr, stores.mimoMixed, stores.playback].map((s) => s.sync()));
			}
			const files = bar(module);
			const host = files.host;
			const { base, config: filled, answer } = seeded(module);
			// the title the operator typed stands, and what is not issued is no document of theirs
			const config: Config = { ...filled, title: base.title, specification: base.specification };
			host.fill(base);
			const before = host.key();
			expect(files.seedable).toBe(true);
			await files.refreshSeeds();
			expect(files.seedOffers!.map((o) => o.name)).toEqual([answer.origin.object]);

			const offer = files.seedOffers![0];
			expect(await files.chooseSeed(offer.name, offer.tones ? { tones: offer.tones } : {}), files.refused ?? '').toBe(true);
			const p = files.seedPending!;
			expect(analysis.converted, 'choosing a seed writes no file').toEqual([]);
			expect(host.key(), 'choosing a seed changes nothing').toBe(before);
			expect(p.vetting.changes.length).toBeGreaterThan(0);
			// the screen may spell out a default the seed leaves to the service, said apart; it drops and changes nothing
			expect(p.vetting.lost, 'the screen holds the seed').toEqual([]);
			for (const line of p.vetting.added) expect(line, 'a default is said in words').toMatch(/^[A-Z][^.{}"]*: /);
			if (module === 'mixed') expect(p.vetting.added, 'a part goes by its own name').toEqual(expect.arrayContaining(['Floor, enabled: yes', 'Blade, enabled: yes']));
			// every member the seed changes is named before anything changes
			const [was, will] = [host.roundTrip(base)!, host.roundTrip(config)!];
			// a protective number is said once, in its own words, with what the draft holds now
			for (const n of answer.protective) {
				expect(p.vetting.unsaid.filter((l) => l.startsWith(pathWords(n.path))), `${n.path} is not listed by its path too`).toEqual([]);
				expect(p.vetting.now[n.path], n.path).toBe(typedForm(n.path.split('.').reduce((at: unknown, key) => (at as Config | undefined)?.[key], was) ?? null));
			}
			for (const s of [...answer.sets, ...answer.protective]) {
				const top = s.path.split('.')[0];
				if (canonical(was[top]) !== canonical(will[top])) expect(p.vetting.changes.some((c) => c.startsWith(pathWords(top)) || (top === 'parts' && /^(Floor|Blade), /.test(c))), `${module} names ${s.path}: ${p.vetting.changes.join(' / ').slice(0, 300)}`).toBe(true);
			}

			if (answer.protective.length) {
				// not taken until each protective number is typed as given
				expect(await files.takeSeed()).toBe(false);
				expect(host.key()).toBe(before);
				for (const n of answer.protective) p.typed[n.path] = '99';
				expect(files.untyped.length).toBe(answer.protective.length);
				expect(await files.takeSeed()).toBe(false);
				for (const n of answer.protective) p.typed[n.path] = typedForm(n.value);
				expect(files.untyped).toEqual([]);
			}
			expect(await files.takeSeed(), files.refused ?? '').toBe(true);
			expect(files.refused, 'what stopped an earlier try is not left beside the seed that was taken').toBeNull();

			// the draft is the seeded setup the control service ran on the simulator, a law it only names with its own settings written out
			const marked = { ...config, notes: `${answer.origin.standing!.words}${config.notes ? `\n${config.notes}` : ''}` };
			expect(canonical(withoutReference(host.config()))).toBe(canonical(withoutReference(host.roundTrip(host.suit?.(marked) ?? marked))));
			if (module === 'twr') {
				const stored = asked.filter((a) => a.method === 'twr.reference.import');
				expect(stored.length).toBe(1);
				expect((host.config()!.reference as { sha256: string }).sha256).toMatch(/^[0-9a-f]{64}$/);
			} else expect(asked.some((a) => a.method === 'twr.reference.import')).toBe(false);
			const sets = asked.filter((a) => a.method === 'mimo_twr.reference.import');
			expect(sets.length).toBe(module === 'mimo_twr' ? 1 : 0);
			if (module === 'mimo_twr') {
				// each control has the column of its own channel of the specification
				const { sha256, columns } = host.config()!.reference as { sha256: string; columns: { column: string; channel: string | null }[] };
				expect(sha256).toMatch(/^[0-9a-f]{64}$/);
				expect(columns.slice(0, 4)).toEqual((config.reference as { columns: unknown[] }).columns);
			}
			// the floor's matrix is held as the seed gave it, and it is what the draft sends
			if (module === 'mimo_mixed') {
				expect(stores.mimoMixed.setup.reference.method).toBe('opened');
				expect(host.config()!.reference).toEqual(config.reference);
			}
			// the analysis service writes a drive file only when the seed is taken, and only Playback's
			expect(analysis.converted).toEqual(module === 'playback' ? [answer.imports[0].params] : []);
			expect(notChecks(asked)).toEqual([]);

			// the Arm line names the object and its revision, once
			const words = answer.origin.standing!.words;
			expect(files.originWords).toBe(words);
			expect(knownOrigin(host.store)!.words).toBe(words);
			expect(files.origin.recorded).toEqual(answer.origin);
		});
	}

	it('feeds each control the waveform named for it, where the station lists its controls in another order than the set lists its columns', async () => {
		const { bar, acq, stores, analysis } = await shell();
		const { channels } = JSON.parse(readFileSync(resolve(GOLDEN, 'seeds/mimo_twr.json'), 'utf8')) as { channels: ChannelRow[] };
		const order = ['4Z+', '2Z+', '1Z+', '3Z+'];
		acq.rows = channels.map((r, i) => (r.role === 'control' ? { ...r, description: order[i] } : r));
		expect(await acq.applyTable()).toBe(true);
		await stores.mimoTwr.sync();
		const files = bar('mimo_twr');
		const { base, answer } = seeded('mimo_twr');
		files.host.fill(base);
		const request = analysis.request.bind(analysis);
		analysis.request = (async (method: string, params: Record<string, unknown> = {}) => {
			const said = await request<SeedAnswer>(method, method === 'project.seed' ? { ...params, table: undefined } : params);
			if (method !== 'project.seed') return said;
			const at = (control: string) => order.indexOf(control) + 1;
			const sets = said.sets.map((s) => (s.path === 'reference.columns' ? { ...s, value: order.map((column) => ({ column, channel: String(at(column)) })) } : s));
			const controls = ['1Z+', '2Z+', '3Z+', '4Z+'].map((control) => ({ control, channel: at(control), matched: 'name' as const }));
			return { ...said, sets, controls: order, channel_table: { ...said.channel_table, rows: params.table, controls, unmatched: [], turned_monitor: [], compared: true } };
		}) as typeof analysis.request;
		// the service lists the stored set's columns in the specification's order
		const store = stores.mimoTwr.importReference.bind(stores.mimoTwr);
		stores.mimoTwr.importReference = async (path: string) => {
			const kept = await store(path);
			stores.mimoTwr.setup.reference.columns = ['1Z+', '2Z+', '3Z+', '4Z+'].map((column, i) => ({ column, channel: [3, 2, 4, 1][i] }));
			return kept;
		};
		expect(await files.chooseSeed(answer.origin.object), files.refused ?? '').toBe(true);
		expect(await files.takeSeed(), files.refused ?? '').toBe(true);
		expect(feeds(stores.mimoTwr.setup, acq.rows).map((f) => [f.name, f.column])).toEqual(order.map((o) => [o, o]));
	});

	it('applies the channel table a seed for several controls needs, once it is asked to, and then reads the seed into it', async () => {
		const { bar, acq, stores, asked, analysis } = await shell();
		const { answer } = seeded('mimo_sine');
		const { channels } = JSON.parse(readFileSync(resolve(GOLDEN, 'seeds/mimo_sine.json'), 'utf8')) as { channels: ChannelRow[] };
		const files = bar('mimo_sine');
		const rows = structuredClone(channels);
		const controls = rows.filter((r) => r.role === 'control').map((r, i) => ({ control: answer.controls![i], channel: r.index, matched: 'name' as const }));
		const request = analysis.request.bind(analysis);
		const sent: Record<string, unknown>[] = [];
		analysis.request = (async (method: string, params: Record<string, unknown> = {}) => {
			const said = await request<Record<string, unknown>>(method, params);
			if (method !== 'project.seed') return said;
			sent.push(params);
			return { ...said, mapping: controls.map((c, i) => ({ number: i + 1, ...c, name: '', puts: [] })), channel_table: { rows, controls, unmatched: [], turned_monitor: [], compared: true, summary: 'Four inputs are the four controls.' } };
		}) as typeof analysis.request;
		const before = JSON.stringify(acq.server!.channels);
		expect(await files.chooseSeed(answer.origin.object)).toBe(false);
		expect(files.refused).toBeNull();
		expect(sent[0].table, 'the station it is matched to').toEqual(JSON.parse(before));
		expect(files.tablePending!.table.summary).toBe('Four inputs are the four controls.');
		expect(files.tablePending!.changes.length).toBeGreaterThan(0);
		expect(JSON.stringify(acq.server!.channels), 'nothing is applied before it is asked for').toBe(before);

		expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
		expect(acq.server!.channels.filter((r) => r.role === 'control').length).toBe(answer.controls!.length);
		expect(files.tablePending).toBeNull();
		expect(files.seedPending!.vetting.refused).toBeNull();
		// the draft takes the table's controls with the seed, not before it
		expect(stores.mimoSine.setup.controls.length).not.toBe(answer.controls!.length);
		for (const n of answer.protective) files.seedPending!.typed[n.path] = typedForm(n.value);
		expect(await files.takeSeed(), files.refused ?? '').toBe(true);
		expect(stores.mimoSine.setup.controls.length).toBe(answer.controls!.length);
		expect(asked.some((a) => /arm|configure$/.test(a.method) && !a.params.dry_run)).toBe(false);
	});

	it('lists what it turns off of the test\'s own preparation of a waveform its specification prepared, and says what is done twice', () => {
		const prepared = ['high-pass filtered at 5 Hz', 'tapered over 5 % at each end'];
		const twr = { prep: { auto_resample: true, detrend: 'mean', highpass_hz: 5, scale: 1, taper_frac: 0.02 }, correction: { band_hz: [20, 2000] } };
		const several = { conditioning: { remove_mean: true, highpass_hz: null, fix_ends: true, lead_in_s: 0.5 } };
		const vet = (module: SetupModule, config: Config, sets: { path: string; value: unknown }[], given: string[] | undefined = prepared) =>
			vetSeed({ module, sets, protective: [], imports: [], notes: [], prepared: given, origin: { kind: 'seed', object: 'Road' } } as unknown as SeedAnswer, { module, protocol: 'sds/1', config, roundTrip: (c) => c, canImport: true });
		const off = [{ path: 'prep.detrend', value: 'none' }, { path: 'prep.highpass_hz', value: null }, { path: 'prep.taper_frac', value: null }];

		const all = vet('twr', twr, off);
		// the notes say what its derivation did, for the control service to say it beside its own
		expect(all.changes).toEqual(['Notes: where the setup came from is written in them', 'Preparation, mean or trend taken out: mean now, becomes none', 'Preparation, high-pass filter (Hz): 5 now, taken out', 'Preparation, end taper (share of the reference): 0.02 now, taken out']);
		expect(all.heed.join(' ')).not.toMatch(/twice/);
		expect(all.heed).toEqual(['The waveform comes prepared: high-pass filtered at 5 Hz and tapered over 5 % at each end. The drive is corrected only from 20 to 2000 Hz, which cannot be turned off: what the waveform holds outside it is not corrected. The band is under Control.']);

		const none = vet('twr', twr, []);
		expect(none.heed[0]).toBe('The waveform will be prepared twice. Its specification left it high-pass filtered at 5 Hz and tapered over 5 % at each end, and this test also removes the mean, high-pass filters it at 5 Hz and tapers its ends (2 %). Turn off what is not wanted under Reference after taking the seed.');
		expect(vet('mimo_twr', several, []).heed[0]).toMatch(/this test also removes the mean and brings its ends to zero\. Turn off .* under Reference & Conditioning after/);
		expect(vet('mimo_twr', several, [{ path: 'conditioning.remove_mean', value: false }, { path: 'conditioning.fix_ends', value: false }]).heed).toEqual([]);
		// a waveform nobody prepared is the test's to prepare
		expect(vet('twr', twr, [], []).heed).toEqual([]);
	});

	it('writes in the notes at what a waveform was high-passed before TWR had it, in place of an earlier seed\'s line', () => {
		const answer = (object: string, prepared: string[]) => ({ module: 'twr', sets: [], notes: [], prepared, origin: { kind: 'seed', object, issued: { specification: object, revision: 'A' } } }) as unknown as SeedAnswer;
		const notes = (a: SeedAnswer, was: string) => markOf(a, { notes: was }).find((s) => s.path === 'notes')?.value;
		const line = 'The waveform "Road" was high-pass filtered at 10 Hz by its derivation.';
		expect(notes(answer('Road', ['its mean removed', 'high-pass filtered at 10 Hz']), 'mine')).toBe(`mine\n${line}`);
		expect(notes(answer('Rail', []), `mine\n${line}`)).toBe('mine');
		expect(notes(answer('Rail', []), 'mine')).toBeUndefined();
	});

	it('refuses a seed while the control service is not connected, or for another module', () => {
		const answer = seeded('random').answer;
		const ctx = { module: 'random' as SetupModule, protocol: 'sds/1', config: { title: 't' }, roundTrip: (c: Config) => c, canImport: false };
		expect(vetSeed(answer, { ...ctx, protocol: null }).refused).toMatch(/^Connect to the control service first/);
		expect(vetSeed(answer, { ...ctx, module: 'sine' }).refused).toMatch(/not this screen/);
		expect(vetSeed(answer, { ...ctx, config: null }).refused).toMatch(/makes no setup yet/);
		expect(vetSeed(seeded('twr').answer, { ...ctx, module: 'twr' }).refused).toMatch(/cannot store/);
		expect(vetSeed(answer, ctx).refused).toBeNull();
	});

	it('refuses a seed for another number of controls than the draft has', () => {
		for (const module of ['mimo_sine', 'mimo_shock', 'mimo_mixed', 'mimo_twr'] as SetupModule[]) {
			const { answer, base } = seeded(module);
			answer.channel_table!.compared = true;
			const fewer = structuredClone(base) as { controls?: number[]; channels: { controls: unknown[] } | { role: string }[] };
			if (fewer.controls) fewer.controls.pop();
			else if (Array.isArray(fewer.channels)) fewer.channels.shift();
			else fewer.channels.controls.pop();
			const ctx = { module, protocol: 'sds/1', roundTrip: (c: Config) => c, canImport: true };
			expect(vetSeed(answer, { ...ctx, config: fewer as Config }).refused).toMatch(/is for 4 controls \(1Z\+, .*the draft has 3/);
			expect(vetSeed(answer, { ...ctx, config: base }).refused).toBeNull();
		}
	});

	it('counts a long list and does not write it out', () => {
		const points = Array.from({ length: 9 }, (_, i) => ({ freq_hz: 20 + i, psd_g2_hz: 0.0013260919419851784 }));
		const answer = { ...asIssued('random'), sets: [{ path: 'profile.breakpoints', value: points }], protective: [], imports: [] } as SeedAnswer;
		const { changes } = vetSeed(answer, { module: 'random', protocol: 'sds/1', config: { profile: { breakpoints: [{ freq_hz: 20, psd_g2_hz: 0.01 }] } }, roundTrip: (c: Config) => c, canImport: false });
		expect(changes).toEqual([`Profile, breakpoints: (frequency (Hz) 20, level (g²/Hz) 0.01) now, becomes ${points.length} entries`]);
	});

	it('takes a seed whose specification lists its controls in another order than the station, and no draft in another order than the values', () => {
		for (const module of ['mimo_random', 'mimo_sine', 'mimo_shock', 'mimo_mixed', 'mimo_twr'] as SetupModule[]) {
			const { answer, base } = seeded(module);
			const table = answer.channel_table!;
			table.compared = true;
			const ctx = { module, protocol: 'sds/1', config: base as Config, roundTrip: (c: Config) => c, canImport: true };
			// the values are in the station's order; the match is listed in the specification's
			table.controls.reverse();
			expect(vetSeed(answer, ctx).refused, module).toBeNull();
			answer.controls!.reverse();
			expect(vetSeed(answer, ctx).refused, module).toMatch(/Nothing is filled by its place/);
		}
	});

	it('lists the notes as changed where the seed marks them, and not as left too', () => {
		const answer = asIssued('random');
		answer.origin.standing = { state: 'not_issued', words: 'Setup seeded from "Floor Spec", a specification that is not issued.' };
		const { changes, left } = vetSeed(answer, { module: 'random', protocol: 'sds/1', config: seeded('random').base as Config, roundTrip: (c: Config) => c, canImport: false });
		expect(changes.join('\n')).toMatch(/notes/i);
		expect(left.filter((line) => /^Notes/.test(line))).toEqual([]);
	});

	it('says what a seed fills in the words the service gives, once, and names by path only what those leave out', () => {
		const answer = { ...asIssued('random'), sets: [{ path: 'profile.breakpoints', value: [{ freq_hz: 20, psd_g2_hz: 0.0013260919 }] }, { path: 'title', value: 'New' }], protective: [], imports: [], shown: [{ path: 'profile.breakpoints', label: 'Breakpoints', lines: ['20 Hz: 0.001326 g²/Hz'] }] } as SeedAnswer;
		const { changes, said, unsaid } = vetSeed(answer, { module: 'random', protocol: 'sds/1', config: { title: 'Old', profile: { breakpoints: [] } }, roundTrip: (c: Config) => c, canImport: false });
		expect(changes).toHaveLength(2);
		expect(said).toEqual([{ label: 'Breakpoints', lines: ['20 Hz: 0.001326 g²/Hz'] }]);
		expect(unsaid).toEqual(['Title: "Old" now, becomes "New"']);
		// what the draft already holds is no change, and an older service gives no words
		const same = vetSeed(answer, { module: 'random', protocol: 'sds/1', config: { title: 'Old', profile: { breakpoints: answer.sets[0].value } }, roundTrip: (c: Config) => c, canImport: false });
		expect(same.said).toEqual([]);
		const older = vetSeed({ ...answer, shown: undefined }, { module: 'random', protocol: 'sds/1', config: { title: 'Old', profile: { breakpoints: [] } }, roundTrip: (c: Config) => c, canImport: false });
		expect(older.unsaid).toEqual(older.changes);
	});

	it('offers no seed on a test no object fills', () => {
		for (const module of ['explorer', 'recorder', 'modal_test'] as SetupModule[]) expect(SEED_MODULES.includes(module)).toBe(false);
	});
});

describe('the seed parts', () => {
	it('puts each value at its path whole, as the analysis side does', () => {
		expect(
			applySets({ a: { b: [1, { c: 2 }] }, k: 1 }, [
				{ path: 'a.b.1.c', value: 3 },
				{ path: 'x.y', value: [1] },
				{ path: 'k', value: { z: 1 } }
			])
		).toEqual({ a: { b: [1, { c: 3 }] }, k: { z: 1 }, x: { y: [1] } });
	});

	it('takes a protective number only as it is given', () => {
		expect(typedForm([4, 5])).toBe('4, 5');
		expect(typedMatches('4, 5', [4, 5])).toBe(true);
		expect(typedMatches('4 5', [4, 5])).toBe(true);
		expect(typedMatches('5, 4', [4, 5])).toBe(false);
		expect(typedMatches('4', [4, 5])).toBe(false);
		expect(typedMatches('', [4, 5])).toBe(false);
		// a pair for each control
		expect(typedForm([[9, 8], [6, 5]])).toBe('9, 8, 6, 5');
		expect(typedMatches('9, 8, 6, 5', [[9, 8], [6, 5]])).toBe(true);
		expect(typedMatches('9, 8, 5, 6', [[9, 8], [6, 5]])).toBe(false);
		expect(typedMatches('6.0', 6)).toBe(true);
		expect(typedMatches('6.01', 6)).toBe(false);
	});
});

describe('what the list says of an offered object', () => {
	const offer = { name: 'Spec', kind: 'Specification', fills: 'the reference', holds: '1 curve', channels: ['1Z+'] };
	it('names what it fills, and its tones', () => {
		expect(offerLine(offer)).toEqual({ usable: true, text: '1 curve; fills the reference' });
		expect(offerLine({ ...offer, tones: 'Tones' })).toEqual({ usable: true, text: '1 curve; fills the reference, with the tones of "Tones"' });
	});
	it('says why one that cannot be used cannot, and does not let it be chosen', () => {
		expect(offerLine({ ...offer, refused: 'Spec: it is stale' })).toEqual({ usable: false, text: '1 curve. Cannot be used: it is stale' });
		expect(offerLine({ ...offer, refused: 'Spec is not to be used. Step 4 is stale' }).text).toBe('1 curve. Cannot be used: Step 4 is stale');
	});
	it('says which was issued and which was not, once the project has issued one', () => {
		expect(offerLine({ ...offer, name: 'Spec before margin' }, true).text).toBe('1 curve; fills the reference. Not issued');
		expect(offerLine({ ...offer, issued: { specification: 'Ascent', revision: 'A', at: '2026-12-25T10:00:00Z', superseded_by: null, label: 'Ascent, revision A, 2026-12-25, in force' } }, true).text, 'by the name it was given at issue').toBe('1 curve; fills the reference. Issued: Ascent, revision A, 2026-12-25, in force');
	});
});

describe('the list of what can be picked', () => {
	const offer = (name: string, refused?: string) => ({ name, kind: 'Specification', fills: 'the profile', holds: '1 curve', channels: ['1Z+'], ...(refused ? { refused } : {}) });
	it('names by its revision an issued one that this test does not take', () => {
		const list = seedList([], new Set(['Truck']), new Map(), 'Random', new Map([['Truck', 'Truck, revision A, 2026-03-04, in force']]));
		expect(list.not[0].why).toBe('Issued: Truck, revision A, 2026-03-04, in force. Not a specification a Random test runs');
	});
	it('has the revision in force before the one it took the place of', () => {
		const issued = (revision: string, superseded_by: string | null) => ({ issued: { specification: 'Truck', revision, at: `2026-03-0${revision === 'A' ? 4 : 5}T10:00:00Z`, superseded_by, label: '' } });
		const list = seedList([{ ...offer('Truck'), ...issued('A', 'B') }, offer('Before margin'), { ...offer('Truck Revision B'), ...issued('B', null) }], new Set(), new Map(), 'Random');
		expect(list.issued.map((o) => o.name)).toEqual(['Truck Revision B', 'Truck']);
		expect(list.others.map((o) => o.name)).toEqual(['Before margin']);
	});
	it('holds the issued ones first, and apart from both what cannot be picked, with why and where it can', () => {
		const list = seedList([offer('Before margin'), offer('Ascent'), offer('Pulse', 'Pulse: it is no classical pulse')], new Set(['Ascent', 'Landing Shock']), new Map([['Landing Shock', ['srs', 'mimo_shock'] as SetupModule[]]]), 'Classical Shock');
		expect(list.issued.map((o) => o.name)).toEqual(['Ascent']);
		expect(list.others.map((o) => o.name)).toEqual(['Before margin']);
		expect(list.not).toEqual([
			{ name: 'Pulse', why: '1 curve. Cannot be used: it is no classical pulse', modules: [] },
			{ name: 'Landing Shock', why: 'Issued, and not a specification a Classical Shock test runs', modules: ['srs', 'mimo_shock'] }
		]);
	});
	it('says how several protective numbers are typed, and takes them as they are shown', () => {
		const given = [{ path: 'abort', value: [6, 6] }, { path: 'ceiling', value: 5 }];
		expect(typeFirst(given.slice(0, 1), ['abort'])).toBe('Type the 2 protective numbers above first');
		expect(typeFirst(given, ['ceiling'])).toBe('Type the other protective number above first');
		expect(typedHelp([[6, 6], [6, 6]])).toBe('Type the 4 numbers in this order with commas between, as in 6, 6, 6, 6');
		expect(typedHelp(6)).toBeNull();
		expect(typedForm(5.999999999999946)).toBe('6');
		expect(typedMatches('6.001', 5.99999991234567)).toBe(false);
		expect(typedMatches(typedForm(5.99999912345678), 5.99999912345678)).toBe(true);
	});
	it('names what a channel table changes, by channel, each value old against new', () => {
		const row = (index: number, over: Partial<ChannelRow> = {}): ChannelRow => ({ ...newRow(index, 'monitor'), description: `In ${index}`, ...over });
		const now = [row(1, { role: 'control', abort: { accel_g: 50, velocity_ips: null, displacement_mil: null } }), row(2), row(4)];
		const next = [row(1), row(2, { role: 'control', enabled: false, units: 'm/s²', sensitivity_mv_per_eu: 10.2, range_max: 50, polarity: 'inverted' as never, description: 'Table', physical: { device: 'D1', channel: 'ai0' } }), row(3, { role: 'control' })];
		expect(tableChanges(next, now)).toEqual([
			'Channel 1 (In 1): role control now, becomes monitor; measured-level abort 50 g now, becomes none',
			'Channel 2 (Table): name In 2 now, becomes Table; role monitor now, becomes control; on now, will be off; input none now, becomes D1/ai0; sensitivity 100 mV/g now, becomes 10.2 mV/m/s²; unit g now, becomes m/s²; range 100 g now, becomes 50 m/s²; polarity positive now, becomes inverted',
			'Channel 3 (In 3): a new row. Role control, on, no input, sensitivity 100 mV/g, unit g, range 100 g, polarity positive, no measured-level abort',
			'Channel 4 (In 4): taken out of the table'
		]);
		const answer = { channel_table: { rows: now } } as unknown as SeedAnswer;
		expect(tableToSet(answer, now), 'a table that is the station\'s already is not asked for').toBeNull();
		const other = [{ ...now[0], sensitivity_mv_per_eu: 10 }, ...now.slice(1)];
		expect(tableToSet(answer, other), 'any value that differs is a change').not.toBeNull();
	});
});

describe('from a specification to its test', () => {
	const shellOf = (why: string | null = null) => {
		const opened: string[] = [];
		const from = new TestFrom({
			analysis: { isOpen: true, request: async (_m: string, p: Record<string, unknown> = {}) => ({ seeds: p.module === 'srs' ? [{ name: 'Shock', holds: '' }] : p.module === 'twr' ? [{ name: 'Shock', holds: '', refused: 'it is no waveform' }] : [] }) as never },
			tests: { whyNot: () => why },
			openTest: (id) => (opened.push(id), true),
			toSetup: (m) => void opened.push(`setup of ${m}`),
			config: { control: {} }
		});
		return { from, opened };
	};
	it('names the screens its seed fits first, and why another does not take it', async () => {
		expect(await shellOf().from.places('Shock')).toEqual([{ module: 'srs', title: 'SRS', refused: null }, { module: 'twr', title: 'TWR', refused: 'it is no waveform' }]);
	});
	it('opens the screen on its setup, and that screen alone takes the request up, once', () => {
		const { from, opened } = shellOf();
		expect(from.open('Pulse', 'classical_shock')).toBe(true);
		expect(opened).toEqual(['setup of classical_shock', 'shock']);
		expect(from.take('srs')).toBeNull();
		expect(from.take('classical_shock')).toBe('Pulse');
		expect(from.take('classical_shock')).toBeNull();
	});
	it('asks one screen at a time, says which, and asks no more once it is stopped or a test is opened', async () => {
		for (const stop of ['stopLooking', 'open'] as const) {
			const asked: string[] = [];
			let answer: () => void = () => {};
			const from = new TestFrom({
				analysis: { isOpen: true, request: (_m: string, p: Record<string, unknown> = {}) => (asked.push(String(p.module)), new Promise((done) => (answer = () => done({ seeds: [] } as never)))) },
				tests: { whyNot: () => null },
				openTest: () => true,
				toSetup: () => {},
				config: { control: {} }
			});
			const done = from.places('Shock');
			expect(asked).toEqual([SEED_MODULES[0]]);
			expect(from.looking).toEqual({ title: MODULE_TITLES[SEED_MODULES[0]], at: 1, of: SEED_MODULES.length });
			answer();
			await new Promise((r) => setTimeout(r));
			expect(asked).toHaveLength(2);
			if (stop === 'open') from.open('Shock', 'srs');
			else from.stopLooking();
			expect(from.looking).toBeNull();
			answer();
			expect(await done).toBeNull();
			expect(asked).toHaveLength(2);
		}
	});
	it('opens nothing while another run is live', () => {
		const { from, opened } = shellOf('Opens when the Sine run ends.');
		expect(from.open('Shock', 'srs')).toBe(false);
		expect(opened).toEqual([]);
		expect(from.wanted).toBeNull();
	});
});

describe('what a seed leaves as the draft has it', () => {
	it('is said with what the specification states and why', () => {
		expect(notFilledWords({ label: 'Direction', lines: ['3 shocks each way'], why: 'The test fires one way: run it again with the pulse the other way up' })).toBe('3 shocks each way. The test fires one way: run it again with the pulse the other way up.');
	});

});

describe('what an offered object is read at', () => {
	it('is a channel or a record where the test takes one curve, and nothing where it takes the whole matrix', () => {
		expect(Object.fromEntries(SEED_MODULES.map((m) => [m, readBy(m)]))).toMatchObject({ random: 'channel', sine: 'channel', srs: 'channel', classical_shock: 'record', twr: 'record', mimo_random: null, mimo_sine: null, mimo_shock: null, mimo_mixed: null, mimo_twr: null, playback: null });
	});
});

describe('a screen opened for a specification', () => {
	it('is scrolled to it only once it has been laid out', async () => {
		const frames: (() => void)[] = [];
		let scrolled = false;
		const done = afterLayout(() => (scrolled = true), (f) => frames.push(f));
		expect([scrolled, frames.length]).toEqual([false, 1]);
		frames.shift()!();
		await Promise.resolve();
		await Promise.resolve();
		expect([scrolled, frames.length]).toEqual([false, 1]);
		frames.shift()!();
		await done;
		expect(scrolled).toBe(true);
	});
});

describe('a note of a seed', () => {
	it('is a sentence of its own, with the checksum in it apart', () => {
		const sum = 'b7562d8e'.repeat(8);
		expect(noteWords(`issued from Life, event Lift, as revision A by R. Vale; the record of its derivation is Lift Random, SHA-256 ${sum}`)).toEqual({
			said: 'Issued from Life, event Lift, as revision A by R. Vale; the record of its derivation is Lift Random',
			checksum: sum
		});
		expect(noteWords('it rests on simulated data')).toEqual({ said: 'It rests on simulated data', checksum: null });
	});
});

describe('what came in place of a pressed button', () => {
	const at = (top: number, tall = 0) => {
		let went = 0;
		showTop({ getBoundingClientRect: () => ({ top, bottom: top + tall }) as DOMRect, scrollIntoView: () => void went++ }, 1000);
		return went;
	};
	it('is brought to its top where that is out of view, and else stays put', () => {
		expect([at(-168), at(60), at(950)]).toEqual([1, 1, 1]);
		expect([at(200), at(318)]).toEqual([0, 0]);
		// a panel whose buttons, at its foot, are under the action bar
		expect([at(400, 500), at(420, 501)]).toEqual([0, 1]);
	});

	it('is what a press that brought it leaves the keyboard on, once it is laid out', () => {
		const settle = readFileSync(resolve(process.cwd(), 'src/lib/acquire/setupFiles/SetupFileBar.svelte'), 'utf8').split('async function settle()')[1].split('\n	}')[0];
		expect(settle).toMatch(/came\.focus\(\{ preventScroll: true \}\);\s*await afterLayout\(\(\) => showTop\(came\)\);/);
	});
});

/** A floor is read with the tones it stands under. */
const beside = (a: SeedAnswer) => (a.origin.also ? { tones: a.origin.also[0].object } : {});
const SHAKERS = ['mimo_random', 'mimo_sine', 'mimo_shock', 'mimo_mixed', 'mimo_twr'] as const;

/** A several-shaker screen on the golden station, its draft the golden one, its store watching the table. */
async function shakers(module: SetupModule, local: Storage | null = null, references: ReferenceShelf | null = null) {
	const all = await shell(local, references);
	const { acq, bar, stores } = all;
	const { channels, base, answer } = { ...seeded(module), ...(JSON.parse(readFileSync(resolve(GOLDEN, `seeds/${module}.json`), 'utf8')) as { channels: ChannelRow[] }) };
	acq.rows = channels as never;
	expect(await acq.applyTable()).toBe(true);
	const several = [stores.mimo, stores.mimoShock, stores.mimoSine, stores.mimoTwr, stores.mimoMixed];
	await Promise.all(several.map((s) => s.sync()));
	const files = bar(module);
	files.host.fill(base);
	const stop = several.map((s) => s.watch());
	flushSync();
	const store = files.host.store as unknown as { setup: unknown; actions: Record<string, { reason: string | null; enabled: boolean }> };
	const draft = () => JSON.stringify(store.setup);
	// the table the seed asks for: the first control is a monitor, and a new row is the last control
	const rows = structuredClone(acq.server!.channels);
	const wanted = rows.map((r) => (r.role === 'control' && r.index === rows.find((x) => x.role === 'control')!.index ? { ...r, role: 'monitor' as const } : r));
	const added = Math.max(...rows.map((r) => r.index)) + 1;
	wanted.push({ ...newRow(added, 'control'), description: answer.controls!.at(-1)! });
	return { ...all, files, answer, store, draft, rows, wanted, added, several, stop: () => stop.forEach((f) => f()) };
}
const settled = async () => {
	flushSync();
	await new Promise((r) => setTimeout(r, 30));
	flushSync();
};
const tableOf = (rows: readonly ChannelRow[]) => canonical(rows);

describe('a seed\'s channel table', () => {
	it('is sent as the project\'s own table is, and no run arms on it before the operator reviews it', async () => {
		const { files, answer, asked, acq, analysis, wanted, stop } = await shakers('mimo_shock');
		// the station holds a restored table nobody has reviewed
		acq.draftSource = { kind: 'file', name: 'kept.csv' };
		await acq.applyTable();
		await settled();
		expect(acq.restored?.name).toBe('kept.csv');
		analysis.wanted = wanted;
		expect(await files.chooseSeed(answer.origin.object, beside(answer))).toBe(false);
		asked.length = 0;
		expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
		await settled();
		const sent = asked.find((a) => a.method === 'channels.set' && !a.params.dry_run)!;
		expect(acq.restored, 'the arm block stays in force').not.toBeNull();
		expect(asked.some((a) => a.method === 'channels.apply')).toBe(false);
		await expect(acq.control.request('mimo_shock.arm', {})).rejects.toThrow();

		// main's own path for the same change of table, from the same station
		const other = await shakers('mimo_shock');
		other.acq.homeReview = { direction: 'use', name: String((sent.params.source as { name: string }).name), rows: wanted, environments: {}, changes: [], tables: [], warnings: [], report: null, replaces: false } as never;
		await other.acq.applyTable();
		other.asked.length = 0;
		expect(await other.acq.takeProjectTable()).toBe(true);
		const main = other.asked.find((a) => a.method === 'channels.set')!;
		expect({ ...sent.params, revision: 0 }).toEqual({ ...main.params, revision: 0 });

		// the operator's own review is what clears it
		expect(await acq.applyRestored()).toBe(true);
		expect(acq.restored).toBeNull();
		stop();
		other.stop();
	});

	it('is not remembered for a later start', async () => {
		const kept = new Map<string, string>();
		const had = globalThis.localStorage;
		Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) } });
		try {
			const { files, answer, analysis, wanted, stop } = await shakers('mimo_sine');
			const before = kept.get('hertzforge.lastAppliedTable');
			expect(before).toBeTruthy();
			analysis.wanted = wanted;
			await files.chooseSeed(answer.origin.object, beside(answer));
			expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
			await settled();
			expect(kept.get('hertzforge.lastAppliedTable')).toBe(before);
			stop();
		} finally {
			Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: had });
		}
	});

	it('is not applied by itself, though the same rows were the last applied on this computer', async () => {
		const kept = new Map<string, string>();
		const had = globalThis.localStorage;
		Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) } });
		try {
			const { files, answer, acq, analysis, wanted, stop } = await shakers('mimo_random');
			kept.set('hertzforge.lastAppliedTable', JSON.stringify(wanted));
			analysis.wanted = wanted;
			await files.chooseSeed(answer.origin.object, beside(answer));
			expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
			await settled();
			expect(acq.restored).not.toBeNull();
			expect(acq.restoredIsLastApplied).toBe(false);
			expect(await acq.applyLastTableOnce()).toBe(false);
			// the operator's own review ends it
			expect(await acq.applyRestored()).toBe(true);
			stop();
		} finally {
			Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: had });
		}
	});

	for (const module of SHAKERS)
		it(`${module}: holds Arm and Start for a control the seed made that has no abort limits, until they are typed`, async () => {
			const { files, answer, acq, analysis, wanted, added, store, stop } = await shakers(module);
			expect(acq.limitsWait, 'an operator\'s own table is not held').toBeNull();
			analysis.wanted = wanted;
			await files.chooseSeed(answer.origin.object, beside(answer));
			expect(files.tablePending!.noLimits.join(' ')).toContain(`Channel ${added}`);
			expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
			await settled();
			expect(await acq.applyRestored()).toBe(true);
			expect(acq.limitsWait).toMatch(new RegExp(`channel ${added}\\b.*a seed made`, 'i'));
			const held = holdForLimits({ arm: { visible: true, enabled: true, reason: null }, start: { visible: true, enabled: true, reason: null } } as never, acq.limitsWait);
			expect(held.arm).toEqual({ visible: true, enabled: false, reason: acq.limitsWait });
			expect(held.start.enabled).toBe(false);
			expect(String(Object.getOwnPropertyDescriptor(Object.getPrototypeOf(store), 'actions')!.get), 'the screen\'s verbs are held').toContain('holdForLimits');
			acq.rows = acq.rows.map((r) => (r.index === added ? { ...r, abort: { ...r.abort, accel_g: 20 } } : r));
			expect(await acq.applyTable()).toBe(true);
			expect(acq.limitsWait).toBeNull();
			stop();
		});
});

/** The seed pending, taken with its protective numbers typed. */
async function take(files: SetupFiles, answer: SeedAnswer) {
	for (const n of answer.protective) files.seedPending!.typed[n.path] = typedForm(n.value);
	expect(await files.takeSeed(), files.refused ?? '').toBe(true);
}

/** Saves the draft and gives back what the project then holds. */
async function saved(files: SetupFiles, analysis: FakeAnalysis): Promise<TestSetupObject> {
	let kept: TestSetupObject | null = null;
	const request = analysis.request.bind(analysis);
	analysis.request = (async (method: string, params: Record<string, unknown> = {}) => {
		if (method === 'project.save_setup') {
			kept = JSON.parse(JSON.stringify(params.setup)) as TestSetupObject;
			return { name: params.name, project: analysis.summary };
		}
		if (method === 'project.setups') return { setups: [], runs: [] };
		if (method === 'project.open_setup') return { setup: kept };
		return request(method, params);
	}) as typeof analysis.request;
	files.saveName = 'Kept';
	expect(await files.save(), files.note?.text).toBe(true);
	return kept!;
}

/** `v` as JSON readers may give it back: every object's members the other way round, a written-out number a last digit off. */
const turned = <T,>(v: T): T => (Array.isArray(v) ? v.map(turned) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).reverse().map(([k, x]) => [k, turned(x)])) : typeof v === 'number' && !Number.isInteger(v) ? v * (1 + Number.EPSILON) : v) as T;

describe('a setup seeded from a specification that is not issued', () => {
	type Draft = { setup: { record: { notes: string } }; apply(): Promise<boolean> };
	for (const module of SEED_MODULES)
		it(`${module}: says so from its origin, whatever is deleted from the notes`, async () => {
			const local = storage();
			const all = module.startsWith('mimo_') ? await shakers(module, local) : { ...(await shell(local)), stop: () => {} };
			const { bar, asked, analysis, stop } = all;
			const files = bar(module);
			const { base, answer } = seeded(module);
			files.host.fill(base);
			const words = answer.origin.standing!.words;
			await files.chooseSeed(answer.origin.object, beside(answer));
			await take(files, answer);
			expect(files.origin.edited, 'as it was taken').toBe(false);
			const store = files.host.store as unknown as Draft;
			store.setup.record.notes = 'mine alone';
			flushSync();
			const own = `${words}\nmine alone`;
			expect(files.originWords, 'the setup bar').toContain(words);
			expect(files.host.config()!.notes, 'the setup sent').toBe(own);
			asked.length = 0;
			await store.apply();
			for (const a of asked.filter((x) => /\.configure$|^mimo_random\.setup$/.test(x.method))) expect(((a.params.config ?? a.params.setup) as Config).notes, 'the request the run record is written from').toBe(own);
			const file = await saved(files, analysis);
			expect(file.origin, 'the saved setup').toEqual(expect.objectContaining({ kind: 'typed', standing: answer.origin.standing, object: answer.origin.object, checksum: answer.origin.checksum, edited: true }));
			expect(files.originWords, 'the setup bar once saved').toContain('The setup was changed after the seed was taken.');
			expect(file.config.notes).toBe(own);
			expect(files.originWords).toContain(words);
			stop();
			// loaded again, before the setup bar is shown
			const again = await shell(local);
			const host = hostFor({ control: again.acq.control, acquire: again.acq, ...again.stores, config: {} } as unknown as AppState, module);
			(host.store as Draft).setup.record.notes = '';
			if (host.config()) expect(host.config()!.notes, 'after a reload').toBe(words);
		});

	it('says the edited channel table is not applied, where that is why no input matches', async () => {
		const { bar, acq, analysis } = await shell();
		const files = bar('mimo_random');
		const { answer } = seeded('mimo_random');
		const request = analysis.request.bind(analysis);
		analysis.request = (async (method: string, params: Record<string, unknown> = {}) => {
			const said = (await request(method, params)) as SeedAnswer;
			return method === 'project.seed' ? { ...said, stopped: [{ control: '1X+', why: 'no input is at 1X+ or is called it', how: 'Name it' }] } : said;
		}) as typeof analysis.request;
		acq.rows[0].description = '1X+';
		expect(await files.chooseSeed(answer.origin.object, beside(answer))).toBe(false);
		expect(files.refused).toMatch(/apply the edited channel table first/);
	});

	for (const module of SEED_MODULES)
		it(`${module}: an issued one is still named after its setup is saved and opened again`, async () => {
			const all = module.startsWith('mimo_') ? await shakers(module, storage()) : { ...(await shell()), stop: () => {} };
			const files = all.bar(module);
			const { base, answer } = seeded(module);
			const words = 'Setup seeded from "Gust", revision B, as issued.';
			files.host.fill(base);
			await files.chooseSeed(answer.origin.object, beside(answer));
			files.seedPending!.answer.origin.standing = { state: 'issued', words };
			await take(files, answer);
			const file = await saved(files, all.analysis);
			expect(file.origin).toMatchObject({ kind: 'seed', standing: { state: 'issued', words } });
			expect(files.originWords).toBe(`Setup from the saved setup "Kept". ${words}`);
			expect(await files.openSaved('Kept')).toBe(true);
			expect(files.originWords, 'opened again').toBe(`Setup from the saved setup "Kept". ${words}`);
			expect(files.origin.edited).toBe(false);
			// the project gives an object's members in an order of its own: the setup the service holds is still this one
			const store = files.host.store as unknown as { apply(): Promise<boolean>; setupStatus: string };
			if (await store.apply()) {
				const ask = all.analysis.request.bind(all.analysis);
				all.analysis.request = (async (method: string, params: Record<string, unknown> = {}) => {
					const got = (await ask(method, params)) as { setup?: TestSetupObject };
					return method === 'project.open_setup' ? { setup: { ...got.setup!, config: turned(got.setup!.config) } } : got;
				}) as typeof all.analysis.request;
				expect(await files.openSaved('Kept'), files.refused ?? '').toBe(true);
				expect(store.setupStatus).toBe('applied');
				expect(files.said?.text).toContain('identical to the setup the control service holds');
			}
			all.stop();
		});

	it('sends the sentence in the request that configures the run', async () => {
		const { bar, asked } = await shell();
		const files = bar('random');
		const { base, answer } = seeded('random');
		files.host.fill(base);
		await files.chooseSeed(answer.origin.object, beside(answer));
		await take(files, answer);
		const store = files.host.store as unknown as Draft;
		store.setup.record.notes = '';
		asked.length = 0;
		await store.apply();
		const sent = asked.find((a) => a.method === 'random.configure' && !a.params.dry_run)!;
		expect((sent.params.config as Config).notes).toBe(answer.origin.standing!.words);
	});

	it('heads the notes of an issued one with how it stands, and leaves those of a typed setup as they were typed', async () => {
		const { bar, analysis } = await shell();
		const files = bar('random');
		const answer = asIssued('random');
		const request = analysis.request.bind(analysis);
		analysis.request = (async (method: string, params: Record<string, unknown>) => (method === 'project.seed' ? structuredClone(answer) : request(method, params))) as typeof analysis.request;
		const store = files.host.store as unknown as Draft;
		store.setup.record.notes = 'typed';
		expect(files.host.config()!.notes).toBe('typed');
		await files.chooseSeed(answer.origin.object, beside(answer));
		await take(files, answer);
		const own = String(seeded('random').answer.sets.find((x) => x.path === 'notes')?.value ?? 'typed');
		expect(files.host.config()!.notes).toBe(`${answer.origin.standing!.words}\n${own}`);
		expect(store.setup.record.notes).toBe(own);
	});
});

describe('a stored model chosen in MIMO Random', () => {
	it('stays chosen, with what was entered for it, when a seed is taken', async () => {
		const { bar, stores, stop } = await shakers('mimo_random');
		const files = bar('mimo_random');
		const { base, answer } = seeded('mimo_random');
		files.host.fill(base);
		stores.mimo.model.draft.source = 'model';
		stores.mimo.model.draft.path = '/data/models/plate';
		const chosen = JSON.stringify(stores.mimo.model.draft);
		await files.chooseSeed(answer.origin.object, beside(answer));
		await take(files, answer);
		expect(JSON.stringify(stores.mimo.model.draft)).toBe(chosen);
		// and the run does not start another way than the one chosen
		expect(stores.mimo.model.missing).toMatch(/load the stored model/);
		stop();
	});
});

describe('a control a seed made with no abort limits', () => {
	for (const module of SHAKERS)
		it(`${module}: is held after a reload and from a reopened setup file, until its limits are typed`, async () => {
			const local = storage();
			const { files, answer, acq, analysis, wanted, added, stop } = await shakers(module, local);
			analysis.wanted = wanted;
			await files.chooseSeed(answer.origin.object, beside(answer));
			expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
			await settled();
			await take(files, answer);
			const file = await saved(files, analysis);
			expect(file.origin).toMatchObject({ kind: 'seed', made_controls: [added] });
			expect(files.origin.origin, 'saved, and still from there').toMatchObject({ kind: 'setup', made_controls: [added] });
			stop();

			// the same browser, loaded again: only the origin is left of what was held
			local.removeItem('hertzforge.acquire.seedControls.v1');
			const held = new RegExp(`channel ${added}\\b.*a seed made`, 'i');
			const again = await shell(local);
			again.acq.rows = wanted as never;
			expect(await again.acq.applyTable()).toBe(true);
			expect(again.acq.limitsWait, 'after a reload').toMatch(held);

			// another browser, which knows the setup by its file alone
			const other = await shakers(module);
			other.acq.rows = wanted as never;
			expect(await other.acq.applyTable()).toBe(true);
			await settled();
			expect(other.acq.limitsWait, 'an operator\'s own table').toBeNull();
			other.analysis.request = (async () => ({ setup: file })) as typeof other.analysis.request;
			if (!(await other.files.openSaved('Kept'))) expect(other.files.confirm(), other.files.refused ?? '').toBe(true);
			expect(other.acq.limitsWait, 'from the file').toMatch(held);
			other.acq.rows = other.acq.rows.map((r) => (r.index === added ? { ...r, abort: { ...r.abort, accel_g: 20 } } : r));
			expect(await other.acq.applyTable()).toBe(true);
			expect(other.acq.limitsWait, 'typed').toBeNull();
			other.stop();
		});
});

describe('a seeded setup, once the screen is loaded again', () => {
	for (const module of SEED_MODULES)
		it(`${module}: is the setup it was, its reference with it`, async () => {
			const [local, references, server] = [storage(), shelf(), createControlServer({ speed: 20 })];
			const load = async (first: boolean) => {
				const { channels } = JSON.parse(readFileSync(resolve(GOLDEN, `seeds/${module}.json`), 'utf8')) as { channels: ChannelRow[] };
				const all = await shell(local, references, server);
				if (first && (module.startsWith('mimo_') || module === 'playback')) {
					all.acq.rows = channels as never;
					expect(await all.acq.applyTable()).toBe(true);
				}
				const several = Object.values(all.stores);
				await Promise.all(several.map((s) => s.sync()));
				const stop = [all.acq, ...several].map((s) => s.watch());
				await settled();
				return { files: all.bar(module), stop: () => stop.forEach((f) => f()) };
			};
			const first = await load(true);
			const { base, answer } = seeded(module);
			first.files.host.fill(base);
			expect(await first.files.chooseSeed(answer.origin.object, beside(answer)), first.files.refused ?? '').toBe(true);
			await take(first.files, answer);
			await settled();
			const before = first.files.host.config();
			expect(before).not.toBeNull();
			first.stop();
			const again = await load(false);
			// a law's parameters nobody stated are written out at the service's own defaults once its catalog is read
			const differs = configDifferences(before, again.files.host.config()).filter((line) => !/law\..*params\.\w+: not in the setup/.test(line));
			expect(differs).toEqual([]);
			again.stop();
		});

	for (const module of ['mimo_random', 'mimo_mixed'] as const)
		it(`${module}: says to take the seed again where the browser lost the reference`, async () => {
			const local = storage();
			const { files, answer, stop } = await shakers(module, local);
			expect(await files.chooseSeed(answer.origin.object, beside(answer)), files.refused ?? '').toBe(true);
			await take(files, answer);
			await settled();
			stop();
			const again = await shell(local);
			await settled();
			const store = again.bar(module).host.store as { pending: string | null };
			expect(store.pending).toMatch(/no longer held: open the setup or take the seed again/);
		});
});

describe('abort limits typed before the seed is taken', () => {
	for (const module of SHAKERS)
		it(`${module}: are kept when it is taken`, async () => {
			const { files, answer, acq, analysis, wanted, added, stop } = await shakers(module);
			analysis.wanted = wanted;
			await files.chooseSeed(answer.origin.object, beside(answer));
			expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
			await settled();
			acq.rows = acq.rows.map((r) => (r.index === added ? { ...r, abort: { ...r.abort, accel_g: 20 } } : r));
			expect(await acq.applyTable()).toBe(true);
			await settled();
			await take(files, answer);
			await settled();
			expect(acq.server!.channels.find((r) => r.index === added)!.abort.accel_g).toBe(20);
			expect(acq.limitsWait).toBeNull();
			stop();
		});
});

describe('a seed that is not taken', () => {
	for (const module of SHAKERS)
		it(`${module}: leaves the draft as it was, with its table applied and after Cancel`, async () => {
			const { files, answer, acq, analysis, rows, wanted, draft, several, stop } = await shakers(module);
			const before = [draft(), ...several.map((s) => JSON.stringify(s.setup))];
			const now = () => [draft(), ...several.map((s) => JSON.stringify(s.setup))];
			analysis.wanted = wanted;
			await files.chooseSeed(answer.origin.object, beside(answer));
			await settled();
			expect(now(), 'reading it').toEqual(before);
			expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
			await settled();
			expect(files.seedPending).not.toBeNull();
			expect(tableOf(acq.server!.channels)).toBe(tableOf(wanted));
			expect(now(), 'applying its table').toEqual(before);
			await files.cancel();
			await settled();
			expect(now(), 'after Cancel').toEqual(before);
			expect(tableOf(acq.server!.channels), 'the former table is back').toBe(tableOf(rows));
			expect(files.note?.text).toMatch(/former channel table/);
			stop();
		});

	for (const module of SEED_MODULES.filter((m) => !m.startsWith('mimo_')))
		it(`${module}: Cancel leaves the draft as it was`, async () => {
			const { bar } = await shell();
			const files = bar(module);
			const { base, answer } = seeded(module);
			files.host.fill(base);
			const store = files.host.store as { setup: unknown };
			const before = JSON.stringify(store.setup);
			await files.chooseSeed(answer.origin.object, beside(answer));
			await files.cancel();
			expect(JSON.stringify(store.setup)).toBe(before);
		});

	it('is read again where the station\'s table changed under it', async () => {
		const { files, answer, acq, stop } = await shakers('mimo_shock');
		expect(await files.chooseSeed(answer.origin.object, beside(answer)), files.refused ?? '').toBe(true);
		acq.rows = acq.rows.map((r, i) => (i ? r : { ...r, description: 'Another' }));
		await acq.applyTable();
		for (const n of answer.protective) files.seedPending!.typed[n.path] = typedForm(n.value);
		expect(await files.takeSeed()).toBe(false);
		expect(files.refused).toMatch(/channel table changed/);
		stop();
	});
});

describe('what a seed says before it is taken', () => {
	const ctx = (module: SetupModule, config: Config) => ({ module, protocol: 'sds/1', config, roundTrip: (c: Config) => c, canImport: true });

	for (const module of SEED_MODULES)
		it(`${module}: lists every member the draft holds: filled, left with its value, or never set by a seed`, async () => {
			const { bar } = await shell();
			const files = bar(module);
			const { answer, base } = seeded(module);
			if (answer.channel_table) answer.channel_table.compared = true;
			files.host.fill(base);
			const config = module.startsWith('mimo_') ? base : files.host.config()!;
			const v = vetSeed(answer, ctx(module, config));
			expect(v.refused).toBeNull();
			const f = answer.fields!;
			expect(unclassed(f, config), 'a member no list names').toEqual([]);
			expect(unclassed(f, { ...config, something_new: 1 })).toEqual(['something_new']);
			expect(v.left.length).toBeGreaterThan(0);
			// a ceiling is among those no seed sets, with the draft's value
			expect(v.never.some((l) => /ceiling.*: .*\d/i.test(l)), v.never.join('\n')).toBe(true);
			expect(v.left.some((l) => /ceiling \(|pretest/i.test(l))).toBe(false);
			// what the draft does not state is named too
			for (const kind of ['left', 'never'] as const) for (const name of v.unstated[kind]) expect(name).not.toBe('');
		});

	it('says the same of a specification no derivation made', () => {
		const { answer, base } = seeded('random');
		const v = vetSeed({ ...answer, not_filled: [] }, ctx('random', base));
		expect(v.left.some((l) => l.startsWith('Schedule, mode: '))).toBe(true);
		expect(v.never.some((l) => l.startsWith('Control, drive ceiling (V rms): '))).toBe(true);
	});

	it('says what the test does not hold and what it rests on before the rest, and once', () => {
		const { answer, base } = seeded('random');
		const effect = 'the limit at 12X+ is not held by this test';
		const stated = { ...answer, notes: ['a note', `12X+: ${effect}`, 'it rests on simulated data'], findings: [{ kind: 'limit_not_held', effect }, { kind: 'phase_open', effect: 'phases are zero' }], origin: { ...answer.origin, marks: ['simulated data'] } } as SeedAnswer;
		const v = vetSeed(stated, ctx('random', base));
		expect(v.heed).toEqual(['The limit at 12X+ is not held by this test.', 'It rests on simulated data, not on measurements alone.']);
		expect(notesOf(stated)).toEqual(['a note']);
		// where the seed's own sentence says it of the reference, the note does not say it again
		const table = { ...stated, findings: [], origin: { ...stated.origin, marks: ['simulated data', 'inherited table'], reference_from: 'The reference is from an inherited table, not a measurement.' } } as SeedAnswer;
		expect(vetSeed(table, ctx('random', base)).heed).toEqual(['It rests on simulated data, not on measurements alone.']);

		const [noise, long] = ['At 5 to 9 Hz the reference is likely noise.', 'No several-shaker shock test can hold it as it is.'];
		const several = { ...answer, notes: [`Levels at the noise: ${noise}`, `Pulse too long: ${long}`, 'a note'], findings: [{ kind: 'levels_at_noise', effect: noise }, { kind: 'shock_record_too_long', effect: long }] } as SeedAnswer;
		expect(vetSeed(several, ctx('random', base)).heed).toEqual([noise, long]);
		expect(notesOf(several)).toEqual(['a note']);
	});

	it('says beside a phase that it was assumed, where no phase was stated, and only there', () => {
		const sine = seeded('mimo_sine').answer;
		const open = (parts?: string[]) => [{ kind: 'phase_open', effect: 'The seed writes 0 degrees at each control.', details: { facts: parts ? { parts } : {} } }];
		const phases = (a: SeedAnswer) => a.mapping!.flatMap((m) => putsOf(a, m)).filter((p) => /phase|peak at/.test(p));
		expect(phases(sine).every((p) => !p.includes('assumed')), 'a stated phase').toBe(true);
		const told = phases({ ...sine, findings: open() });
		expect(told).toHaveLength(sine.mapping!.length);
		expect(told[0]).toBe('phase 0 degrees, assumed');
		// Mixed Mode says it of the tones the finding names
		const mixed = seeded('mimo_mixed').answer;
		expect(phases(mixed)[0]).toBe('Blade: 1 g peak at 0 degrees, assumed');
		expect(phases({ ...mixed, findings: open(['Another']) })[0]).toBe('Blade: 1 g peak at 0 degrees');
		const panel = readFileSync(resolve(process.cwd(), 'src/lib/acquire/setupFiles/SeedPanel.svelte'), 'utf8');
		expect(panel).toContain('putsOf(a, m)');
	});

	it('says the time on test once, where the seed does not fill it', () => {
		const { answer, base } = seeded('random');
		const stated = { ...answer, shown: [], not_filled: [{ label: 'Time on test', lines: ['600 s'], why: 'Set how the test ends' }, { label: 'Direction', lines: [], why: 'One way' }] } as SeedAnswer;
		const v = vetSeed(stated, ctx('random', base));
		expect(v.time).toEqual(['Time on test: 600 s. Set how the test ends.']);
		expect(notFilledOf(stated, v.time).map((n) => n.label)).toEqual(['Direction']);
	});

	it('takes no seed that would set what no seed may', () => {
		const { answer, base } = seeded('random');
		const v = vetSeed({ ...answer, sets: [...answer.sets, { path: 'control.drive_ceiling_vrms', value: 9 }] }, ctx('random', base));
		expect(v.refused).toMatch(/no seed may set.*drive ceiling/i);
	});

	it('takes no seed that would set MIMO Mixed\'s ceiling rule, by itself or within its law', () => {
		const { answer, base } = seeded('mimo_mixed');
		const rule = { id: 'another' };
		for (const set of [{ path: 'law.ceiling_rule.id', value: 'another' }, { path: 'law.ceiling_rule', value: rule }, { path: 'law', value: { ...(base.law as Config), ceiling_rule: rule } }]) {
			const sets = [...answer.sets, set];
			const stated = { ...answer, sets, channel_table: undefined } as unknown as SeedAnswer;
			expect(vetSeed(stated, ctx('mimo_mixed', base)).refused, set.path).toMatch(/no seed may set.*ceiling rule/i);
		}
	});

	it('is refused where a control was matched to no one row, or the match is not the draft\'s', () => {
		const { answer, base } = seeded('mimo_shock');
		const stopped = { ...answer, stopped: [{ control: '2Z+', why: 'two rows are at 2Z+', how: 'Turn one off' }] };
		expect(vetSeed(stopped, ctx('mimo_shock', base)).refused).toMatch(/2Z\+: two rows are at 2Z\+\. Turn one off/);
		expect(vetSeed(answer, ctx('mimo_shock', base)).refused).toMatch(/channel table/);
		const swapped = structuredClone(answer);
		swapped.channel_table!.compared = true;
		const c = swapped.channel_table!.controls;
		[c[0].channel, c[1].channel] = [c[1].channel, c[0].channel];
		expect(vetSeed(swapped, ctx('mimo_shock', base)).refused).toMatch(/order/);
	});

	it('begins with what the specification is, and marks the setup, its file and its notes', async () => {
		const { bar, stores } = await shell();
		const files = bar('random');
		const { answer, base } = seeded('random');
		files.host.fill({ ...base, notes: 'Setup seeded from "Old", a specification that is not issued.\nkeep this' });
		await files.chooseSeed(answer.origin.object, beside(answer));
		const words = answer.origin.standing!.words;
		expect(files.seedPending!.answer.origin.standing!.words).toBe(words);
		for (const n of answer.protective) files.seedPending!.typed[n.path] = typedForm(n.value);
		expect(await files.takeSeed()).toBe(true);
		expect(files.host.config()!.notes).toBe(`${words}\nkeep this`);
		expect(files.originWords).toContain(words);
		// an edit is the operator's own setup, and it is still marked
		(files.host.store as { setup: { title: string } }).setup.title = 'Edited';
		expect(files.originWords).toContain(words);
		expect(files.origin.recorded).toEqual({ kind: 'typed', standing: answer.origin.standing, object: answer.origin.object, checksum: answer.origin.checksum, edited: true });
		void stores;
	});
});

describe('every member of a setup\'s wire type', () => {
	it('is classed as one a seed fills, leaves, or may never set', () => {
		const t = (file: string, type: string) => ({ file, type });
		const found = wireLeaves({ random: t('types.ts', 'RandomConfig'), sine: t('sine.ts', 'SineConfig'), srs: t('srs.ts', 'SrsConfig'), classical_shock: t('shock.ts', 'ShockConfig'), twr: t('twr.ts', 'TwrConfig'), mixed: t('mixed.ts', 'MixedConfig'), mimo_random: t('mimo.ts', 'MimoSetup'), mimo_sine: t('mimoSine.ts', 'MimoSineConfig'), mimo_shock: t('mimoShock.ts', 'MimoShockConfig'), mimo_mixed: t('mimoMixed.ts', 'MimoMixedConfig'), mimo_twr: t('mimoTwr.ts', 'MimoTwrConfig'), playback: t('playback.ts', 'PlaybackConfig') });
		for (const module of SEED_MODULES) {
			const f = seeded(module).answer.fields!;
			const known = new Set([...f.filled, ...f.left, ...f.never]);
			expect(found[module].filter((p) => !known.has(p)), module).toEqual([]);
		}
	}, 60000);
});

describe('what a seed panel says in words', () => {
	/** The panel's lists for each module's golden seed on its golden draft. */
	const vetted = (module: SetupModule, more: Partial<Parameters<typeof vetSeed>[1]> = {}) => {
		const { base, answer } = seeded(module);
		// the table its controls are matched to is its own test
		return vetSeed({ ...answer, channel_table: undefined }, { module, protocol: 'sds/1', config: base, roundTrip: (c: Config) => c, canImport: true, ...more });
	};

	it.each(SEED_MODULES)('%s: no member goes by its wire name, and no value is written as the wire has it', (module) => {
		const v = vetted(module);
		expect(v.refused).toBeNull();
		for (const line of [...v.unsaid, ...v.added, ...v.lost, ...v.left, ...v.never, ...v.unstated.left, ...v.unstated.never, ...v.heed]) {
			expect(line, `${module}: ${line}`).not.toMatch(/[a-z0-9]_[a-z]|[{}]|\\"|per \(s\)|\b(frac|vrms|vpk|params|psd|sysid|fs|avg|pts)\b/);
		}
	});

	it('does not say in one line that a member goes and in another that the screen never had it', () => {
		const answer = { ...asIssued('sine'), sets: [{ path: 'profile.rows', value: [{ freq_hz: 62, value: 3 }] }], protective: [], imports: [], shown: undefined } as SeedAnswer;
		const v = vetSeed(answer, { module: 'sine', protocol: 'sds/1', config: { profile: { label: 'Old', rows: [] } }, roundTrip: ({ profile }: Config) => ({ profile: { rows: (profile as Config).rows } }), canImport: false });
		expect([...v.unsaid, ...v.lost].join('\n')).not.toMatch(/the seed takes it out|does not keep it/);
	});

	it('says what goes with the draft\'s own kind of test once, as taken out, never as of the seed', () => {
		const answer = { ...asIssued('sine'), sets: [{ path: 'test.kind', value: 'dwell' }, { path: 'test.freq_hz', value: 62 }], protective: [], imports: [], shown: undefined } as SeedAnswer;
		const v = vetSeed(answer, { module: 'sine', protocol: 'sds/1', config: { test: { kind: 'sweep', direction: 'up', rate: { law: 'log', oct_per_min: 2 } } }, roundTrip: ({ test }: Config) => ({ test: { kind: (test as Config).kind, freq_hz: (test as Config).freq_hz } }), canImport: false });
		expect(v.lost).toEqual([]);
		expect(v.unsaid.join('\n')).toMatch(/direction: up now, taken out/);
		expect(v.unsaid.join('\n')).not.toMatch(/control law log/);
	});

	it('gives a Sine draft the levels of the seed, over an end the draft was saved with', () => {
		const holds = [{ sweeps: 1 }, { sweeps: 4 }];
		expect(suitSine({ test: { kind: 'sweep', end: { duration_s: 900 } }, schedule: { per_level: { sweeps: 1 }, holds } })).toEqual({ test: { kind: 'sweep' }, schedule: { per_level: { sweeps: 1 }, holds } });
		// a seed that states no sweeps leaves a draft's saved end, and a dwell's seconds are not a sweep's
		expect(suitSine({ test: { kind: 'sweep', end: { duration_s: 900 } }, schedule: {} })).toEqual({ test: { kind: 'sweep', end: { duration_s: 900 } }, schedule: {} });
		expect(suitSine({ test: { kind: 'sweep' }, schedule: { holds: [{ seconds: 30 }] } })).toEqual({ test: { kind: 'sweep' }, schedule: {} });
	});

	it('says a level held for sweeps wants seconds where the seed is of a dwell', () => {
		const schedule = { mode: 'auto', per_level: { sweeps: 1 }, full_level: { sweeps: 2 } };
		expect(sweepsNeed({ test: { kind: 'dwell' }, schedule })).toEqual([expect.stringMatching(/holds each level but the last and full level for a count of sweeps.*give seconds there, under Schedule/)]);
		expect(sweepsNeed({ test: { kind: 'dwell' }, schedule: { ...schedule, per_level: { seconds: 5 }, full_level: { seconds: 40 } } })).toEqual([]);
		expect(sweepsNeed({ test: { kind: 'sweep' }, schedule })).toEqual([]);
		expect(sweepsNeed({ test: { kind: 'dwell' }, schedule: { ...schedule, mode: 'manual' } })).toEqual([]);
	});

	it('says how long the test lasts, whether the draft has it already or not', () => {
		const answer = { ...asIssued('random'), sets: [{ path: 'schedule.full_level_s', value: 300 }], protective: [], imports: [], shown: [{ path: 'schedule.full_level_s', label: 'Time at full level', lines: ['5 min'] }] } as SeedAnswer;
		const on = (seconds: number) => vetSeed(answer, { module: 'random', protocol: 'sds/1', config: { schedule: { full_level_s: seconds } }, roundTrip: (c: Config) => c, canImport: false }).time;
		expect(on(300)).toEqual(['Time at full level: 5 min, as the draft has it']);
		expect(on(60)).toEqual(['Time at full level: 5 min']);
		const vetted = vetSeed(answer, { module: 'random', protocol: 'sds/1', config: { schedule: { full_level_s: 60 } }, roundTrip: (c: Config) => c, canImport: false });
		expect([vetted.said, vetted.unsaid, vetted.changes.length]).toEqual([[], [], 1]);
	});

	it('says before it is taken that no alarm can come before the abort, why, and where to type one', () => {
		const answer = { ...asIssued('mixed'), sets: [{ path: 'parts.0.body.alarm_db', value: [3, 3] }], protective: [], imports: [], shown: undefined } as SeedAnswer;
		const config = (abort: number[]) => ({ parts: [{ name: 'Tone 1', body: { alarm_db: [1, 1], abort_db: abort } }] });
		const heed = (abort: number[], sets = answer.sets) => vetSeed({ ...answer, sets }, { module: 'mixed', protocol: 'sds/1', config: config(abort), roundTrip: (c: Config) => c, canImport: false }).heed;
		expect(heed([6, 6])).toEqual([]);
		expect(heed([3, 3])).toEqual(["The alarm band is no narrower than the abort band: Tone 1 (3 dB below, 3 dB above). The run would abort with no alarm before it. One of the two is the draft's own; the specification does not state it. After taking the seed, type a narrower alarm under Tones & Bands."]);
		// a list of parts that states an alarm and no abort: the abort is the draft's own there too
		const parts = [{ name: 'Tone 1', body: { alarm_db: [3, 3] } }];
		const filled = () => ({ parts: parts.map((each) => ({ ...each, body: { ...each.body, abort_db: [3, 3] } })) });
		const said = vetSeed({ ...answer, sets: [{ path: 'parts', value: parts }] } as never, { module: 'mixed', protocol: 'sds/1', config: config([6, 6]), roundTrip: filled as never, canImport: false }).heed;
		expect(said[0]).toContain("One of the two is the draft's own");
		expect(heed([1, 1], [{ path: 'parts.0.body.alarm_db', value: [6, 6] }, { path: 'parts.0.body.abort_db', value: [6, 6] }])[0]).toMatch(/states one band, and the test needs two/);
	});

	it('names a tab each test screen has', () => {
		const tabs = { sine: SINE_SECTIONS, srs: SRS_SECTIONS, twr: TWR_SECTIONS, mixed: MIXED_SECTIONS, mimo_random: MIMO_SECTIONS, mimo_sine: MSINE_SECTIONS, mimo_shock: MS_SECTIONS, mimo_mixed: MMIX_SECTIONS, mimo_twr: MTWR_SECTIONS };
		const { random, ...rest } = ALARM_AT;
		expect(readFileSync(resolve(process.cwd(), 'src/lib/acquire/RandomScreen.svelte'), 'utf8')).toContain(`label: '${random}'`);
		expect(Object.keys(rest).sort()).toEqual(Object.keys(tabs).sort());
		for (const [module, at] of Object.entries(rest)) expect(tabs[module as keyof typeof tabs].map((t) => t.label), module).toContain(at);
	});

	it('sends an SRS to the tab its alarm band is on', () => {
		const answer = { ...asIssued('srs'), sets: [], protective: [{ path: 'envelope.abort_db', value: [9, 6], label: 'The abort band' }], imports: [], shown: undefined } as unknown as SeedAnswer;
		const heed = vetSeed(answer, { module: 'srs', protocol: 'sds/1', config: { envelope: { alarm_db: [9, 6], abort_db: [9, 6] } }, roundTrip: (c: Config) => c, canImport: false }).heed;
		expect(heed[0]).toMatch(/type a narrower alarm under Envelope\.$/);
	});

	it('gives the true reason where no one input matches a control, whatever the draft holds', () => {
		const answer = { ...asIssued('mimo_random'), stopped: [{ control: '101Z+', why: 'two inputs are called 101Z+', how: 'Give each input its own name' }] } as SeedAnswer;
		expect(vetSeed(answer, { module: 'mimo_random', protocol: 'sds/1', config: null, roundTrip: (c: Config) => c, canImport: true }).refused).toMatch(/two inputs are called 101Z\+/);
	});
});

/** With a browser storage of its own while `run` runs. */
async function withStorage(run: (kept: Map<string, string>) => Promise<void>): Promise<void> {
	const kept = new Map<string, string>();
	const had = globalThis.localStorage;
	Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k) } });
	try {
		await run(kept);
	} finally {
		Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: had });
	}
}

describe('a run while a seed is awaited', () => {
	for (const module of SEED_MODULES)
		it(`${module}: is held from the reading of the seed until it is answered, and a reading can be put away`, async () => {
			const { bar, analysis } = await shell();
			const files = bar(module);
			files.host.fill(seeded(module).base);
			const { answer } = seeded(module);
			let release = () => {};
			const gate = new Promise<void>((r) => (release = r));
			const request = analysis.request.bind(analysis);
			analysis.request = (async (method: string, params: Record<string, unknown> = {}) => {
				if (method === 'project.seed') await gate;
				return request(method, params);
			}) as typeof analysis.request;
			const first = files.chooseSeed(answer.origin.object, beside(answer));
			expect(files.awaiting).toMatch(/is being read/);
			files.stopReading();
			expect([files.awaiting, files.busy, files.reading]).toEqual([null, null, null]);
			release();
			expect(await first).toBe(false);
			expect([files.seedPending, files.tablePending, files.refused], 'what was put away does not come up later').toEqual([null, null, null]);
		});

	it('is said to the screen by the bar, and is over once the screen is left', async () => {
		const { bar, acq } = await shell();
		const files = bar('srs');
		files.host.awaitSeed!('The seed is awaited.');
		expect(acq.seedAwaited).toBe('The seed is awaited.');
		await files.leave();
		expect(acq.seedAwaited).toBeNull();
	});

	it('is held while the seed waits to be taken, and free after Cancel', async () => {
		const { bar } = await shell();
		const files = bar('srs');
		const { answer, base } = seeded('srs');
		files.host.fill(base);
		await files.chooseSeed(answer.origin.object, beside(answer));
		expect(files.awaiting).toMatch(/not in the draft yet/);
		await files.cancel();
		expect(files.awaiting).toBeNull();
	});
});

describe('the station table after a seed that is not taken', () => {
	it('is applied in the one step of Cancel where it is the table last applied here', () =>
		withStorage(async () => {
			const { files, answer, acq, analysis, wanted, rows, stop } = await shakers('mimo_sine');
			analysis.wanted = wanted;
			await files.chooseSeed(answer.origin.object, beside(answer));
			expect(await files.applySeedTable(), files.refused ?? '').toBe(true);
			await settled();
			expect(await files.cancel()).toBe(true);
			await settled();
			expect(tableOf(acq.server!.channels)).toBe(tableOf(rows));
			expect(acq.restored, 'no second apply is asked for').toBeNull();
			expect(files.note?.text).toMatch(/back and applied/);
			expect(acq.refusal).toBeNull();
			stop();
		}));

	it('is never applied by itself while a seed is read or its table is on the station', () =>
		withStorage(async () => {
			const { acq, stop } = await shakers('mimo_mixed');
			acq.draftSource = { kind: 'project', name: 'kept' };
			await acq.applyTable();
			await settled();
			expect(acq.restoredIsLastApplied).toBe(true);
			acq.seedAwaited = 'The seed is being read.';
			expect(acq.restoredIsLastApplied).toBe(false);
			acq.seedAwaited = null;
			acq.draftsHeld = true;
			expect(await acq.applyLastTableOnce()).toBe(false);
			acq.draftsHeld = false;
			expect(await acq.applyLastTableOnce()).toBe(true);
			stop();
		}));

	it('says nothing of an apply nobody asked for that came too late', () =>
		withStorage(async () => {
			const { acq, stop } = await shakers('mimo_mixed');
			acq.draftSource = { kind: 'project', name: 'kept' };
			await acq.applyTable();
			await settled();
			const request = acq.control.request.bind(acq.control);
			acq.control.request = (async (method: string, params?: Record<string, unknown>) => {
				// another table came while the apply was on its way
				if (method === 'channels.apply') return request(method, { ...params, revision: 1 });
				return request(method, params);
			}) as typeof acq.control.request;
			expect(await acq.applyLastTableOnce()).toBe(false);
			expect(acq.refusal).toBeNull();
			stop();
		}));
});

describe('what the test has to be given with a seed', () => {
	it('is, for a target of another kind in MIMO Shock, the law of that kind, said before it is taken', async () => {
		const { stores } = await shell();
		const ms = stores.mimoShock;
		await ms.refreshLaws();
		ms.setup.kind = 'waveform';
		const [wave, srs] = [ms.defaultLaw('waveform')!, ms.defaultLaw('srs')!];
		expect(wave.id).not.toBe(srs.id);
		const own = { target: { kind: 'srs' }, control: { max_pulses: 9, law: { id: wave.id, params: {} } } };
		expect(ms.suitLaw(own).control).toMatchObject({ max_pulses: 9, law: { id: srs.id } });
		// one already right, and one the setup does not name, stay
		const right = { target: { kind: 'srs' }, control: { law: { id: srs.id, params: {} } } };
		expect(ms.suitLaw(right)).toBe(right);
		// a law a seed only names has its own settings written out, so the draft it is taken into does not change after
		const named = { target: { kind: 'srs' }, control: { law: { id: srs.id } } };
		expect((ms.suitLaw(named).control as unknown as { law: { id: string; params: object } }).law).toEqual({ id: srs.id, params: Object.fromEntries(srs.params.map((p) => [p.key, 'default' in p ? p.default : expect.anything()])) });
		const none = { target: { kind: 'srs' } };
		expect(ms.suitLaw(none)).toBe(none);
	});

	it('is, for tones in MIMO Mixed on lines too far apart, what to type and where', async () => {
		const { bar } = await shell();
		const needs = bar('mimo_mixed').host.needs!;
		const config = { estimation: { fs_hz: 4096, n_pts: 1024 }, exclusion_hz: 4, parts: [{ enabled: true, body: { kind: 'tone' } }] };
		expect(needs(config)).toEqual([expect.stringMatching(/lines are 4 Hz apart.*type at least 8 Hz there, under Parts/)]);
		expect(needs({ ...config, exclusion_hz: 8 })).toEqual([]);
		expect(needs({ ...config, parts: [] })).toEqual([]);
	});
});

describe('the document a seeded run is to', () => {
	const seeded = (over = {}) => ({ sets: [], origin: { kind: 'seed', object: 'Floor Spec', checksum: 'x', issued: { revision: 'B' }, ...over } }) as unknown as SeedAnswer;
	const document = (config: Record<string, unknown>, answer = seeded()) => markOf(answer, config).find((s) => s.path === 'specification')?.value;

	it('is the specification by its name and revision, where the setup names none', () => {
		expect(document({ notes: '', specification: null })).toEqual({ document: 'Floor Spec, revision B', clause: '' });
		expect(document({ notes: '', specification: { document: 'Floor Spec, revision A', clause: '' } })).toEqual({ document: 'Floor Spec, revision B', clause: '' });
	});

	it('is never written over one the operator named, nor for a specification not issued', () => {
		expect(document({ notes: '', specification: { document: 'Test Plan 12', clause: '4.1' } })).toBeUndefined();
		expect(document({ notes: '', specification: null }, seeded({ issued: undefined }))).toBeUndefined();
	});
});
