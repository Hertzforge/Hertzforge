/**
 * The switch that shows agent controls: off until a person turns it on, kept, and never in the
 * way of an agent at work. With it off and the seat on, the screens are those of a station with
 * the seat off.
 */
import { render } from 'svelte/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { SessionState } from '$lib/protocol/types';
import ConfigureScreen from '$lib/acquire/ConfigureScreen.svelte';
import { AcquireState } from '$lib/acquire/store.svelte';
import AppVersion from '$lib/shell/AppVersion.svelte';
import { AGENT_HOLDS, PERSON_HOLDS, REQUEST, fakeControl, fakeHost } from './fixtures/seatData';
import { AgentSeatFeed } from './feed.svelte';
import { SEAT_OFF } from './seat';
import { AGENTS_KEY, agentsShown, agentsShownKept, isAgentsClick } from './shown.svelte';

function storage(held: Record<string, string> = {}) {
	return { held, getItem: (key: string) => held[key] ?? null, setItem: (key: string, value: string) => void (held[key] = value) };
}

const feedOf = (s: SessionState): AgentSeatFeed => {
	const feed = new AgentSeatFeed(fakeControl(), fakeHost());
	feed.onSession(s);
	return feed;
};

function configure(s: SessionState): string {
	const control = fakeControl();
	const acq = new AcquireState(control as never, { name: 'Shell on bench-pc', session: null, local: null, drafts: false });
	control.emit('session.changed', s as never);
	const tests = { configureFrom: 'chooser', type: () => undefined, takeFocus: () => false, fromConfigure() {} };
	return render(ConfigureScreen, { props: { app: { acquire: acq, tests } as never } }).body;
}

afterEach(() => agentsShown.set(false, null));

describe('the switch that shows agent controls', () => {
	it('is off until it is turned on, and kept', () => {
		const kept = storage();
		expect(agentsShownKept(kept)).toBe(false);
		agentsShown.set(true, kept);
		expect(kept.held[AGENTS_KEY]).toBe('true');
		expect(agentsShownKept(kept)).toBe(true);
		agentsShown.set(false, kept);
		expect(agentsShownKept(kept)).toBe(false);
	});

	it('is off with no storage, or one that refuses', () => {
		const refuses = { getItem: () => { throw new Error('refused'); }, setItem: () => { throw new Error('refused'); } };
		expect(agentsShownKept(null)).toBe(false);
		expect(agentsShownKept(refuses)).toBe(false);
		expect(() => agentsShown.set(true, refuses)).not.toThrow();
		expect(agentsShown.on).toBe(true);
	});

	it('takes both keys with the click, and nothing on screen says so', () => {
		expect(isAgentsClick({ altKey: true, shiftKey: true })).toBe(true);
		for (const [altKey, shiftKey] of [[true, false], [false, true], [false, false]]) expect(isAgentsClick({ altKey, shiftKey })).toBe(false);
		expect(render(AppVersion, { props: { specify: true, onspecify: vi.fn() } }).body).not.toMatch(/agent/i);
	});
});

describe('a station with the seat on', () => {
	const waiting = PERSON_HOLDS.requests?.length ? { ...PERSON_HOLDS, requests: [] } : PERSON_HOLDS;

	it('shows nothing of it while a person holds the seat, until the switch is on', () => {
		const feed = feedOf(waiting);
		expect(feed.seat.enabled).toBe(true);
		expect(feed.shownSeat).toEqual(SEAT_OFF);
		const off = configure(waiting);
		expect(off).not.toContain('data-agent');
		expect(off).not.toMatch(/agent/i);
		agentsShown.set(true, null);
		expect(feed.shownSeat).toEqual(feed.seat);
		expect(configure(waiting)).toContain('Agent Access');
	});

	it('shows its controls while an agent holds the seat or asks for an approval, switch off', () => {
		expect(feedOf(AGENT_HOLDS).shownSeat.enabled).toBe(true);
		expect(feedOf({ ...waiting, requests: [REQUEST] }).shownSeat.enabled).toBe(true);
	});
});
