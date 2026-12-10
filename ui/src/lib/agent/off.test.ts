/**
 * With the agent seat off, or no seat setting on the station (the member absent), the shell is
 * today's: the run screens' header and run bar render as they do with no agent seat at all, the
 * Acquire workspace puts no pane beside a test type, and no agent element renders anywhere.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { SessionState } from '$lib/protocol/types';
import ScreenHeader from '$lib/acquire/screen/ScreenHeader.svelte';
import RunStatus from '$lib/acquire/RunStatus.svelte';
import Acquire from '$lib/workspaces/Acquire.svelte';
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

		it(`puts no pane beside a test type's screen while ${name}`, () => {
			const off = acquire(feedOf(OFF(session)));
			expect(acquire(feedOf(NO_SETTING(session)))).toBe(off);
			expect(off).not.toContain('data-agent');
			expect(off).not.toContain('agent-split');
			expect(off.trim()).toMatch(/^<p class="waiting[^"]*" role="status" data-testid="acquire-waiting">Waiting for the control service<\/p>$/);
		});
	}

	it('the same screens show the agent controls once the seat is on', () => {
		const on = feedOf(AGENT_HOLDS);
		expect(header(given(on))).toContain('data-agent="seat-chip"');
		expect(header(given(on))).toContain('data-agent="take-back"');
		expect(status(given(on))).toContain('data-agent="seat-chip"');
		const pane = acquire(on);
		expect(pane).toContain('data-agent="activity"');
		expect(pane).toContain('data-agent="approval"');
	});
});
