/**
 * The agent seat as the screens show it: who holds the seat and at what level, the agent's
 * requests and Gate 2, and the activity pane's entries (the seat's events, refusals and agent
 * notes). The control store (`AcquireState.agent`) owns one and feeds it every `session.state`
 * and `session.changed`; it listens for the seat's own events itself. Its verbs are the person's
 * seat verbs (hand off, take back, approve, decline, ask why, Setup is ready). Every screen that
 * shows any of it goes through `AgentGate.svelte`.
 */
import type {
	AgentSeatState,
	ControllerSeat,
	SeatHandOffParams,
	SeatHoldMembers,
	SeatRequest,
	SeatScope,
	SeatStopOn,
	SessionClaimResult,
	SessionRole,
	SessionState
} from '$lib/protocol/types';
import { toRefusal, type Refusal } from '$lib/acquire/words';
import { SEAT_OFF, agentSeatOf } from './seat';

/** The seat levels by number, as the screens name them. */
export const LEVEL_NAMES = ['Observe', 'Plan', 'Prepare', 'Run with confirmation'] as const;

/** What an agent may do at each level, in a line. */
export const LEVEL_WORDS = [
	'Read state, events and run records, and post notes. Nothing changed, nothing driven.',
	'Draft and check setups. Nothing saved, nothing driven.',
	'Save setups and channel tables.',
	'Ask to start each run; proceed at holds inside the approved scope.'
] as const;

export const SCOPE_WORDS: Record<SeatScope, string> = {
	run: 'This run',
	series: 'A series',
	until_taken_back: 'Until taken back'
};

export const STOP_WORDS: Record<SeatStopOn, string> = {
	warning: 'On any warning in the pre-run checks',
	hold: 'At every review hold'
};

/** "Level 3, Run with confirmation". */
export function levelWords(level: number): string {
	return `Level ${level}, ${LEVEL_NAMES[level] ?? 'unknown'}`;
}

/** Who holds the seat, as the chip says it. */
export interface SeatHolder {
	kind: 'agent' | 'person';
	name: string;
	present: boolean;
	/** The level an agent's calls are held to now; null for a person. */
	level: number | null;
	handedLevel: number | null;
	scope: SeatScope | null;
	handedBy: string | null;
	stopOn: SeatStopOn[];
	/** The stop condition met, or null. */
	suspended: SeatStopOn | null;
}

/** The holder a session message names, or null when nobody holds the seat. */
export function holderOf(controller: ControllerSeat | null, m: SeatHoldMembers): SeatHolder | null {
	if (!controller) return null;
	const agent = m.holder_kind === 'agent';
	return {
		kind: agent ? 'agent' : 'person',
		name: controller.name,
		present: controller.present,
		level: agent ? (m.level ?? null) : null,
		handedLevel: agent ? (m.handed_level ?? null) : null,
		scope: agent ? (m.scope ?? null) : null,
		handedBy: agent ? (m.handed_by ?? null) : null,
		stopOn: agent ? (m.stop_on ?? []) : [],
		suspended: agent ? (m.suspended ?? null) : null
	};
}

/** What an activity entry is, named on the pane in words. */
export type ActivityKind = 'seat' | 'refused' | 'attention' | 'request' | 'approved' | 'declined' | 'question' | 'answer' | 'setup' | 'started' | 'void' | 'setting' | 'note';

export const ACTIVITY_WORDS: Record<ActivityKind, string> = {
	seat: 'Seat',
	refused: 'Refused',
	attention: 'Stopped',
	request: 'Request',
	approved: 'Approved',
	declined: 'Declined',
	question: 'Asked why',
	answer: 'Answer',
	setup: 'Setup',
	started: 'Started',
	void: 'Void',
	setting: 'Setting',
	note: 'Note'
};

export interface ActivityEntry {
	seq: number;
	/** When the screen heard it, ms since the epoch (a log entry's own time for a note). */
	at: number;
	kind: ActivityKind;
	text: string;
	/** Who sent it, as the service names them. */
	by: string | null;
}

/** The seat's event topics the pane follows. */
export const SEAT_TOPICS = [
	'seat.refused',
	'seat.attention',
	'seat.request',
	'seat.approved',
	'seat.declined',
	'seat.why',
	'seat.answer',
	'seat.setup_ready',
	'seat.approval_used',
	'seat.approval_void',
	'seat.setting'
] as const;

/** A request's runs in words: "random", "a series of 3 runs (random, sine, random)". */
export function runsWords(r: Pick<SeatRequest, 'kind' | 'runs'>): string {
	if (r.kind === 'run') return `a ${r.runs[0]?.module ?? 'run'} run`;
	return `a series of ${r.runs.length} run${r.runs.length === 1 ? '' : 's'} (${r.runs.map((x) => x.module).join(', ')})`;
}

