/**
 * The agent screens, rendered: the seat chip (shape and words), Take Back, the activity pane,
 * the hand-off dialog, the approval prompt, the admin page and the technician's view. Each
 * renders nothing while the seat is off or the service does not say.
 */
import { render } from 'svelte/server';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { ChannelRow } from '$lib/protocol/types';
import ActivityPane from './ActivityPane.svelte';
import AgentAccess from './AgentAccess.svelte';
import ApprovalPrompt from './ApprovalPrompt.svelte';
import HandOffDialog from './HandOffDialog.svelte';
import SeatChip from './SeatChip.svelte';
import SeatControls from './SeatControls.svelte';
import TakeBack from './TakeBack.svelte';
import TechnicianView from './TechnicianView.svelte';
import { AGENT_SEAT_FEED_KEY } from './context';
import { AgentSeatFeed, holderOf } from './feed.svelte';
import { SEAT_OFF } from './seat';
import { agentsShown } from './shown.svelte';
import { checklistOf } from './technician';
import { AGENT_HOLDS, ON, PERSON_HOLDS, REQUEST, fakeControl, fakeHost } from './fixtures/seatData';

const OFF_STATES = [SEAT_OFF, { enabled: false, ceiling: 3 }, null, undefined];
const agent = holderOf(AGENT_HOLDS.controller, AGENT_HOLDS);
const person = holderOf(PERSON_HOLDS.controller, PERSON_HOLDS);
const noop = () => {};

// Agent controls turned on at this screen; `shown.test.ts` has them off.
beforeAll(() => agentsShown.set(true, null));
afterAll(() => agentsShown.set(false, null));

/** The page's text without tags and Svelte's markers, spaces collapsed. */
function text(html: string): string {
	return html.replace(/<!--[^]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
}

function body(component: never, props: Record<string, unknown>, context?: Map<unknown, unknown>): string {
	return render(component, { props: props as never, ...(context ? { context } : {}) }).body;
}

function feedOf(session = AGENT_HOLDS) {
	const feed = new AgentSeatFeed(fakeControl(), fakeHost());
	feed.onSession(session);
	return feed;
}

describe('the seat chip', () => {
	it('shows an agent by a dashed edge, a diamond and words: who, level, scope, who handed it off', () => {
		const html = body(SeatChip as never, { seat: ON, holder: agent });
		expect(html).toMatch(/class="chip[^"]*\bagent\b/);
		expect(html).toContain('data-holder="agent"');
		expect(html).toContain('M6 0.8L11.2 6 6 11.2 0.8 6z');
		expect(text(html)).toContain('Agent: Bench agent Level 3, Run with confirmation · a series · handed off by Dana');
	});

	it('shows a person by a solid edge, a dot and words', () => {
		const html = body(SeatChip as never, { seat: ON, holder: person });
		expect(html).toMatch(/class="chip[^"]*\bperson\b/);
		expect(html).not.toMatch(/class="chip[^"]*\bagent\b/);
		expect(html).toContain('<circle cx="6" cy="6" r="4" fill="currentColor"');
		expect(text(html)).toContain('Person: Dana Holds the seat');
	});

	it('says in words when the agent waits for a person', () => {
		const waiting = holderOf(AGENT_HOLDS.controller, { ...AGENT_HOLDS, suspended: 'hold' });
		expect(text(body(SeatChip as never, { seat: ON, holder: waiting }))).toContain('Waiting for a person: review hold');
	});

	it('renders nothing with the seat off', () => {
		for (const seat of OFF_STATES) expect(body(SeatChip as never, { seat, holder: agent })).not.toContain('data-agent');
	});
});

describe('Take Back', () => {
	it('is there while an agent holds the seat, and not while a person does', () => {
		const props = { seat: ON, connected: true, busy: false, ontakeback: noop };
		expect(text(body(TakeBack as never, { ...props, holder: agent }))).toBe('Take Back');
		expect(body(TakeBack as never, { ...props, holder: person })).not.toContain('data-agent');
		expect(body(TakeBack as never, { ...props, holder: null })).not.toContain('data-agent');
	});

	it('renders nothing with the seat off', () => {
		for (const seat of OFF_STATES) expect(body(TakeBack as never, { seat, holder: agent, connected: true, busy: false, ontakeback: noop })).not.toContain('data-agent');
	});
});

