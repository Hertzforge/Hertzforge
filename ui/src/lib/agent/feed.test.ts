/**
 * The agent seat's feed: who holds the seat, the requests and Gate 2, the activity pane's
 * entries from the seat's events and the agent's notes, and the person's seat verbs as sent.
 */
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import { AgentSeatFeed, SEAT_TOPICS, activityOf, checkLines, handOffLevels, handOffParams, holderOf } from './feed.svelte';
import { AGENT_HOLDS, PERSON_HOLDS, REQUEST, fakeControl, fakeHost } from './fixtures/seatData';

function feedOf() {
	const control = fakeControl();
	const host = fakeHost();
	let t = 1_000;
	const feed = new AgentSeatFeed(control, host, () => (t += 1000));
	return { control, host, feed };
}

describe('the seat holder', () => {
	it('is an agent with its level, scope and who handed it off, or a person with none', () => {
		expect(holderOf(AGENT_HOLDS.controller, AGENT_HOLDS)).toEqual({ kind: 'agent', name: 'Bench agent', present: true, level: 3, handedLevel: 3, scope: 'series', handedBy: 'Dana', stopOn: ['warning'], suspended: null });
		expect(holderOf(PERSON_HOLDS.controller, PERSON_HOLDS)).toMatchObject({ kind: 'person', name: 'Dana', level: null, scope: null });
		expect(holderOf(null, {})).toBeNull();
	});
});

describe('the hand-off', () => {
	it('offers levels up to the lower of the two ceilings', () => {
		expect(handOffLevels(3, null)).toEqual([0, 1, 2, 3]);
		expect(handOffLevels(2, null)).toEqual([0, 1, 2]);
		expect(handOffLevels(3, 1)).toEqual([0, 1]);
		expect(handOffLevels(0, 3)).toEqual([0]);
	});

	it('sends the choice, and says why it cannot', () => {
		expect(handOffParams(' Bench agent ', 2, 'series', ['warning', 'hold'], [0, 1, 2])).toEqual({ to: 'Bench agent', level: 2, scope: 'series', stop_on: ['warning', 'hold'] });
		expect(handOffParams('Bench agent', 1, 'run', [], [0, 1])).toEqual({ to: 'Bench agent', level: 1, scope: 'run' });
		expect(handOffParams('  ', 1, 'run', [], [0, 1])).toMatch(/Choose the agent client/);
		expect(handOffParams('Bench agent', 3, 'run', [], [0, 1, 2])).toMatch(/above what this station allows/);
	});
});

describe('a request run\'s pre-run checks', () => {
	it('lists protected changes, validation and warnings as warnings, information as such', () => {
		expect(checkLines(REQUEST.runs[0].checks)).toEqual([
			{ tone: 'warn', text: 'Changes protected settings: control.abort_db.' },
			{ tone: 'warn', text: '20 to 25 Hz within 1.5 dB of the abort band.' },
			{ tone: 'info', text: 'Predicted drive 0.46 V rms against a 1.0 V ceiling.' }
		]);
		expect(checkLines({ validation: { errors: [{ message: 'Bad band.' }], warnings: [{ message: 'Short run.' }] }, warnings: ['Odd level.'] })).toEqual([
			{ tone: 'warn', text: 'Bad band.' },
			{ tone: 'warn', text: 'Short run.' },
			{ tone: 'warn', text: 'Odd level.' }
		]);
		expect(checkLines(null)).toEqual([]);
	});
});

describe('the activity entries', () => {
	it('names each seat event in words', () => {
		expect(activityOf('seat.refused', { method: 'random.configure', reason: 'protected_setting', message: 'Changes an abort limit.', by: 'Bench agent (agent)', detail: {} })).toEqual({ kind: 'refused', by: 'Bench agent (agent)', text: 'random.configure: Changes an abort limit.' });
		expect(activityOf('seat.attention', { condition: 'hold', holder: 'Bench agent', handed_by: 'Dana', detail: {} })?.kind).toBe('attention');
		expect(activityOf('seat.request', { request: REQUEST, by: 'Bench agent' })?.text).toBe('Asks to start a random run: Run 4 of 9, X axis');
		expect(activityOf('seat.declined', { id: 'r1', by: 'Dana', reason: 'not today' })?.text).toBe('Request r1 declined: not today');
		expect(activityOf('seat.setup_ready', { ready: false, by: 'service', reason: 'the channel table changed' })?.text).toBe('Setup is not ready: the channel table changed');
		expect(activityOf('seat.approval_void', { ids: ['r1', 'r2'], reason: 'the agent\'s hand-off ended', by: 'Dana' })?.text).toBe('Approval void (r1, r2): the agent\'s hand-off ended.');
		expect(activityOf('seat.request', { by: 'x' })).toBeNull();
		expect(activityOf('random.state', {})).toBeNull();
	});
});