const str = (v: unknown): string | null => (typeof v === 'string' ? v : null);

/** One seat event as an activity entry, or null for data the pane cannot read. */
export function activityOf(topic: string, d: Record<string, unknown>): Omit<ActivityEntry, 'seq' | 'at'> | null {
	const by = str(d.by);
	switch (topic) {
		case 'seat.refused':
			return { kind: 'refused', by, text: `${str(d.method) ?? 'A command'}: ${str(d.message) || str(d.reason) || 'refused'}` };
		case 'seat.attention':
			return {
				kind: 'attention',
				by: str(d.holder),
				text: d.condition === 'hold' ? 'The run is at a review hold. The agent waits for a person.' : 'A warning in the pre-run checks. The agent waits for a person.'
			};
		case 'seat.request': {
			const r = d.request as SeatRequest | undefined;
			if (!r || !Array.isArray(r.runs)) return null;
			return { kind: 'request', by, text: `Asks to start ${runsWords(r)}${r.note ? `: ${r.note}` : '.'}` };
		}
		case 'seat.approved':
			return { kind: 'approved', by, text: `Request ${str(d.id) ?? ''} approved.` };
		case 'seat.declined':
			return { kind: 'declined', by, text: `Request ${str(d.id) ?? ''} declined${str(d.reason) ? `: ${d.reason}` : '.'}` };
		case 'seat.why':
			return { kind: 'question', by, text: str(d.question) ?? '' };
		case 'seat.answer':
			return { kind: 'answer', by, text: str(d.text) ?? '' };
		case 'seat.setup_ready':
			return { kind: 'setup', by, text: d.ready === true ? 'Setup is ready.' : `Setup is not ready${str(d.reason) ? `: ${d.reason}` : '.'}` };
		case 'seat.approval_used': {
			const left = typeof d.left === 'number' ? d.left : 0;
			return { kind: 'started', by, text: `${str(d.module) ?? 'A run'} started under request ${str(d.id) ?? ''}; ${left} run${left === 1 ? '' : 's'} left.` };
		}
		case 'seat.approval_void': {
			const ids = Array.isArray(d.ids) ? d.ids.join(', ') : '';
			return { kind: 'void', by, text: `Approval void (${ids}): ${str(d.reason) ?? ''}.` };
		}
		case 'seat.setting':
			return { kind: 'setting', by, text: str(d.text) ?? 'The agent seat setting changed.' };
		default:
			return null;
	}
}

/** The setting as the service last told it (`seat.setting`): what a screen may know of it. */
export interface SeatSettingNote {
	enabled: boolean;
	siteCeiling: number;
	/** How many agent clients are installed. */
	clients: number | null;
	/** Why a setting file is not honoured, or null. */
	problem: string | null;
}

export function settingOf(d: Record<string, unknown>): SeatSettingNote | null {
	if (typeof d.enabled !== 'boolean') return null;
	return {
		enabled: d.enabled,
		siteCeiling: typeof d.site_ceiling === 'number' ? d.site_ceiling : 0,
		clients: typeof d.clients === 'number' ? d.clients : null,
		problem: str(d.problem)
	};
}

/** An agent client the person may hand the seat to: its name and, when known, its own ceiling. */
export interface AgentClient {
	name: string;
	ceiling: number | null;
}

/** The levels a hand-off may offer: 0 up to the site's ceiling and the client's own, whichever is lower. */
export function handOffLevels(siteCeiling: number, clientCeiling: number | null): number[] {
	const top = Math.min(siteCeiling, clientCeiling ?? 3, 3);
	return Array.from({ length: Math.max(0, top + 1) }, (_, i) => i);
}

/** The `seat.hand_off` params for a choice, or a reason in words why it cannot be sent. */
export function handOffParams(to: string, level: number, scope: SeatScope, stopOn: SeatStopOn[], levels: number[]): SeatHandOffParams | string {
	const name = to.trim();
	if (!name) return 'Choose the agent client to hand the seat to.';
	if (!levels.includes(level)) return `${levelWords(level)} is above what this station allows.`;
	return { to: name, level, scope, ...(stopOn.length ? { stop_on: [...stopOn] } : {}) };
}

/** One line of a request run's pre-run checks. */
export interface CheckLine {
	tone: 'warn' | 'info';
	text: string;
}

/**
 * A request run's `checks` (null, or `{warnings, validation, checks, protected_changes}` as the
 * setup answered them) as lines for the person approving it.
 */