describe('the seat controls in a run screen header', () => {
	const ctx = (feed: AgentSeatFeed) => new Map<unknown, unknown>([[AGENT_SEAT_FEED_KEY, feed]]);

	it('show the chip and Take Back while an agent holds the seat', () => {
		const html = body(SeatControls as never, { connected: true }, ctx(feedOf()));
		expect(html).toContain('data-agent="seat-chip"');
		expect(html).toContain('data-agent="take-back"');
		expect(html).not.toContain('data-agent="hand-off-open"');
	});

	it('keep Take Back usable while another seat verb is in flight, and hold it only while it is itself sent', () => {
		const feed = feedOf();
		feed.busy = 'Approve';
		expect(body(SeatControls as never, { connected: true }, ctx(feed))).toMatch(/<button[^>]*data-agent="take-back"(?![^>]*disabled)/);
		feed.takingBack = true;
		expect(body(SeatControls as never, { connected: true }, ctx(feed))).toMatch(/<button[^>]*data-agent="take-back"[^>]*disabled/);
	});

	it('sit in one slot of fixed width, whoever holds the seat, so Abort beside them never moves', () => {
		for (const s of [AGENT_HOLDS, PERSON_HOLDS]) expect(body(SeatControls as never, { connected: true, live: true }, ctx(feedOf(s)))).toMatch(/<span class="seatctl[^"]*" data-agent="seat-controls">/);
	});

	it('offer Hand Off to the person who holds the seat', () => {
		const html = body(SeatControls as never, { connected: true }, ctx(feedOf(PERSON_HOLDS)));
		expect(html).toContain('data-agent="hand-off-open"');
		expect(html).not.toContain('data-agent="take-back"');
	});

	it('render nothing with no feed given, or the seat off or not said', () => {
		expect(body(SeatControls as never, { connected: true })).not.toContain('data-agent');
		for (const agent_seat of [{ enabled: false, ceiling: 0 }, undefined]) {
			expect(body(SeatControls as never, { connected: true }, ctx(feedOf({ ...AGENT_HOLDS, agent_seat })))).not.toContain('data-agent');
		}
	});
});

describe('the activity pane', () => {
	it('lists the agent\'s requests, then the seat\'s events by kind in words', () => {
		const control = fakeControl();
		const feed = new AgentSeatFeed(control, fakeHost(), () => new Date(2026, 11, 9, 15, 8, 29).getTime());
		feed.onSession(AGENT_HOLDS);
		control.emit('seat.request', { request: REQUEST, by: 'Bench agent' });
		control.emit('seat.refused', { method: 'random.configure', reason: 'protected_setting', message: 'Changes an abort limit.', by: 'Bench agent (agent)', detail: {} });
		feed.onLog([{ at_unix: new Date(2026, 11, 9, 15, 12, 10).getTime() / 1000, kind: 'agent_note', text: '56 Hz line +2.1 dB, rising.' }]);
		const html = body(ActivityPane as never, { feed, connected: true });
		expect(html).toContain('data-agent="approval"');
		const t = text(html);
		expect(t).toContain('15:08:29 Seat Dana Handed to Bench agent at Level 3, Run with confirmation, a series.');
		expect(t).toContain('15:08:29 Refused Bench agent (agent) random.configure: Changes an abort limit.');
		expect(t).toContain('15:12:10 Note 56 Hz line +2.1 dB, rising.');
		// the newest at the top
		const at = ['15:12:10 Note', '15:08:29 Refused', '15:08:29 Seat'].map((w) => t.indexOf(w));
		expect(at).toEqual([...at].sort((a, b) => a - b));
	});

	it('renders nothing with the seat off', () => {
		for (const agent_seat of [{ enabled: false, ceiling: 0 }, undefined]) {
			expect(body(ActivityPane as never, { feed: feedOf({ ...AGENT_HOLDS, agent_seat }), connected: true })).not.toContain('data-agent');
		}
	});
});

