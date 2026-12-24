/**
 * With the agent seat off, or no seat setting on the station (the member absent), the shell is
 * today's: the run screens' header and run bar render as they do with no agent seat at all, the
 * Acquire workspace puts no pane beside a test type, Configure shows no agent access, the
 * technician's route shows only the way to the shell, and no agent element renders anywhere.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { SessionState } from '$lib/protocol/types';
import ScreenHeader from '$lib/acquire/screen/ScreenHeader.svelte';
import RunStatus from '$lib/acquire/RunStatus.svelte';
import Acquire from '$lib/workspaces/Acquire.svelte';
import ConfigureScreen from '$lib/acquire/ConfigureScreen.svelte';
import TechnicianPage from '$lib/shell/TechnicianPage.svelte';
import { AcquireState } from '$lib/acquire/store.svelte';
import { AGENT_SEAT_FEED_KEY } from './context';
import { AgentSeatFeed } from './feed.svelte';
import { AGENT_HOLDS, PERSON_HOLDS, REQUEST, fakeControl, fakeHost } from './fixtures/seatData';

/** The session as each kind of station sends it: no setting file, the seat off, the seat on. */
const NO_SETTING = (s: SessionState): SessionState => {
	const { agent_seat: _, ...rest } = s;
	return rest;
};
const OFF = (s: SessionState): SessionState => ({ ...s, agent_seat: { enabled: false, ceiling: 0 } });

function feedOf(s: SessionState): AgentSeatFeed {
	const control = fakeControl();
	const feed = new AgentSeatFeed(control, fakeHost());
	feed.onSession({ ...s, requests: [REQUEST], setup_ready: false });
	control.emit('seat.refused', { method: 'random.arm', reason: 'not_approved', message: 'No approval.', by: 'Bench agent (agent)', detail: {} });
	return feed;
}

/** A run screen's host as the header and run bar read it: a person holds control, no run. */
const host = {
	run: null,
	frame: null,
	actions: {},
	primary: null,
	orphanDeadline: null,
	isLive: false,
	session: null,
	connected: true,
	isController: true,
	busy: null,
	source: null,
	elapsed: null,
	release: () => {},
	claim: () => {}
};

/** What a screen shows: the rendered markup without Svelte's hydration markers. */
const shown = (html: string) => html.replace(/<!--[^]*?-->/g, '');
const header = (context?: Map<unknown, unknown>) => shown(render(ScreenHeader, { props: { acq: host as never, name: 'Random', abortKeys: 'Cmd .' }, ...(context ? { context } : {}) }).body);
const status = (context?: Map<unknown, unknown>) => shown(render(RunStatus, { props: { acq: host as never }, ...(context ? { context } : {}) }).body);
const given = (feed: AgentSeatFeed) => new Map<unknown, unknown>([[AGENT_SEAT_FEED_KEY, feed]]);

/** The Acquire workspace on a test type's screen, with its stores reduced to what it reads. */
function acquire(feed: AgentSeatFeed): string {
	const idle = { isLive: false };
	const app = new Proxy(
		{ tests: { deciding: true, screen: 'random' }, acquire: { ...idle, run: null, agent: feed, agentSeat: feed.seat, connected: true } },
		{ get: (t, k) => (k in t ? t[k as keyof typeof t] : idle) }
	);
	return shown(render(Acquire, { props: { app: app as never } }).body);
}

/** A real Acquire store, fed the session as the service sends it. */
function acquireStore(s: SessionState): AcquireState {
	const control = fakeControl();
	const acq = new AcquireState(control as never, { name: 'Shell on bench-pc', session: null, local: null, drafts: false });
	control.emit('session.changed', { ...s, requests: [REQUEST], setup_ready: false } as never);
	return acq;
}

/** Configure, as the shell shows it from the chooser. */
function configure(s: SessionState): string {
	const acq = acquireStore(s);
	const tests = { configureFrom: 'chooser', type: () => undefined, takeFocus: () => false, fromConfigure() {} };
	return shown(render(ConfigureScreen, { props: { app: { acquire: acq, tests } as never } }).body);
}

/** The technician's route, with the shell's state reduced to what it reads. */
function technician(s: SessionState): string {
	const acq = acquireStore(s);
	const idle = { actions: { abort: { enabled: false } }, isLive: false, abort() {} };
	const app = { acquire: acq, tests: { live: null, type: () => undefined }, config: { theme: 'dark' }, start() {} } as Record<string, unknown>;
	for (const k of ['mimo', 'shock', 'srs', 'sine', 'mixed', 'twr', 'explorer', 'recorder', 'mimoShock', 'mimoSine', 'mimoMixed', 'mimoTwr', 'modalTest', 'playback', 'modelFinder']) app[k] = idle;
	return shown(render(TechnicianPage, { props: { app: app as never } }).body);
}

describe('the shell with the agent seat off', () => {
	for (const [name, session] of [
		['a person holds the seat', PERSON_HOLDS],
		['an agent holds the seat', AGENT_HOLDS]
	] as const) {
		it(`renders today's header and run bar while ${name}`, () => {
			const today = [header(), status()];
			expect(today.join('')).not.toContain('data-agent');
			for (const s of [NO_SETTING(session), OFF(session)]) {
				const feed = feedOf(s);
				expect([header(given(feed)), status(given(feed))]).toEqual(today);
			}
		});

		it(`shows Configure without agent access while ${name}`, () => {
			const off = configure(OFF(session));
			expect(configure(NO_SETTING(session))).toBe(off);
			expect(off).not.toContain('data-agent');
			expect(off).not.toMatch(/agent seat|Agent Access/i);
		});

		it(`shows the technician's route with no agent control while ${name}`, () => {
			const off = technician(OFF(session));
			expect(technician(NO_SETTING(session))).toBe(off);
			expect(off).not.toContain('data-agent');
			expect(off).not.toMatch(/<button|<input/);
			expect(off.trim()).toMatch(/^<p class="off[^"]*">(There is nothing to show here on this station|Waiting for the control service)\. <a href="\/">Open Hertzforge<\/a><\/p>$/);
		});

		it(`puts no pane beside a test type's screen while ${name}`, () => {
			const off = acquire(feedOf(OFF(session)));
			expect(acquire(feedOf(NO_SETTING(session)))).toBe(off);
			expect(off).not.toContain('data-agent');
			expect(off).not.toContain('agent-pane');
			expect(off.trim()).toMatch(/^<p class="waiting[^"]*" role="status" data-testid="acquire-waiting">Waiting for the control service<\/p>$/);
		});
	}

	it('the same screens show the agent controls once the seat is on', () => {
		const on = feedOf(AGENT_HOLDS);
		expect(header(given(on))).toContain('data-agent="seat-chip"');
		expect(header(given(on))).toContain('data-agent="take-back"');
		expect(status(given(on))).toContain('data-agent="seat-chip"');
		const pane = acquire(on);
		// The pane comes beside the screen, after it: the screen itself is the same markup, in the
		// same place, so the seat going on or off does not mount it anew.
		expect(pane.startsWith(acquire(feedOf(OFF(AGENT_HOLDS))))).toBe(true);
		expect(pane).toMatch(/<\/p>\s*<aside class="pane agent-pane/);
		expect(pane).toContain('data-agent="activity"');
		expect(pane).toContain('data-agent="approval"');
		expect(configure(AGENT_HOLDS)).toContain('data-agent="access"');
		const tech = technician(AGENT_HOLDS);
		expect(tech).toContain('data-agent="technician"');
		expect(tech).toContain('data-agent="setup-ready"');
		expect(tech).not.toContain('There is nothing to show here');
	});
});