export function checkLines(checks: unknown): CheckLine[] {
	if (typeof checks !== 'object' || checks === null) return [];
	const c = checks as Record<string, unknown>;
	const out: CheckLine[] = [];
	const said = (v: unknown): string | null => (typeof v === 'string' ? v : typeof v === 'object' && v !== null ? (str((v as Record<string, unknown>).message) ?? null) : null);
	if (Array.isArray(c.protected_changes) && c.protected_changes.length) {
		out.push({ tone: 'warn', text: `Changes protected settings: ${c.protected_changes.join(', ')}.` });
	}
	const v = c.validation as Record<string, unknown> | undefined;
	for (const e of Array.isArray(v?.errors) ? v.errors : []) {
		const t = said(e);
		if (t) out.push({ tone: 'warn', text: t });
	}
	for (const w of [...(Array.isArray(v?.warnings) ? v.warnings : []), ...(Array.isArray(c.warnings) ? c.warnings : [])]) {
		const t = said(w);
		if (t) out.push({ tone: 'warn', text: t });
	}
	const pre = Array.isArray(c.checks) ? c.checks : Array.isArray((c.checks as Record<string, unknown> | undefined)?.checks) ? ((c.checks as Record<string, unknown>).checks as unknown[]) : [];
	for (const k of pre) {
		const t = said(k);
		if (!t) continue;
		out.push({ tone: (k as Record<string, unknown>).severity === 'warning' ? 'warn' : 'info', text: t });
	}
	return out;
}

/** The control client as the feed uses it. */
export interface SeatControl {
	request<R = Record<string, unknown>>(method: string, params?: Record<string, unknown>): Promise<R>;
	on(topic: string, handler: (data: Record<string, unknown>) => void): () => void;
}

/** What the feed asks of the control store when a seat verb answers. */
export interface SeatHost {
	/** This screen's name, as `session.claim` sends it. */
	readonly name: string;
	/** `seat.take_back` answers as `session.claim`: this screen holds the seat. */
	adoptClaim(res: SessionClaimResult): void;
	/** `seat.hand_off` answers with this screen's `session.state`. */
	adoptSession(s: SessionState): void;
}

const ACTIVITY_LIMIT = 200;

export class AgentSeatFeed {
	private readonly control: SeatControl;
	private readonly host: SeatHost;
	private readonly now: () => number;
	private seq = 0;

	seat = $state.raw<AgentSeatState>(SEAT_OFF);
	role = $state<SessionRole | null>(null);
	holder = $state.raw<SeatHolder | null>(null);
	requests = $state.raw<SeatRequest[]>([]);
	setupReady = $state(false);
	approvalInForce = $state.raw<{ id: string; module: string } | null>(null);
	activity = $state.raw<ActivityEntry[]>([]);
	setting = $state.raw<SeatSettingNote | null>(null);
	/**
	 * The agent clients a hand-off may name. The service lists none to a screen yet, so this
	 * stays empty and the hand-off dialog asks for the name the client was installed under.
	 */
	clients = $state.raw<AgentClient[]>([]);
	busy = $state<string | null>(null);
	refusal = $state.raw<Refusal | null>(null);

	constructor(control: SeatControl, host: SeatHost, now: () => number = Date.now) {
		this.control = control;
		this.host = host;
		this.now = now;
		for (const topic of SEAT_TOPICS) control.on(topic, (d) => this.onEvent(topic, d));
	}

	/** An agent client holds the seat. */
	get agentHolds(): boolean {
		return this.holder?.kind === 'agent';
	}

	/** The requests waiting for a person. */
	get pending(): SeatRequest[] {
		return this.requests.filter((r) => r.state === 'pending');
	}

	/** Every `session.state` and `session.changed` the store reads. */
	onSession(s: { role: SessionRole; controller: ControllerSeat | null; agent_seat?: AgentSeatState } & SeatHoldMembers): void {
		this.seat = agentSeatOf(s.agent_seat);
		this.role = s.role;
		const before = this.holder;
		const after = holderOf(s.controller, s);
		this.holder = after;
		this.requests = Array.isArray(s.requests) ? s.requests : [];
		this.setupReady = s.setup_ready === true;
		this.approvalInForce = s.approval_in_force ?? null;
		if (after?.kind === 'agent' && (before?.kind !== 'agent' || before.name !== after.name)) {
			this.push({ kind: 'seat', by: after.handedBy, text: `Handed to ${after.name} at ${levelWords(after.handedLevel ?? after.level ?? 0)}${after.scope ? `, ${SCOPE_WORDS[after.scope].toLowerCase()}` : ''}.` });
		} else if (before?.kind === 'agent' && after?.kind !== 'agent') {
			this.push({ kind: 'seat', by: after?.name ?? null, text: after ? `${after.name} holds the seat again.` : 'Nobody holds the seat.' });
		}
	}

