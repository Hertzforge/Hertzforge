/**
 * The agent seat's feed: who holds the seat, the requests and Gate 2, the activity pane's
 * entries from the seat's events and the agent's notes, and the person's seat verbs as sent.
 */
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import { AgentSeatFeed, SEAT_TOPICS, activityOf, checkLines, handOffLevels, handOffParams, holderOf } from './feed.svelte';
import { AGENT_HOLDS, PERSON_HOLDS, REQUEST, fakeControl, fakeHost } from './fixtures/seatData';
import { checksOf, goldenResult, mimoSetupExceeded } from './fixtures/golden';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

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
	const NOT_EVALUATED = 'not evaluated yet. The drive this test needs is predicted after system identification, before the loop engages.';

	it('shows MIMO Random\'s drive feasibility from its setup answer, each channel\'s verdict a warning unless it passes', () => {
		expect(checkLines(checksOf(goldenResult('response_mimo_random_setup.json')))).toEqual([
			{ tone: 'warn', text: `Drive channel 3: ${NOT_EVALUATED}` },
			{ tone: 'warn', text: `Drive channel 4: ${NOT_EVALUATED}` }
		]);
		expect(checkLines(REQUEST.runs[0].checks)).toEqual([
			{ tone: 'warn', text: 'Drive channel 3: over its ceiling (2.6 V rms predicted, 2 V rms ceiling). The predicted drive is above the channel ceiling.' },
			{ tone: 'warn', text: `Drive channel 4: ${NOT_EVALUATED}` }
		]);
		const passing = mimoSetupExceeded();
		const v = passing.validation as { feasibility: Record<string, unknown>[]; law: Record<string, unknown> };
		v.feasibility = v.feasibility.map((f) => ({ ...f, verdict: 'pass', predicted_vrms: 0.8, message: 'Within the ceiling.' }));
		v.law = { ...v.law, admitted: false };
		expect(checkLines(checksOf(passing))).toEqual([
			{ tone: 'info', text: 'Drive channel 3: within its ceiling. Within the ceiling.' },
			{ tone: 'info', text: 'Drive channel 4: within its ceiling. Within the ceiling.' },
			{ tone: 'warn', text: 'Control law pseudo-inverse, closed loop is not admitted.' }
		]);
	});

	it('shows a setup that did not validate with its errors', () => {
		const detail = (JSON.parse(readFileSync(fileURLToPath(new URL('../../../../schema/golden/response_error_setup_invalid.json', import.meta.url)), 'utf8')) as { error: { detail: Record<string, unknown> } }).error.detail;
		const lines = checkLines({ validation: detail });
		expect(lines[0]).toEqual({ tone: 'warn', text: 'The setup did not validate.' });
		expect(lines).toContainEqual({ tone: 'warn', text: 'Error: Channel 9 is not an enabled control row of the channel table; set its role to control, or remove it from the setup.' });
		expect(lines.every((l) => l.tone === 'warn')).toBe(true);
	});

	it('lists each family\'s warnings, and a carried setup\'s protected changes', () => {
		const mixed = checkLines(checksOf(goldenResult('response_mixed_configure.json')));
		expect(mixed).toHaveLength(2);
		for (const l of mixed) expect(l).toEqual({ tone: 'warn', text: expect.stringMatching(/^sweep rate .* oct\/min against tracking bandwidth/) });
		expect(checkLines(checksOf(goldenResult('response_recorder_configure.json')))).toEqual([{ tone: 'warn', text: 'Row 5 is a drive row; a Recorder run does not open or record it.' }]);
		expect(checkLines(checksOf(goldenResult('response_random_configure.json')))).toEqual([]);
		// the values, old and new, take the place of the names alone
		expect(checkLines({ protected_values: [{ field: 'profile.abort_db', before: [6, 6], after: [7, 7] }, { field: 'control.drive_ceiling_vrms', before: null, after: 20 }], protected_changes: ['profile.abort_db', 'control.drive_ceiling_vrms'] })).toEqual([
			{ tone: 'warn', text: 'Changes profile.abort_db: 6, 6 to 7, 7.' },
			{ tone: 'warn', text: 'Changes control.drive_ceiling_vrms: not set to 20.' }
		]);
		expect(checkLines({ protected_changes: ['channels[0].role', 'control.abort_db'] })).toEqual([{ tone: 'warn', text: 'Changes protected settings: channels[0].role, control.abort_db.' }]);
		expect(checkLines({ checks: [{ code: 'drive_headroom', severity: 'warning', message: 'Little drive headroom.', values: {} }, { code: 'none_apply', severity: 'info', message: 'No other check applies.', values: {} }] })).toEqual([
			{ tone: 'warn', text: 'Little drive headroom.' },
			{ tone: 'info', text: 'No other check applies.' }
		]);
		expect(checkLines(null)).toEqual([]);
	});

	it('shows anything it cannot read as a warning, never drops it', () => {
		const odd = mimoSetupExceeded();
		const v = odd.validation as Record<string, unknown> & { feasibility: unknown[] };
		v.feasibility = [{ channel: 3, ceiling_vrms: 2 }, { channel: 4, verdict: 'marginal', message: 'New verdict.' }];
		v.novel = { x: 1 };
		const lines = checkLines({ ...checksOf(odd), warnings: [42, { reason: 'x' }], future: 'y', checks: 5 });
		expect(lines.every((l) => l.tone === 'warn')).toBe(true);
		expect(lines.map((l) => l.text)).toEqual([
			'Drive feasibility: A check the screen cannot read: {"channel":3,"ceiling_vrms":2}',
			'Drive channel 4: verdict "marginal". New verdict.',
			'A validation member the screen does not know (novel): {"x":1}',
			'A check the screen cannot read: 42',
			'A check the screen cannot read: {"reason":"x"}',
			'A check the screen does not know (future): "y"',
			'Pre-run checks the screen cannot read: 5'
		]);
		expect(checkLines('odd')).toEqual([{ tone: 'warn', text: 'Checks the screen cannot read: "odd"' }]);
	});
});

