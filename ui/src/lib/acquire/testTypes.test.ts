/**
 * The test-type chooser's rules: what it offers, what it remembers, and the live-run rule, first
 * on their own and then against the mock control service with a run driven from another screen.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory, type MockServer } from '$lib/protocol/mock/socket';
import { defaultSetup } from './setup';
import { AcquireState } from './store.svelte';
import type { FinderState } from '$lib/protocol/modelFinder';
import type { RandomState } from '$lib/protocol/types';
import { liveTestOf, TEST_GROUPS, TEST_TYPES, TestTypeView, typesIn, type LiveTest, type TestType } from './testTypes.svelte';

const until = async (cond: () => boolean, ms = 8000) => {
	const t0 = Date.now();
	while (!cond()) {
		if (Date.now() - t0 > ms) throw new Error('timed out waiting');
		await new Promise((r) => setTimeout(r, 5));
	}
};

/** A view over a live answer the test sets by hand. */
function viewOf(initial: LiveTest = undefined, types?: readonly TestType[]) {
	const src = { live: initial as LiveTest };
	const view = new TestTypeView(() => src.live, types);
	return { src, view };
}

describe('the test types', () => {
	it('lists Single Output, MIMO and Specialized, in that order, with their test types in order', () => {
		expect(TEST_GROUPS.map((g) => g.title)).toEqual(['Single Output', 'MIMO', 'Specialized']);
		expect(typesIn('single').map((t) => t.title)).toEqual(['Random', 'Sine', 'Mixed Mode', 'Classical Shock', 'SRS', 'TWR']);
		expect(typesIn('mimo').map((t) => t.title)).toEqual(['MIMO Random', 'MIMO Shock', 'MIMO Sine', 'MIMO Mixed Mode', 'MIMO TWR']);
		expect(typesIn('specialized').map((t) => t.title)).toEqual(['Recorder', 'Explorer', 'Playback', 'Modal Test', 'Test Series', 'Model Finder']);
		// Every test type is in exactly one section, and the keyboard order is the sections' order.
		expect(TEST_GROUPS.flatMap((g) => typesIn(g.id))).toEqual([...TEST_TYPES]);
		// Every MIMO test type is offered.
		expect(typesIn('mimo').filter((t) => t.ready).map((t) => t.id)).toEqual(['mimo_random', 'mimo_shock', 'mimo_sine', 'mimo_mixed', 'mimo_twr']);
		expect(typesIn('specialized')[0].summary).toMatch(/no drive/);
		expect(typesIn('specialized')[2].summary).toMatch(/open loop/);
	});

	it('gives each of the seventeen test types one plain line, and only Random, Sine, Mixed Mode, Classical Shock, SRS, TWR, MIMO Random, MIMO Shock, MIMO Sine, MIMO Mixed Mode, MIMO TWR, Recorder, Explorer, Playback, Modal Test, Test Series and Model Finder can be chosen', () => {
		expect(TEST_TYPES).toHaveLength(17);
		// Mixed Mode is listed in Single Output, after Sine, and can be chosen.
		expect(TEST_TYPES.find((t) => t.id === 'mixed')).toMatchObject({ group: 'single', title: 'Mixed Mode', ready: true });
		// MIMO Mixed Mode is listed in MIMO, after MIMO Sine, and can be chosen.
		expect(TEST_TYPES.find((t) => t.id === 'mimo_mixed')).toMatchObject({ group: 'mimo', title: 'MIMO Mixed Mode', summary: 'Sine tones and narrowband random on a random floor, on several shakers controlled together.', ready: true });
		expect(TEST_TYPES.filter((t) => t.ready).map((t) => t.id)).toEqual(['random', 'sine', 'mixed', 'shock', 'srs', 'twr', 'mimo_random', 'mimo_shock', 'mimo_sine', 'mimo_mixed', 'mimo_twr', 'recorder', 'explorer', 'playback', 'modal_test', 'series', 'model_finder']);
		for (const t of TEST_TYPES) {
			expect(t.summary).toMatch(/^[A-Z][^\n]{20,100}\.$/);
			// What the test is, never a note to developers.
			expect(t.summary).not.toMatch(/\b[QM]\d+\b|#\d+|todo|tbd|port|issue|milestone/i);
		}
		const { view } = viewOf(null);
		expect(TEST_TYPES.filter((t) => view.canChoose(t.id)).map((t) => t.id)).toEqual(['random', 'sine', 'mixed', 'shock', 'srs', 'twr', 'mimo_random', 'mimo_shock', 'mimo_sine', 'mimo_mixed', 'mimo_twr', 'recorder', 'explorer', 'playback', 'modal_test', 'series', 'model_finder']);
		expect(TEST_TYPES.filter((t) => !t.ready).every((t) => view.whyNot(t.id) === 'Coming')).toBe(true);
	});
});

describe('the chooser', () => {
	it('opens on the chooser once the service says nothing is live, and keeps the choice for the session', () => {
		const { src, view } = viewOf();
		// Opening, with no answer yet: neither screen is shown.
		view.open();
		expect(view.deciding).toBe(true);
		expect(view.screen).toBeNull();
		src.live = null;
		expect(view.screen).toBe('chooser');
		view.settle(null);
		expect(view.screen).toBe('chooser');
		expect(view.last).toBeNull();

		// A test type the chooser does not know is refused, and the chooser stays.
		expect(view.choose('nothing' as never)).toBe(false);
		expect(view.screen).toBe('chooser');
		expect(view.takeFocus()).toBe(false);

		// Random opens its screen, which takes the keyboard focus once.
		expect(view.choose('random')).toBe(true);
		expect(view.screen).toBe('random');
		expect(view.last).toBe('random');
		expect(view.takeFocus()).toBe(true);
		expect(view.takeFocus()).toBe(false);

		// Away to another workspace and back: still Random.
		view.open();
		expect(view.screen).toBe('random');
		expect(view.takeFocus()).toBe(false);

		// Back to the chooser: it remembers Random, and the focus goes to its card.
		expect(view.canLeave).toBe(true);
		expect(view.toChooser()).toBe(true);
		expect(view.screen).toBe('chooser');
		expect(view.last).toBe('random');
		expect(view.takeFocus()).toBe(true);
		view.open();
		expect(view.screen).toBe('chooser');
	});

	it('has no way back to the chooser from a live run, and opens straight to a live run', () => {
		const { src, view } = viewOf(null);
		view.settle(null);
		view.choose('random');
		src.live = 'random';
		expect(view.canLeave).toBe(false);
		expect(view.toChooser()).toBe(false);
		expect(view.screen).toBe('random');

		// The run ends: the way back returns.
		src.live = null;
		expect(view.toChooser()).toBe(true);
		expect(view.screen).toBe('chooser');

		// The workspace opens while a run is live: straight to the run.
		src.live = 'random';
		view.open();
		expect(view.screen).toBe('random');
		expect(view.toChooser()).toBe(false);

		// A screen that opens before the service answers goes to the run as soon as it is known.
		const fresh = viewOf();
		expect(fresh.view.deciding).toBe(true);
		fresh.src.live = 'random';
		expect(fresh.view.screen).toBe('random');
		fresh.view.settle('random');
		expect(fresh.view.screen).toBe('random');
		expect(fresh.view.last).toBe('random');
		expect(fresh.view.takeFocus()).toBe(false);
	});

	it('keeps a chooser on screen when a run goes live elsewhere, and returns to the run on request', () => {
		const { src, view } = viewOf(null);
		view.settle(null);
		src.live = 'random';
		view.settle('random');
		// No jump: the operator is on the chooser, and the run's card and the run pill return to it.
		expect(view.screen).toBe('chooser');
		expect(view.canChoose('random')).toBe(true);
		expect(view.showRun()).toBe(true);
		expect(view.screen).toBe('random');
		expect(view.takeFocus()).toBe(true);
		expect(view.toChooser()).toBe(false);
		src.live = null;
		expect(view.showRun()).toBe(false);
	});

	it('refuses another test type while a run is live, and says when it opens', () => {
		const types: TestType[] = TEST_TYPES.map((t) => ({ ...t, ready: t.id === 'random' || t.id === 'sine' }));
		const { src, view } = viewOf(null, types);
		view.settle(null);
		expect(view.choose('sine')).toBe(true);
		expect(view.toChooser()).toBe(true);
		src.live = 'random';
		expect(view.canChoose('sine')).toBe(false);
		expect(view.whyNot('sine')).toBe('Opens when the Random run ends.');
		expect(view.choose('sine')).toBe(false);
		expect(view.choose('random')).toBe(true);
		expect(view.screen).toBe('random');
	});

	it('names a Model Finder run as the live one through its holds, and waits for its answer', () => {
		const none = { status: null, syncError: 'refused' };
		const random = { run: { state: 'configured' } as RandomState, syncError: null };
		const of = (state: FinderState['state'] | null) => liveTestOf(random, 'open', none, none, none, none, none, none, none, none, none, none, none, none, none, none, undefined, { status: state ? { state } : null, syncError: null });
		for (const s of ['starting', 'armed', 'running', 'held', 'stopping'] as const) expect(of(s)).toBe('model_finder');
		for (const s of ['none', 'configured', 'finished'] as const) expect(of(s)).toBeNull();
		expect(of(null)).toBeUndefined();
	});

	it('reads a live run from the Random store, and nothing live from a service it cannot reach', () => {
		expect(liveTestOf({ run: null, syncError: null }, 'offline')).toBeUndefined();
		expect(liveTestOf({ run: null, syncError: null }, 'connecting')).toBeUndefined();
		expect(liveTestOf({ run: null, syncError: null }, 'open')).toBeUndefined();
		expect(liveTestOf({ run: null, syncError: 'refused' }, 'open')).toBeNull();
		expect(liveTestOf({ run: null, syncError: null }, 'retrying')).toBeNull();
		expect(liveTestOf({ run: null, syncError: null }, 'incompatible')).toBeNull();
	});

	it('reads a live classical shock run, and waits for its store to answer too', () => {
		const random = { run: { state: 'configured' } as RandomState, syncError: null };
		const mimo = { status: { state: 'unconfigured' as const }, syncError: null };
		expect(liveTestOf(random, 'open', mimo, { status: { state: 'review' }, syncError: null })).toBe('shock');
		expect(liveTestOf(random, 'open', mimo, { status: { state: 'stopping' }, syncError: null })).toBe('shock');
		expect(liveTestOf(random, 'open', mimo, { status: { state: 'finished' }, syncError: null })).toBeNull();
		// the shock store has not answered yet: whether a run is live is not known
		expect(liveTestOf(random, 'open', mimo, { status: null, syncError: null })).toBeUndefined();
		expect(liveTestOf(random, 'open', mimo, { status: null, syncError: 'refused' })).toBeNull();
	});

	it('reads a live SRS shock run, and waits for its store to answer too', () => {
		const random = { run: { state: 'configured' } as RandomState, syncError: null };
		const mimo = { status: { state: 'unconfigured' as const }, syncError: null };
		const shock = { status: { state: 'finished' as const }, syncError: null };
		expect(liveTestOf(random, 'open', mimo, shock, { status: { state: 'running' }, syncError: null })).toBe('srs');
		expect(liveTestOf(random, 'open', mimo, shock, { status: { state: 'armed' }, syncError: null })).toBe('srs');
		expect(liveTestOf(random, 'open', mimo, shock, { status: { state: 'configured' }, syncError: null })).toBeNull();
		expect(liveTestOf(random, 'open', mimo, shock, { status: null, syncError: null })).toBeUndefined();
		expect(liveTestOf(random, 'open', mimo, shock, { status: null, syncError: 'refused' })).toBeNull();
		// SRS shock is served: its card can be chosen.
		expect(new TestTypeView(() => null).whyNot('srs')).toBeNull();
	});

	it('reads a live MIMO Shock run, waits for its store to answer, and keeps the other cards closed while it runs', () => {
		const random = { run: { state: 'configured' } as RandomState, syncError: null };
		const idle = { status: { state: 'unconfigured' as const }, syncError: null };
		const live = (state: 'running' | 'review' | 'finished' | null) => liveTestOf(random, 'open', idle, idle, idle, idle, undefined, undefined, undefined, idle, state === null ? { status: null, syncError: null } : { status: { state }, syncError: null });
		expect(live('running')).toBe('mimo_shock');
		expect(live('review')).toBe('mimo_shock');
		expect(live('finished')).toBeNull();
		expect(live(null)).toBeUndefined();
		const view = new TestTypeView(() => 'mimo_shock');
		expect(view.whyNot('shock')).toBe('Opens when the MIMO Shock run ends.');
		expect(view.canChoose('mimo_shock')).toBe(true);
		expect(new TestTypeView(() => null).whyNot('mimo_shock')).toBeNull();
	});
});

describe('Calibrate', () => {
	it('opens from Configure and goes back to it, and Configure still goes back to where it was opened', () => {
		const { src, view } = viewOf(null);
		view.settle(null);
		view.choose('random');
		// Not from a test type's screen: only from Configure.
		view.toCalibrate();
		expect(view.screen).toBe('random');
		view.toConfigure();
		view.toCalibrate();
		expect(view.screen).toBe('calibrate');
		expect(view.takeFocus()).toBe(true);
		view.fromCalibrate();
		expect(view.screen).toBe('configure');
		view.fromConfigure();
		expect(view.screen).toBe('random');
		// Configure opened from Calibrate goes to Configure, not to a new place to come back to.
		view.toConfigure();
		view.toCalibrate();
		view.toConfigure();
		expect(view.screen).toBe('configure');
		view.fromConfigure();
		expect(view.screen).toBe('random');
		expect(src.live).toBeNull();
	});
});

describe('the chooser against the control service', () => {
	async function screen(server: MockServer, name: string) {
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
		const acq = new AcquireState(client, { name, session: null, local: null, checkDelayMs: 0 });
		const view = new TestTypeView(() => liveTestOf(acq, client.status));
		const unwatch = view.watch();
		client.connect();
		await client.whenOpen();
		await acq.sync();
		return { client, acq, view, unwatch };
	}

	it('follows a run another screen drives: the chooser stays, the run opens, and a new screen goes straight to it', async () => {
		const server = createControlServer({ speed: 10 });
		const a = await screen(server, 'Shell on bench-pc');
		const b = await screen(server, 'Shell on laptop');
		await until(() => b.view.screen === 'chooser');
		expect(b.view.live).toBeNull();

		// A drives a run; B, on the chooser, sees it live and stays put.
		expect(a.view.choose('random')).toBe(true);
		expect(await a.acq.claim()).toBe(true);
		const d = defaultSetup();
		d.acquisition = { fs_hz: 8192, n_pts: 1024, n_avg: 2 };
		d.schedule = { mode: 'auto', levels: [{ db: 0, dwell_s: 0 }], full_level_s: 30 };
		d.control.review_after_sysid = false;
		a.acq.setup = d;
		expect(await a.acq.apply()).toBe(true);
		expect(await a.acq.start()).toBe(true);
		await until(() => b.acq.run?.state === 'running');
		await until(() => b.view.live === 'random');
		expect(b.view.screen).toBe('chooser');
		expect(a.view.toChooser()).toBe(false);
		expect(a.view.screen).toBe('random');

		// A third screen opens during the run: it never shows the chooser.
		const shown: (string | null)[] = [];
		const c = await (async () => {
			const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(server, 1) });
			const acq = new AcquireState(client, { name: 'Shell on tablet', session: null, local: null, checkDelayMs: 0 });
			const view = new TestTypeView(() => liveTestOf(acq, client.status));
			const unwatch = view.watch();
			shown.push(view.screen);
			client.connect();
			await client.whenOpen();
			shown.push(view.screen);
			await acq.sync();
			shown.push(view.screen);
			return { client, acq, view, unwatch };
		})();
		await until(() => c.view.last === 'random');
		expect(shown[0]).toBeNull();
		expect(shown).not.toContain('chooser');
		expect(shown.at(-1)).toBe('random');
		expect(c.view.screen).toBe('random');
		expect(c.view.canLeave).toBe(false);

		// B returns to the run from the chooser.
		expect(b.view.choose('random')).toBe(true);
		expect(b.view.screen).toBe('random');

		// The run ends: every screen can go back to the chooser.
		expect(await b.acq.abort()).toBe(true);
		await until(() => a.acq.run?.state === 'finished' && c.acq.run?.state === 'finished');
		for (const s of [a, b, c]) {
			expect(s.view.canLeave).toBe(true);
			expect(s.view.toChooser()).toBe(true);
			s.unwatch();
			s.client.close();
		}
	});
});