	/** One of the seat's events (`SEAT_TOPICS`). */
	onEvent(topic: string, d: Record<string, unknown>): void {
		if (topic === 'seat.setting') this.setting = settingOf(d);
		if (topic === 'seat.request') {
			const r = d.request as SeatRequest | undefined;
			if (r && typeof r.id === 'string' && !this.requests.some((x) => x.id === r.id)) this.requests = [...this.requests, r];
		} else if (topic === 'seat.approved') {
			const r = d.request as SeatRequest | undefined;
			if (r && typeof r.id === 'string') this.requests = this.requests.map((x) => (x.id === r.id ? r : x));
		} else if (topic === 'seat.declined') {
			this.requests = this.requests.filter((x) => x.id !== d.id);
		} else if (topic === 'seat.approval_void' && Array.isArray(d.ids)) {
			const ids = d.ids as unknown[];
			this.requests = this.requests.filter((x) => !ids.includes(x.id));
		} else if (topic === 'seat.setup_ready' && typeof d.ready === 'boolean') {
			this.setupReady = d.ready;
		} else if (topic === 'seat.why' || topic === 'seat.answer') {
			this.requests = this.requests.map((x) => (x.id === d.id ? withQuestion(x, topic, d) : x));
		}
		const a = activityOf(topic, d);
		if (a) this.push(a);
	}

	/**
	 * Log entries of a live run. An agent's notes (log kind `agent_note`) join the pane; every
	 * other kind is the run log's own and is left to it.
	 */
	onLog(entries: readonly { at_unix: number; kind: string; text: string }[]): void {
		for (const e of entries) {
			if (e.kind !== 'agent_note') continue;
			this.push({ kind: 'note', by: null, text: e.text }, typeof e.at_unix === 'number' ? e.at_unix * 1000 : undefined);
		}
	}

	private push(a: Omit<ActivityEntry, 'seq' | 'at'>, at?: number): void {
		this.activity = [...this.activity, { ...a, seq: this.seq++, at: at ?? this.now() }].slice(-ACTIVITY_LIMIT);
	}

	private async act<R>(verb: string, method: string, params: Record<string, unknown>): Promise<R | null> {
		this.busy = verb;
		this.refusal = null;
		try {
			return await this.control.request<R>(method, params);
		} catch (err) {
			this.refusal = toRefusal(verb, err);
			return null;
		} finally {
			if (this.busy === verb) this.busy = null;
		}
	}

	/** Hand the seat this screen holds to an agent client. */
	async handOff(p: SeatHandOffParams): Promise<boolean> {
		const res = await this.act<SessionState>('Hand Off', 'seat.hand_off', { ...p });
		if (!res) return false;
		this.host.adoptSession(res);
		return true;
	}

	/** Take the seat back from the agent; a live run goes on under this screen. */
	async takeBack(): Promise<boolean> {
		const res = await this.act<SessionClaimResult>('Take Back', 'seat.take_back', { name: this.host.name });
		if (!res) return false;
		this.host.adoptClaim(res);
		return true;
	}

	async approve(id: string): Promise<boolean> {
		return (await this.act('Approve', 'seat.approve', { id })) !== null;
	}

	async decline(id: string, reason?: string): Promise<boolean> {
		return (await this.act('Decline', 'seat.decline', { id, ...(reason?.trim() ? { reason: reason.trim() } : {}) })) !== null;
	}

	async why(id: string, question: string): Promise<boolean> {
		return (await this.act('Ask Why', 'seat.why', { id, question: question.trim() })) !== null;
	}

	/** Gate 2: a person's word that the station is set up for the run (or, false, that it is not). */
	async markSetupReady(ready: boolean): Promise<boolean> {
		return (await this.act('Setup Is Ready', 'seat.setup_ready', { ready })) !== null;
	}
}

function withQuestion(r: SeatRequest, topic: string, d: Record<string, unknown>): SeatRequest {
	const qs = Array.isArray(r.questions) ? r.questions : [];
	if (topic === 'seat.why') return { ...r, questions: [...qs, { by: str(d.by) ?? '', question: str(d.question) ?? '', answer: null }] };
	const open = qs.findIndex((q) => q.answer === null);
	if (open < 0) return r;
	return { ...r, questions: qs.map((q, i) => (i === open ? { ...q, answer: str(d.text) ?? '' } : q)) };
}