describe('the hand-off dialog', () => {
	const props = { open: true, clients: null, busy: false, refusal: null, onsend: async () => true };

	it('offers the levels up to the site\'s ceiling, the three scopes and the stop conditions', () => {
		const t = text(body(HandOffDialog as never, { ...props, seat: { enabled: true, ceiling: 2 } }));
		expect(t).toContain('Observe');
		expect(t).toContain('Prepare');
		expect(t).not.toContain('Run with confirmation');
		expect(t).toContain('Levels above 2 are not allowed at this station.');
		for (const w of ['This run', 'A series', 'Until taken back', 'On any warning in the pre-run checks', 'At every review hold', 'The agent cannot, at any level']) expect(t).toContain(w);
	});

	it('names a listed client with its own ceiling, and holds the levels to it', () => {
		const html = body(HandOffDialog as never, { ...props, seat: ON, clients: [{ name: 'Bench agent', ceiling: 1, connected: true }] });
		expect(html).toContain('<option value="Bench agent"');
		expect(text(html)).toContain('Bench agent (up to level 1)');
	});

	it('lists an installed agent that is not connected, and cannot choose it', () => {
		const html = body(HandOffDialog as never, { ...props, seat: ON, clients: [{ name: 'Bench agent', ceiling: 1, connected: true }, { name: 'Night agent', ceiling: 2, connected: false }] });
		expect(html).toMatch(/<option value="Night agent"[^>]*disabled/);
		expect(html).not.toMatch(/<option value="Bench agent"[^>]*disabled/);
		expect(text(html)).toContain('Night agent (not connected)');
	});

	it('says when none is connected or installed, and takes a typed name only from a service that lists none', () => {
		const none = body(HandOffDialog as never, { ...props, seat: ON, clients: [{ name: 'Night agent', ceiling: 2, connected: false }] });
		expect(text(none)).toContain('No agent is connected');
		expect(text(none)).toContain('Night agent: installed, not connected.');
		expect(none).not.toContain('type="text"');
		expect(text(body(HandOffDialog as never, { ...props, seat: ON, clients: [] }))).toContain('No agent client is installed on this station.');
		expect(body(HandOffDialog as never, { ...props, seat: ON, clients: null })).toContain('type="text"');
	});

	it('lays a scrim over the screen only with no run live, so Abort takes the first click during a run', () => {
		expect(body(HandOffDialog as never, { ...props, seat: ON })).toContain('data-agent="hand-off-scrim"');
		const live = body(HandOffDialog as never, { ...props, seat: ON, modal: false });
		expect(live).toContain('data-agent="hand-off"');
		expect(live).not.toContain('hand-off-scrim');
		expect(live).toContain('aria-modal="false"');
	});

	it('renders nothing closed, or with the seat off', () => {
		expect(body(HandOffDialog as never, { ...props, open: false, seat: ON })).not.toContain('data-agent');
		for (const seat of OFF_STATES) expect(body(HandOffDialog as never, { ...props, seat })).not.toContain('data-agent');
	});
});