describe('the feed', () => {
	it('listens for every seat event', () => {
		const { control, feed } = feedOf();
		for (const t of SEAT_TOPICS) control.emit(t, t === 'seat.request' ? { request: REQUEST, by: 'Bench agent' } : t === 'seat.setting' ? { text: 'agent seat changed: on', enabled: true, site_ceiling: 2, clients: 1, problem: null, by: null } : { by: 'Dana', id: 'r1', ids: ['r1'], ready: true, method: 'm', message: 'x', condition: 'warning', holder: 'a', question: 'q', text: 't', module: 'random', left: 0, reason: 'r' });
		expect(feed.activity.map((e) => e.kind)).toEqual(['refused', 'attention', 'request', 'approved', 'declined', 'question', 'answer', 'setup', 'started', 'void', 'setting']);
		expect(feed.setting).toEqual({ enabled: true, siteCeiling: 2, clients: 1, problem: null });
	});

	it('follows the session: the holder, the requests, Gate 2, and a hand-off and take-back in the pane', () => {
		const { feed } = feedOf();
		feed.onSession(PERSON_HOLDS);
		expect(feed.holder?.kind).toBe('person');
		expect(feed.agentHolds).toBe(false);
		feed.onSession({ ...AGENT_HOLDS, requests: [REQUEST], setup_ready: false });
		expect(feed.agentHolds).toBe(true);
		expect(feed.pending.map((r) => r.id)).toEqual(['r1']);
		expect(feed.setupReady).toBe(false);
		feed.onSession(PERSON_HOLDS);
		expect(feed.requests).toEqual([]);
		expect(feed.activity.map((e) => [e.kind, e.text])).toEqual([
			['seat', 'Handed to Bench agent at Level 3, Run with confirmation, a series.'],
			['seat', 'Dana holds the seat again.']
		]);
	});

	it('keeps the requests between session messages from the events', () => {
		const { control, feed } = feedOf();
		feed.onSession(AGENT_HOLDS);
		control.emit('seat.request', { request: REQUEST, by: 'Bench agent' });
		control.emit('seat.why', { id: 'r1', by: 'Dana', question: 'Why X next?' });
		control.emit('seat.answer', { id: 'r1', by: 'Bench agent', text: 'It is next in the plan.' });
		expect(feed.requests[0].questions).toEqual([{ by: 'Dana', question: 'Why X next?', answer: 'It is next in the plan.' }]);
		control.emit('seat.setup_ready', { ready: true, by: 'Dana', reason: null });
		expect(feed.setupReady).toBe(true);
		control.emit('seat.approved', { id: 'r1', by: 'Dana', request: { ...REQUEST, state: 'approved', approved_by: 'Dana' } });
		expect(feed.pending).toEqual([]);
		expect(feed.requests[0].approved_by).toBe('Dana');
		control.emit('seat.approval_void', { ids: ['r1'], reason: 'the station changed', by: 'Dana' });
		expect(feed.requests).toEqual([]);
	});

	it('takes an agent\'s notes from the run log and leaves every other kind to it', () => {
		const { feed } = feedOf();
		feed.onLog([
			{ at_unix: 100, kind: 'note', text: 'operator note' },
			{ at_unix: 101, kind: 'agent_note', text: '56 Hz line +2.1 dB, rising. Watching.' }
		]);
		expect(feed.activity).toEqual([{ seq: 0, at: 101_000, kind: 'note', by: null, text: '56 Hz line +2.1 dB, rising. Watching.' }]);
	});

	it('sends the person\'s seat verbs', async () => {
		const { control, host, feed } = feedOf();
		control.answers['seat.take_back'] = { role: 'controller', lease: 'L1', resumed: false, heartbeat_s: 2, timeout_s: 30 };
		control.answers['seat.hand_off'] = AGENT_HOLDS;
		expect(await feed.handOff({ to: 'Bench agent', level: 2, scope: 'run', stop_on: ['hold'] })).toBe(true);
		expect(host.sessions).toEqual([AGENT_HOLDS]);
		expect(await feed.takeBack()).toBe(true);
		expect(host.claims).toEqual([control.answers['seat.take_back']]);
		await feed.approve('r1');
		await feed.decline('r1', '  ');
		await feed.decline('r1', 'wrong fixture');
		await feed.why('r1', ' Why X? ');
		await feed.markSetupReady(true);
		expect(control.sent).toEqual([
			{ method: 'seat.hand_off', params: { to: 'Bench agent', level: 2, scope: 'run', stop_on: ['hold'] } },
			{ method: 'seat.take_back', params: { name: 'Shell on bench-pc' } },
			{ method: 'seat.approve', params: { id: 'r1' } },
			{ method: 'seat.decline', params: { id: 'r1' } },
			{ method: 'seat.decline', params: { id: 'r1', reason: 'wrong fixture' } },
			{ method: 'seat.why', params: { id: 'r1', question: 'Why X?' } },
			{ method: 'seat.setup_ready', params: { ready: true } }
		]);
	});

	it('keeps a refusal in words, and adopts nothing', async () => {
		const { control, host, feed } = feedOf();
		control.refuse['seat.approve'] = new RequestError('refused' as never, 'Setup is not ready.', 'seat.approve', 'setup_not_ready' as never);
		expect(await feed.approve('r1')).toBe(false);
		expect(feed.refusal?.verb).toBe('Approve');
		expect(feed.refusal?.message).toBe('Setup is not ready.');
		control.refuse['seat.take_back'] = new Error('closed');
		expect(await feed.takeBack()).toBe(false);
		expect(host.claims).toEqual([]);
		expect(feed.busy).toBeNull();
	});
});