describe('the activity entries', () => {
	it('names each seat event in words', () => {
		expect(activityOf('seat.refused', { method: 'random.configure', reason: 'protected_setting', message: 'Changes an abort limit.', by: 'Bench agent (agent)', detail: {} })).toEqual({ kind: 'refused', by: 'Bench agent (agent)', text: 'random.configure: Changes an abort limit.' });
		expect(activityOf('seat.attention', { condition: 'hold', holder: 'Bench agent', handed_by: 'Dana', detail: {} })?.kind).toBe('attention');
		expect(activityOf('seat.request', { request: REQUEST, by: 'Bench agent' })?.text).toBe('Asks to start a MIMO Random run: Run 4 of 9, X axis');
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
		feed.onSession({ ...AGENT_HOLDS, requests: [REQUEST], setup_ready: false });
		expect(feed.holder?.kind).toBe('agent');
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

	it('takes the seat back while another verb is still in flight', async () => {
		const { control, host, feed } = feedOf();
		control.answers['seat.take_back'] = { role: 'controller', lease: 'L1', resumed: false, heartbeat_s: 2, timeout_s: 30 };
		let answer!: () => void;
		const request = control.request.bind(control);
		control.request = (async (method: string, params?: Record<string, unknown>) => {
			if (method === 'seat.approve') await new Promise<void>((r) => (answer = r));
			return request(method, params);
		}) as typeof control.request;
		const approving = feed.approve('r1');
		expect(feed.busy).toBe('Approve');
		expect(feed.takingBack).toBe(false);
		const taking = feed.takeBack();
		expect(feed.takingBack).toBe(true);
		expect(await taking).toBe(true);
		expect(host.claims).toHaveLength(1);
		expect(feed.takingBack).toBe(false);
		expect(feed.busy).toBe('Approve');
		answer();
		expect(await approving).toBe(true);
		expect(feed.busy).toBeNull();
	});

	it('marks a run of a request used at once, and drops a request with none left', () => {
		const { control, feed } = feedOf();
		const series = { ...REQUEST, id: 'r2', kind: 'series' as const, state: 'approved' as const, runs: [REQUEST.runs[0], { ...REQUEST.runs[0], digest: 'cd'.padEnd(64, '0') }] };
		feed.onSession({ ...AGENT_HOLDS, requests: [REQUEST, series] });
		control.emit('seat.approval_used', { id: 'r2', run: 0, left: 1, module: 'mimo_random', digest: series.runs[0].digest, method: 'mimo_random.start', by: 'Bench agent' });
		expect(feed.requests.find((r) => r.id === 'r2')?.runs.map((r) => r.used)).toEqual([true, false]);
		expect(feed.approvalInForce).toEqual({ id: 'r2', module: 'mimo_random' });
		control.emit('seat.approval_used', { id: 'r2', run: 1, left: 0, module: 'mimo_random', digest: series.runs[1].digest, method: 'mimo_random.start', by: 'Bench agent' });
		expect(feed.requests.map((r) => r.id)).toEqual(['r1']);
	});

	it('reads the agent clients, connected first, and lists none when the service cannot say', async () => {
		const { control, feed } = feedOf();
		expect(feed.clients).toBeNull();
		control.answers['seat.clients'] = { enabled: true, site_ceiling: 2, listen: null, clients: [{ name: 'Away', ceiling: 2, connected: false }, { name: 'Bench agent', ceiling: 1, connected: true }], walk_away: false, notify: [] };
		await feed.readClients();
		expect(feed.clients).toEqual([{ name: 'Bench agent', ceiling: 1, connected: true }, { name: 'Away', ceiling: 2, connected: false }]);
		control.refuse['seat.clients'] = new RequestError('bad_request' as never, 'Unknown method.', 'seat.clients', null as never);
		await feed.readClients();
		expect(feed.clients).toBeNull();
		// The read is the screen's own: it is no refusal of the person's, and holds up no button.
		expect(feed.refusal).toBeNull();
		expect(feed.busy).toBeNull();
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
