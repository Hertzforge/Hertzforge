/**
 * The System ID page: a window turns to it as identification starts and back to its own page as the
 * test does, once a stage and never over the operator's own choice, and a layout kept without the
 * page gets it with every page of its own as it was.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { SINE_PLOT_TYPES } from '../sine/sineLayout';
import { defaultSetup } from '../setup';
import { AcquireState } from '../store.svelte';
import { DisplayState, RANDOM_SCREEN } from '../display/display.svelte';
import { newPlotSpec } from '../plots/types';
import { fits } from './grid';
import { defaultRandomScreen, MAX_PAGES, plotPage, RANDOM_SYSID, screenKey, toSaved } from './layout';
import { ScreenState, type ScreenHooks } from './screen.svelte';
import { stageOf, SYSID_PAGE_ID, SysidTurn, withSysidPage } from './sysid';

/** The effects run (a microtask). */
const effects = async () => {
	await Promise.resolve();
	await Promise.resolve();
};

function memoryStorage(): Storage {
	const m = new Map<string, string>();
	return {
		get length() {
			return m.size;
		},
		clear: () => m.clear(),
		getItem: (k) => m.get(k) ?? null,
		key: (i) => [...m.keys()][i] ?? null,
		removeItem: (k) => void m.delete(k),
		setItem: (k, v) => void m.set(k, v)
	};
}

type Run = { run_id: string | null; state: string; phase: string };

/** A main window whose run the test sets, on the Limits page to begin with. */
async function window_(storage: Storage | null = null, hooks: ScreenHooks = RANDOM_SCREEN) {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 20 }), 1) });
	let run = $state<Run>({ run_id: 'r-1', state: 'armed', phase: 'armed' });
	const s = new ScreenState(client, hooks, { setupTitle: () => 'Bench', showing: () => true, storage, session: null, events: null, run: () => run });
	const stop = s.watch();
	await effects();
	s.selectPage('pg-2');
	return {
		s,
		stop,
		async to(state: string, phase: string, run_id = 'r-1') {
			run = { run_id, state, phase };
			await effects();
			return s.page.name;
		}
	};
}

describe('turning to the System ID page', () => {
	it('reads a loop and a test that fires pulses as testing, whatever each calls it', () => {
		const at = (phase: string) => stageOf({ state: 'running', phase });
		expect(['sysid', 'floor_only', 'engaged', 'full_level', 'waiting', 'firing', 'armed'].map(at)).toEqual(['identifying', 'test', 'test', 'test', 'test', 'test', null]);
	});

	it('turns to it as identification starts and stays through the hold for review', async () => {
		const w = await window_();
		expect(w.s.page.name).toBe('Limits');
		expect(await w.to('running', 'sysid')).toBe('System ID');
		expect(await w.to('running', 'coherence_gate')).toBe('System ID');
		expect(await w.to('review', 'awaiting_review')).toBe('System ID');
		w.stop();
	});

	it('turns back to the page the operator had as the test starts, held for review or not', async () => {
		for (const held of [true, false]) {
			const w = await window_();
			await w.to('running', 'sysid');
			if (held) await w.to('review', 'awaiting_review');
			expect(await w.to('running', 'engaged')).toBe('Limits');
			expect(await w.to('running', 'full_level')).toBe('Limits');
			w.stop();
		}
	});

	it('turns to the first page of the run when the one the operator had is gone', async () => {
		const w = await window_();
		await w.to('running', 'sysid');
		w.s.removePage('pg-2');
		expect(await w.to('running', 'engaged')).toBe('Control');
		w.stop();
	});

	it("leaves a page the operator picks until the next stage, and then keeps that page as the operator's", async () => {
		const w = await window_();
		await w.to('running', 'sysid');
		w.s.selectPage('pg-3');
		expect(await w.to('running', 'coherence_gate')).toBe('Responses');
		expect(await w.to('review', 'awaiting_review')).toBe('System ID');
		expect(await w.to('running', 'engaged')).toBe('Responses');
		// back on System ID by hand during the test: nothing turns it away
		w.s.selectPage(SYSID_PAGE_ID);
		expect(await w.to('running', 'full_level')).toBe('System ID');
		w.stop();
		// on a page of the run as the test starts: it stays
		const v = await window_();
		await v.to('running', 'sysid');
		v.s.selectPage('pg-3');
		expect(await v.to('running', 'engaged')).toBe('Responses');
		v.stop();
	});

	it('stays on System ID when the run faults or is stopped in identification', async () => {
		for (const [state, phase] of [['finished', 'aborted'], ['finished', 'coherence_hold'], ['stopping', 'ramping_down'], ['finished', 'stopped']]) {
			const w = await window_();
			await w.to('running', 'sysid');
			expect(await w.to(state, phase)).toBe('System ID');
			// New Run and its own identification: the operator's page is still the one from before
			await w.to('armed', 'armed', 'r-2');
			expect(await w.to('running', 'sysid', 'r-2')).toBe('System ID');
			expect(await w.to('running', 'engaged', 'r-2')).toBe('Limits');
			w.stop();
		}
	});

	it('turns for each run, and not at all in a window opened in the middle of a test', async () => {
		const w = await window_();
		await w.to('running', 'sysid');
		await w.to('running', 'engaged');
		await w.to('finished', 'stopped');
		expect(await w.to('running', 'sysid', 'r-2')).toBe('System ID');
		w.stop();
		const turn = new SysidTurn();
		const l = withSysidPage(defaultRandomScreen(), RANDOM_SYSID, 1.4);
		expect(turn.next('r-1', 'test', l, RANDOM_SYSID, SYSID_PAGE_ID)).toBeNull();
	});

	it('leaves a window of its own on its page through a whole run', async () => {
		const server = createControlServer({ speed: 40 });
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
		const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
		const opts = { setupTitle: () => null, showing: () => true, session: null, events: null, storage: null };
		const main = new DisplayState(client, { ...opts, run: () => acq.run });
		const popped = new DisplayState(client, { ...opts, page: 'pg-3' });
		const stops = [main.watch(), popped.watch()];
		client.connect();
		await client.whenOpen();
		await acq.sync();
		await acq.claim();
		acq.setup = { ...defaultSetup(), acquisition: { fs_hz: 8192, n_pts: 1024, n_avg: 2 } };
		expect(await acq.apply()).toBe(true);
		expect(await acq.start()).toBe(true);
		const until = async (cond: () => boolean) => {
			const t0 = Date.now();
			while (!cond()) {
				if (Date.now() - t0 > 8000) throw new Error('timed out waiting');
				await new Promise((r) => setTimeout(r, 5));
			}
		};
		await until(() => acq.run?.state === 'review');
		expect([main.page.name, popped.page.name]).toEqual(['System ID', 'Responses']);
		expect(acq.run?.review?.rows.length).toBeGreaterThan(0);
		// the identified response and the drive are on the page's plots while it holds
		await until(() => (main.plotData('pl-sysid-frf')?.views.length ?? 0) > 0);
		expect(await acq.proceed()).toBe(true);
		await until(() => acq.run?.phase === 'engaged');
		expect([main.page.name, popped.page.name]).toEqual(['Control', 'Responses']);
		await acq.abort();
		for (const stop of stops) stop();
	});
});