describe('a live MIMO Random run', () => {
	const open = 'open' as const;
	it('is the live test while its status is live, and nothing is live once both runs have answered', () => {
		const idle = { run: { state: 'configured' } as never, syncError: null };
		expect(liveTestOf(idle, open, { status: { state: 'running' }, syncError: null })).toBe('mimo_random');
		expect(liveTestOf(idle, open, { status: { state: 'review' }, syncError: null })).toBe('mimo_random');
		expect(liveTestOf(idle, open, { status: { state: 'finished' }, syncError: null })).toBeNull();
		// MIMO Random's status not read yet: not known.
		expect(liveTestOf(idle, open, { status: null, syncError: null })).toBeUndefined();
		// A service without MIMO Random: nothing of it is live.
		expect(liveTestOf(idle, open, { status: null, syncError: 'no such method' })).toBeNull();
	});

	it('closes the chooser to every other test type while it runs', () => {
		const { view } = viewOf('mimo_random');
		expect(view.whyNot('random')).toBe('Opens when the MIMO Random run ends.');
		expect(view.canLeave).toBe(false);
	});
});

describe('a series of tests', () => {
	const open = 'open' as const;
	const idle = { run: { state: 'configured' } as never, syncError: null };
	const run = { status: { state: 'running' as const }, syncError: null };
	const over = { status: { state: 'finished' as const }, syncError: null };
	const series = (state: 'none' | 'running' | 'stopped', isLive: boolean) => ({ status: { state }, syncError: null, isLive, underWay: state !== 'none' });
	type Nones = [undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined, undefined];
	const live = (m: typeof run | typeof over, s: ReturnType<typeof series>) => liveTestOf(idle, open, m, ...(Array(13).fill(undefined) as Nones), s);

	it('is the live test while its steps run, whether or not a test of it plays', () => {
		expect(live(run, series('running', true))).toBe('series');
		expect(live(over, series('running', true))).toBe('series');
		// Stopped for a person with a test held: still the series' own.
		expect(live(run, series('stopped', false))).toBe('series');
		expect(live(over, series('stopped', false))).toBeNull();
		expect(live(run, series('none', false))).toBe('mimo_random');
	});

	it("opens its test's own screen to watch, and no other", () => {
		const { view } = viewOf('series');
		expect(view.choose('mimo_random')).toBe(true);
		expect(view.screen).toBe('mimo_random');
		expect(view.whyNot('random')).toBe('Opens when the Test Series run ends.');
		expect(view.showRun()).toBe(true);
		expect(view.screen).toBe('series');
	});
});