describe('the approval prompt', () => {
	const props = { seat: ON, request: REQUEST, connected: true, busy: false, refusal: null, onapprove: noop, ondecline: noop, onwhy: noop, onsetupready: noop };

	it('shows the request, its setup digest and its pre-run checks with their verdicts in words', () => {
		const html = body(ApprovalPrompt as never, { ...props, setupReady: true });
		const t = text(html);
		expect(t).toContain('Bench agent asks to start a MIMO Random run');
		expect(t).toContain('“Run 4 of 9, X axis”');
		expect(html).toContain(`Setup digest (SHA-256): ${REQUEST.runs[0].digest}`);
		expect(t).toContain('Setup ab12cd34ef56');
		expect(t).toContain('Warning Drive channel 3: over its ceiling (2.6 V rms predicted, 2 V rms ceiling).');
		expect(t).toContain('Warning Drive channel 4: not evaluated yet.');
		expect(t).toContain('Setup is ready.');
		expect(html).toMatch(/<button[^>]*data-agent="approve"(?![^>]*disabled)/);
		expect(t).toContain('Decline');
		expect(t).toContain('Ask Why');
	});

	it('waits for Gate 2: Approve is held, with why, and Setup Is Ready is offered', () => {
		const html = body(ApprovalPrompt as never, { ...props, setupReady: false });
		expect(html).toMatch(/<button[^>]*data-agent="approve"[^>]*disabled/);
		const t = text(html);
		expect(t).toContain('Approval waits until a person says the setup is ready.');
		expect(t).toContain('Setup Is Ready');
	});

	const TABLE = {
		revision: 4, digest: 'cd'.repeat(32), rows: 5, warnings: [], applied: null,
		changes: [
			{ channel: 1, description: 'Top plate', change: 'changed' as const, fields: [
				{ field: 'description', before: 'Top', after: 'Top plate', protected: false },
				{ field: 'sensitivity_mv_per_eu', before: 100, after: 101.3, protected: true },
				{ field: 'abort', before: { accel_g: null }, after: { accel_g: 45 }, protected: true }
			] }
		]
	};

	it('shows a channel table to verify, old against new, and needs no Gate 2 for it alone', () => {
		const html = body(ApprovalPrompt as never, { ...props, setupReady: false, request: { ...REQUEST, kind: 'table', runs: [], table: TABLE } });
		const t = text(html);
		expect(t).toContain('Bench agent asks you to verify a channel table');
		expect(t).toContain('Channel table: 1 of 5 rows changed');
		expect(t).toContain('Channel 1, Top plate');
		expect(t).toContain('Sensitivity (mV per unit) 100 101.3');
		expect(t).toContain('Abort limits none acceleration 45 g');
		// what scales and bounds a reading comes before its words
		expect(t.indexOf('Sensitivity')).toBeLessThan(t.indexOf('Description'));
		expect(t).toContain('Verify Table');
		expect(t).not.toContain('Setup is not ready');
		expect(html).toMatch(/<button[^>]*data-agent="approve"(?![^>]*disabled)/);
	});

	it('verifies a table and its run together, once the setup is ready', () => {
		const request = { ...REQUEST, table: TABLE };
		const waits = body(ApprovalPrompt as never, { ...props, setupReady: false, request });
		expect(waits).toMatch(/<button[^>]*data-agent="approve"[^>]*disabled/);
		const t = text(body(ApprovalPrompt as never, { ...props, setupReady: true, request }));
		expect(t).toContain('Bench agent asks to start a MIMO Random run on a new channel table');
		expect(t).toContain('Verify Table and Approve');
	});

	it('shows a proposed act with every setting, and needs no Gate 2 for it', () => {
		const act = {
			method: 'series.build', files: [{ param: 'plan.model.path', path: '/data/plan.json', sha256: 'ef'.repeat(32) }], result: null,
			params: { plan: { name: 'Bracket', policy: { by: 'Dana', drive_percent: 50 }, tests: [{ name: 'X random', setup: { levels: [-6, 0] } }] } }
		};
		const html = body(ApprovalPrompt as never, { ...props, setupReady: false, request: { ...REQUEST, kind: 'act', runs: [], act } });
		const t = text(html);
		expect(t).toContain('Bench agent asks you to build a test series');
		expect(t).toContain('Plan, policy, drive percent 50');
		expect(t).toContain('Plan, tests, 1, setup, levels -6, 0');
		expect(t).toContain('/data/plan.json, efefefefefef');
		expect(t).not.toContain('Setup is not ready');
		expect(t).not.toContain('Verify Table');
		expect(html).toMatch(/<button[^>]*data-agent="approve"(?![^>]*disabled)/);
	});

	it('warns that a run goes above its test spec, and of a setup that would be refused', () => {
		const run = { ...REQUEST.runs[0], module: 'random', checks: { warnings: [{ reason: 'level_above_spec', message: '+3 dB is above the test spec.' }], errors: [{ reason: 'bad_band', message: 'The band is empty.' }] } };
		const t = text(body(ApprovalPrompt as never, { ...props, setupReady: true, request: { ...REQUEST, kind: 'run', runs: [run] } }));
		expect(t).toContain('Warning +3 dB is above the test spec.');
		expect(t).toContain('Warning This setup would be refused: The band is empty.');
	});

	it('shows an approved request without the answers, and its questions', () => {
		const t = text(body(ApprovalPrompt as never, { ...props, setupReady: true, request: { ...REQUEST, state: 'approved', approved_by: 'Dana', questions: [{ by: 'Dana', question: 'Why X?', answer: 'Next in the plan.' }] } }));
		expect(t).toContain('approved by Dana');
		expect(t).toContain('Dana asked: Why X? Next in the plan.');
		expect(t).not.toContain('Approve');
	});

	it('renders nothing with the seat off', () => {
		for (const seat of OFF_STATES) expect(body(ApprovalPrompt as never, { ...props, seat, setupReady: true })).not.toContain('data-agent');
	});
});