describe('a layout kept before the page', () => {
	it("gets it after the operator's own pages, which stay as they were, with the review off the dock", async () => {
		const storage = memoryStorage();
		const old = defaultRandomScreen();
		old.pages[1].name = 'Fixture Limits';
		old.pages[0].panels[0].at = { x: 0, y: 0, w: 5, h: 12 };
		old.pages[0].panels[1].at = { x: 5, y: 0, w: 7, h: 12 };
		// as it was saved, before the dock had the review's card
		old.dock.cards = old.dock.cards.filter((c) => c.kind !== 'review');
		storage.setItem(screenKey('random', 'Bench'), toSaved(old));
		const w = await window_(storage);
		expect(w.s.pages.map((p) => p.name)).toEqual(['Control', 'Fixture Limits', 'Responses', 'System ID']);
		expect(toSaved({ ...w.s.layout, pages: w.s.pages.slice(0, 3) })).toBe(toSaved({ ...old, dock: w.s.layout.dock }));
		expect(w.s.dock.cards.find((c) => c.kind === 'review')?.shown).toBe(false);
		expect(w.s.dock.cards.filter((c) => c.kind !== 'review')).toEqual(old.dock.cards);
		expect(w.s.pages.filter((p) => p.id === SYSID_PAGE_ID)).toHaveLength(1);
		expect(await w.to('running', 'sysid')).toBe('System ID');
		w.stop();
	});

	it('gets it beside as many pages as a layout may hold, and keeps every one when it is read back', async () => {
		const storage = memoryStorage();
		const full = defaultRandomScreen();
		while (full.pages.length < MAX_PAGES) full.pages.push({ ...full.pages[2], id: `pg-${20 + full.pages.length}`, name: `Mine ${full.pages.length}`, panels: [] });
		storage.setItem(screenKey('random', 'Bench'), toSaved(full));
		const w = await window_(storage);
		expect(w.s.pages).toHaveLength(MAX_PAGES + 1);
		expect(w.s.canAddPage).toBe(false);
		w.s.movePage(SYSID_PAGE_ID, -1);
		w.s.renamePage(SYSID_PAGE_ID, 'Identify');
		await effects();
		w.stop();
		const v = await window_(storage);
		expect(v.s.pages.map((p) => p.name)).toEqual([...full.pages.slice(0, -1).map((p) => p.name), 'Identify', full.pages[MAX_PAGES - 1].name]);
		v.stop();
	});

	it('fills the page with the response, the coherence, what plays and the review', async () => {
		const page = RANDOM_SYSID.page(1.4);
		expect(page.panels.map((p) => (p.kind === 'plot' ? p.plot.quantity : p.card))).toEqual(['frf', 'coherence', 'drive', 'time', 'spectrogram', 'review']);
		expect(fits(page.panels, page.cols, page.rows)).toBe(true);
		expect(page.panels.reduce((n, p) => n + p.at.w * p.at.h, 0)).toBe(page.cols * page.rows);
	});

	it("takes a test type's own page for it where its layout has one, and adds none", async () => {
		const identification = SINE_PLOT_TYPES.find((t) => t.id === 'identification')!;
		const control = SINE_PLOT_TYPES.find((t) => t.id === 'control')!;
		const own = plotPage('pg-4', 'Identification', [{ id: 'pl-9', plot: newPlotSpec(identification) }]);
		const hooks: ScreenHooks = {
			testType: 'sine',
			types: SINE_PLOT_TYPES,
			cards: ['run'],
			defaultLayout: () => ({ ...defaultRandomScreen(), pages: [plotPage('pg-1', 'Control', [{ id: 'pl-1', plot: newPlotSpec(control) }]), plotPage('pg-2', 'Limits', []), own] }),
			sysid: { quantity: 'identification', page: () => own }
		};
		const w = await window_(null, hooks);
		expect(w.s.pages.map((p) => p.name)).toEqual(['Control', 'Limits', 'Identification']);
		expect(await w.to('running', 'sysid')).toBe('Identification');
		expect(await w.to('running', 'engaged')).toBe('Limits');
		w.stop();
	});
});
