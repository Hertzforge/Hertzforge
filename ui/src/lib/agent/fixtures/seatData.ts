/** Session messages, a request and a fake control client for the agent screens' tests. */
import type { SeatRequest, SessionState } from '$lib/protocol/types';
import type { SeatControl, SeatHost } from '../feed.svelte';

export const ON = { enabled: true, ceiling: 3 } as const;

export const PERSON_HOLDS: SessionState = { role: 'controller', controller: { name: 'Dana', present: true }, orphan_s: null, heartbeat_s: 2, timeout_s: 30, agent_seat: { ...ON } };

export const AGENT_HOLDS: SessionState = {
	role: 'observer',
	controller: { name: 'Bench agent', present: true },
	orphan_s: null,
	heartbeat_s: 2,
	timeout_s: 30,
	holder_kind: 'agent',
	level: 3,
	handed_level: 3,
	scope: 'series',
	handed_by: 'Dana',
	stop_on: ['warning'],
	suspended: null,
	agent_seat: { ...ON }
};

export const REQUEST: SeatRequest = {
	id: 'r1',
	kind: 'run',
	agent: 'Bench agent',
	note: 'Run 4 of 9, X axis',
	state: 'pending',
	approved_by: null,
	runs: [
		{
			module: 'random',
			digest: 'ab12cd34ef56'.padEnd(64, '0'),
			checks: {
				checks: [
					{ code: 'abort_margin', severity: 'warning', message: '20 to 25 Hz within 1.5 dB of the abort band.', values: {} },
					{ code: 'drive', severity: 'info', message: 'Predicted drive 0.46 V rms against a 1.0 V ceiling.', values: {} }
				],
				protected_changes: ['control.abort_db']
			},
			used: false
		}
	],
	questions: []
};

export interface FakeControl extends SeatControl {
	sent: { method: string; params: Record<string, unknown> }[];
	emit(topic: string, data: Record<string, unknown>): void;
	answers: Record<string, unknown>;
	refuse: Record<string, Error>;
}

export function fakeControl(): FakeControl {
	const handlers = new Map<string, ((d: Record<string, unknown>) => void)[]>();
	const c: FakeControl = {
		sent: [],
		answers: {},
		refuse: {},
		async request<R>(method: string, params: Record<string, unknown> = {}): Promise<R> {
			c.sent.push({ method, params });
			if (c.refuse[method]) throw c.refuse[method];
			return (c.answers[method] ?? {}) as R;
		},
		on(topic, handler) {
			handlers.set(topic, [...(handlers.get(topic) ?? []), handler]);
			return () => {};
		},
		emit(topic, data) {
			for (const h of handlers.get(topic) ?? []) h(data);
		}
	};
	return c;
}

export function fakeHost(): SeatHost & { claims: unknown[]; sessions: unknown[] } {
	const claims: unknown[] = [];
	const sessions: unknown[] = [];
	return { name: 'Shell on bench-pc', claims, sessions, adoptClaim: (r) => claims.push(r), adoptSession: (s) => sessions.push(s) };
}