describe('the agent access page', () => {
	it('shows the setting read only, and how it is changed', () => {
		const t = text(body(AgentAccess as never, { seat: { enabled: true, ceiling: 2 }, setting: { enabled: true, siteCeiling: 2, clients: 1, problem: null } }));
		expect(t).toContain('Agent seat On on this station');
		expect(t).toContain('Site ceiling Level 2, Prepare');
		expect(t).toContain('Installed clients 1 client');
		expect(t).toContain('Agent listener Not reported here');
		expect(t).toContain('Read only. Changed only on this station, by its administrator, with the sds-control seat command.');
		const listed = text(body(AgentAccess as never, { seat: ON, setting: null, clients: [{ name: 'Bench agent', ceiling: 2, connected: true }], listen: '192.168.1.20:8794' }));
		expect(listed).toContain('Bench agent , up to level 2');
		expect(listed).toContain('192.168.1.20:8794');
	});

	it('has no control that changes the setting', () => {
		const html = body(AgentAccess as never, { seat: ON, setting: null });
		expect(html).not.toMatch(/<(button|input|select|textarea)\b/);
	});

	it('renders nothing with the seat off', () => {
		for (const seat of OFF_STATES) expect(body(AgentAccess as never, { seat, setting: null })).not.toContain('data-agent');
	});
});

describe('the technician view', () => {
	const row = (index: number, over: Partial<ChannelRow>): ChannelRow => ({ index, enabled: true, description: '', role: 'control', physical: { device: 'Sim1', channel: `ai${index}` }, interface: 'iepe', iepe_bias_v: null, units: 'g', sensitivity_mv_per_eu: 10, range_max: 50, polarity: 'positive', control_group: null, abort: { accel_g: null, velocity_ips: null, displacement_mil: null }, ...over }) as ChannelRow;
	const rows = [row(0, { description: 'Fixture centre', direction: 'X+' }), row(1, { role: 'monitor', polarity: 'negative', sensitivity_mv_per_eu: 9.87 }), row(2, { enabled: false })];
	const items = checklistOf(rows);
	const props = { seat: ON, holder: agent, items, requests: [], connected: true, busy: false, refusal: null, abortEnabled: true, runWords: 'A Random run is live.', onsetupready: noop, onabort: noop };

	it('builds the checklist from the channel table\'s enabled rows', () => {
		expect(items.map((i) => i.title)).toEqual(['Fixture mounted and fastened for this setup', 'Fixture centre on Sim1/ai0', 'Channel 2 on Sim1/ai1', 'Cables strain-relieved, area clear', 'Amplifier ready']);
		expect(items[1].detail).toBe('Control · 10 mV/g · IEPE · measuring X+');
		expect(items[2].detail).toBe('Monitor · 9.87 mV/g · IEPE · polarity reversed');
	});

	it('shows the checklist, Setup Is Ready held until every item is ticked, and Abort', () => {
		const html = body(TechnicianView as never, { ...props, setupReady: false });
		const t = text(html);
		for (const i of items) expect(t).toContain(i.title);
		expect(t).toContain('The agent waits for you to finish this setup.');
		expect(html).toMatch(/<button[^>]*data-agent="setup-ready"[^>]*disabled/);
		expect(t).toContain('Tick every item first (0 of 5).');
		expect(html).toMatch(/<button[^>]*data-agent="tech-abort"(?![^>]*disabled)/);
		expect(html).toContain('data-agent="seat-chip"');
	});

	it('says when the setup is ready, offers Not Ready, and holds Abort with no run', () => {
		const html = body(TechnicianView as never, { ...props, setupReady: true, abortEnabled: false });
		expect(text(html)).toContain('Setup is ready');
		expect(text(html)).toContain('Not Ready');
		expect(html).toMatch(/<button[^>]*data-agent="tech-abort"[^>]*disabled/);
	});

	it('shows an agent\'s request for information only: no answer, and Setup Is Ready still held until every item is ticked', () => {
		const html = body(TechnicianView as never, { ...props, setupReady: false, requests: [REQUEST] });
		expect(text(html)).toContain('Bench agent asks to start a MIMO Random run. The operator answers it.');
		expect(html).toContain('data-agent="tech-requests"');
		for (const a of ['approval', 'approve', 'decline', 'why']) expect(html).not.toContain(`data-agent="${a}"`);
		expect(text(html)).not.toMatch(/Approve|Decline|Ask Why/);
		// Setup Is Ready appears once on the route, and is held.
		expect(html.match(/Setup Is Ready/g)).toHaveLength(1);
		expect(html).toMatch(/<button[^>]*data-agent="setup-ready"[^>]*disabled/);
		// The only buttons: Setup Is Ready and Abort.
		expect([...html.matchAll(/<button[^>]*data-agent="([^"]+)"/g)].map((m) => m[1])).toEqual(['setup-ready', 'tech-abort']);
	});

	it('renders nothing with the seat off', () => {
		for (const seat of OFF_STATES) expect(body(TechnicianView as never, { ...props, seat, setupReady: false })).not.toContain('data-agent');
	});
});
