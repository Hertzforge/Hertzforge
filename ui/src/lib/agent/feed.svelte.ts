/**
 * The agent seat as the screens show it: who holds the seat and at what level, the agent's
 * requests and Gate 2, and the activity pane's entries (the seat's events, refusals and agent
 * notes). The control store (`AcquireState.agent`) owns one and feeds it every `session.state`
 * and `session.changed`; it listens for the seat's own events itself. Its verbs are the person's
 * seat verbs (hand off, take back, approve, decline, ask why, Setup is ready). Every screen that
 * shows any of it goes through `AgentGate.svelte`.
 */
import { TEST_TYPES } from '$lib/acquire/testTypes.svelte';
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
import { agentsShown } from './shown.svelte';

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
	if (r.kind === 'run') return r.runs[0] ? `a ${moduleTitle(r.runs[0].module)} run` : 'a run';
	return `a series of ${r.runs.length} run${r.runs.length === 1 ? '' : 's'} (${r.runs.map((x) => moduleTitle(x.module)).join(', ')})`;
}

/** What each act an agent may propose does, in words. */
const ACT_WORDS: Record<string, string> = {
	'laws.import': 'import a control law',
	'station.select': 'select the station',
	'mimo_random.override': 'go on past a failed check at the review',
	'mimo_mixed.override': 'go on past a failed check at the review',
	'mimo_random.exclude': 'leave controls out at the review',
	'mimo_random.iterate_prediction': 'predict again with another control law',
	'mimo_twr.resolve_hold': 'answer the hold',
	'mimo_shock.proceed': 'go on past the warnings at the review',
	'mimo_sine.proceed': 'go on past the warnings at the review',
	'random.model.acknowledge': 'go on with a stored model whose check changed',
	'mimo_random.model.acknowledge': 'go on with a stored model whose check changed',
	'mixed.model.acknowledge': 'go on with a stored model whose check changed',
	'twr.model.acknowledge': 'go on with a stored model whose check changed',
	'model_finder.set_ceiling': 'set the ceiling Model Finder climbs to',
	'model_finder.set_protection': 'switch one of Model Finder\'s protections',
	'series.build': 'build a test series',
	'series.load': 'load a test series'
};
export function actWords(method: string): string {
	return ACT_WORDS[method] ?? method;
}

/** Every setting of a proposed act by its path, so nothing it would do is left unsaid. */
export function actRows(params: Record<string, unknown>): { field: string; value: string }[] {
	const rows: { field: string; value: string }[] = [];
	const walk = (v: unknown, at: string): void => {
		const list = Array.isArray(v) ? v.map((x, i) => [String(i + 1), x] as const) : isObj(v) ? Object.entries(v) : null;
		if (!list || !list.length || (Array.isArray(v) && v.every((x) => !isObj(x) && !Array.isArray(x)))) {
			rows.push({ field: at, value: valueWords(v) });
			return;
		}
		for (const [k, x] of list) walk(x, at ? `${at}, ${k.replaceAll('_', ' ')}` : fieldWords(k));
	};
	for (const [k, v] of Object.entries(params)) walk(v, fieldWords(k));
	return rows;
}

/** What a request asks a person for, after the agent's name. */
export function asksWords(r: Pick<SeatRequest, 'kind' | 'runs' | 'table' | 'act'>): string {
	if (r.kind === 'act') return `asks you to ${actWords(r.act?.method ?? '')}`;
	if (r.kind === 'table') return 'asks you to verify a channel table';
	return `asks to start ${runsWords(r)}${r.table ? ' on a new channel table' : ''}`;
}

/** A table row's member by its column's name, and a value as the screen shows it. */
const FIELD_WORDS: Record<string, string> = {
	enabled: 'In use', interface: 'Input type', units: 'Units', sensitivity_mv_per_eu: 'Sensitivity (mV per unit)',
	range_max: 'Range', polarity: 'Polarity', role: 'Use', control_group: 'Control group', abort: 'Abort limits',
	physical: 'Input', description: 'Description', node: 'Node', direction: 'Direction'
};
export function fieldWords(field: string): string {
	return FIELD_WORDS[field] ?? field.charAt(0).toUpperCase() + field.slice(1).replaceAll('_', ' ');
}
const ABORT_UNITS: Record<string, [string, string]> = {
	accel_g: ['acceleration', 'g'], velocity_ips: ['velocity', 'in/s'], displacement_mil: ['displacement', 'mil']
};
export function valueWords(v: unknown): string {
	if (v === null || v === undefined || v === '') return 'none';
	if (typeof v === 'boolean') return v ? 'yes' : 'no';
	if (Array.isArray(v)) return v.length ? v.map(valueWords).join(', ') : 'none';
	if (typeof v === 'object') {
		const parts = Object.entries(v as Record<string, unknown>).filter(([, x]) => x !== null && x !== undefined);
		return parts.length ? parts.map(([k, x]) => (ABORT_UNITS[k] ? `${ABORT_UNITS[k][0]} ${valueWords(x)} ${ABORT_UNITS[k][1]}` : `${k.replaceAll('_', ' ')} ${valueWords(x)}`)).join(', ') : 'none';
	}
	return String(v);
}

/** A module by the name its screen goes by ("MIMO Random" for `mimo_random`). */
export function moduleTitle(module: string): string {
	return TEST_TYPES.find((t) => t.id === module)?.title ?? module;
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
			return { kind: 'request', by, text: `${asksWords(r).replace(/^a/, 'A')}${r.note ? `: ${r.note}` : '.'}` };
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
			return { kind: 'started', by, text: `${typeof d.module === 'string' ? `A ${moduleTitle(d.module)} run` : 'A run'} started under request ${str(d.id) ?? ''}; ${left} run${left === 1 ? '' : 's'} left.` };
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
	/** Why a setting file is not honored, or null. */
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
	/** Whether it is connected to the station now. Only a connected client can be handed the seat. */
	connected: boolean;
}

/** The clients of a `seat.clients` answer, the connected ones first; null when it lists none this screen can read. */
export function clientsOf(answer: unknown): AgentClient[] | null {
	const list = (answer as { clients?: unknown } | null)?.clients;
	if (!Array.isArray(list)) return null;
	return list
		.filter((c): c is Record<string, unknown> => typeof c?.name === 'string' && c.name !== '')
		.map((c) => ({ name: c.name as string, ceiling: typeof c.ceiling === 'number' ? c.ceiling : null, connected: c.connected === true }))
		.sort((a, b) => Number(b.connected) - Number(a.connected) || a.name.localeCompare(b.name));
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

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);

/** Up to 160 characters of a value the prompt cannot read, so it is shown, never dropped. */
function raw(v: unknown): string {
	let t: string;
	try {
		t = JSON.stringify(v) ?? String(v);
	} catch {
		t = String(v);
	}
	return t.length > 160 ? `${t.slice(0, 157)}...` : t;
}

/** A report or config item (`{reason, message, ...}`), a bare string, or an unreadable item as a warning. */
function itemLine(v: unknown, prefix = ''): CheckLine {
	if (typeof v === 'string' && v) return { tone: 'warn', text: prefix + v };
	if (isObj(v) && typeof v.message === 'string' && v.message) return { tone: 'warn', text: prefix + v.message };
	return { tone: 'warn', text: `${prefix}A check the screen cannot read: ${raw(v)}` };
}

const listOf = (v: unknown): unknown[] | null => (Array.isArray(v) ? v : null);

/** MIMO Random's `validation`: errors, warnings, the drive feasibility per channel, the law. */
function validationLines(v: unknown): CheckLine[] {
	if (!isObj(v)) return [{ tone: 'warn', text: `Validation the screen cannot read: ${raw(v)}` }];
	const out: CheckLine[] = [];
	const known = new Set(['ok', 'errors', 'warnings', 'feasibility', 'law', 'shape', 'transforms', 'reference']);
	if (v.ok === false) out.push({ tone: 'warn', text: 'The setup did not validate.' });
	for (const [key, prefix] of [['errors', 'Error: '], ['warnings', '']] as const) {
		if (v[key] === undefined) continue;
		const list = listOf(v[key]);
		if (!list) out.push({ tone: 'warn', text: `Validation ${key} the screen cannot read: ${raw(v[key])}` });
		else for (const e of list) out.push(itemLine(e, prefix));
	}
	if (v.feasibility !== undefined) {
		const list = listOf(v.feasibility);
		if (!list) out.push({ tone: 'warn', text: `Drive feasibility the screen cannot read: ${raw(v.feasibility)}` });
		else
			for (const f of list) {
				if (!isObj(f) || typeof f.verdict !== 'string') {
					out.push(itemLine(f, 'Drive feasibility: '));
					continue;
				}
				const ch = typeof f.channel === 'number' ? `Drive channel ${f.channel}` : 'A drive channel';
				const msg = typeof f.message === 'string' ? ` ${f.message}` : '';
				if (f.verdict === 'pass') {
					out.push({ tone: 'info', text: `${ch}: within its ceiling.${msg}` });
					continue;
				}
				const said =
					f.verdict === 'exceeded'
						? `over its ceiling${typeof f.predicted_vrms === 'number' && typeof f.ceiling_vrms === 'number' ? ` (${f.predicted_vrms} V rms predicted, ${f.ceiling_vrms} V rms ceiling)` : ''}`
						: f.verdict === 'advisory'
							? 'close to its ceiling'
							: f.verdict === 'not_evaluated'
								? 'not evaluated yet'
								: `verdict "${f.verdict}"`;
				out.push({ tone: 'warn', text: `${ch}: ${said}.${msg}` });
			}
	}
	if (v.law !== undefined && v.law !== null) {
		if (!isObj(v.law)) out.push({ tone: 'warn', text: `Control law the screen cannot read: ${raw(v.law)}` });
		else if (v.law.admitted !== true) out.push({ tone: 'warn', text: `Control law ${typeof v.law.name === 'string' && v.law.name ? v.law.name : String(v.law.id ?? '')} is not admitted.` });
	}
	for (const k of Object.keys(v)) if (!known.has(k)) out.push({ tone: 'warn', text: `A validation member the screen does not know (${k}): ${raw(v[k])}` });
	return out;
}

/**
 * A request run's `checks` as lines for the person approving it. The service builds it from the
 * run's last setup answer (`warnings`, `validation`, `checks`, as `seat_protected::checks_of`
 * picks them) or, for a setup the request carries, `protected_changes`. Anything the screen
 * cannot read is shown as a warning with its raw value; nothing is dropped.
 */
const unset = (v: unknown): string => (v === null || v === undefined ? 'not set' : valueWords(v));
export function checkLines(checks: unknown): CheckLine[] {
	if (checks === null || checks === undefined) return [];
	if (!isObj(checks)) return [{ tone: 'warn', text: `Checks the screen cannot read: ${raw(checks)}` }];
	const out: CheckLine[] = [];
	for (const [k, v] of Object.entries(checks)) {
		if (k === 'protected_values') {
			const list = listOf(v);
			if (list && list.every((x) => isObj(x) && typeof x.field === 'string')) {
				for (const x of list as { field: string; before?: unknown; after?: unknown }[])
					out.push({ tone: 'warn', text: `Changes ${x.field}: ${unset(x.before)} to ${unset(x.after)}.` });
			} else out.push({ tone: 'warn', text: `Protected changes the screen cannot read: ${raw(v)}` });
		} else if (k === 'protected_changes') {
			if ('protected_values' in checks) continue;
			const list = listOf(v);
			if (list && list.every((x) => typeof x === 'string')) {
				if (list.length) out.push({ tone: 'warn', text: `Changes protected settings: ${list.join(', ')}.` });
			} else out.push({ tone: 'warn', text: `Protected changes the screen cannot read: ${raw(v)}` });
		} else if (k === 'errors') {
			const list = listOf(v);
			if (!list) out.push({ tone: 'warn', text: `Errors the screen cannot read: ${raw(v)}` });
			else for (const e of list) out.push({ tone: 'warn', text: `This setup would be refused: ${itemLine(e).text}` });
		} else if (k === 'warnings') {
			const list = listOf(v);
			if (!list) out.push({ tone: 'warn', text: `Warnings the screen cannot read: ${raw(v)}` });
			else for (const w of list) out.push(itemLine(w));
		} else if (k === 'validation') {
			out.push(...validationLines(v));
		} else if (k === 'checks') {
			// Pre-run checks (`preRunCheck`): a warning or information, each with its message.
			const list = listOf(v) ?? (isObj(v) ? listOf(v.checks) : null);
			if (!list) {
				out.push({ tone: 'warn', text: `Pre-run checks the screen cannot read: ${raw(v)}` });
				continue;
			}
			for (const c of list) {
				if (isObj(c) && c.severity === 'info' && typeof c.message === 'string') out.push({ tone: 'info', text: c.message });
				else out.push(itemLine(c));
			}
		} else {
			out.push({ tone: 'warn', text: `A check the screen does not know (${k}): ${raw(v)}` });
		}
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
	 * The installed agent clients and which are connected, as last read (`readClients`). Null until
	 * the service has answered, and with one that cannot: the hand-off dialog then asks for the name.
	 */
	clients = $state.raw<AgentClient[] | null>(null);
	busy = $state<string | null>(null);
	/** Take Back in flight: its own, so no other verb in flight ever holds it up. */
	takingBack = $state(false);
	refusal = $state.raw<Refusal | null>(null);

	constructor(control: SeatControl, host: SeatHost, now: () => number = Date.now) {
		this.control = control;
		this.host = host;
		this.now = now;
		for (const topic of SEAT_TOPICS) control.on(topic, (d) => this.onEvent(topic, d));
	}

	/**
	 * The seat as the screens show it: off while nothing is asked of a person and agent controls
	 * are not turned on here (`shown.svelte.ts`), the station's own otherwise.
	 */
	get shownSeat(): AgentSeatState {
		return agentsShown.on || this.holder?.kind === 'agent' || this.pending.length > 0 ? this.seat : SEAT_OFF;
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
		} else if (topic === 'seat.approval_used') {
			this.requests = usedUp(this.requests, d);
			if (typeof d.id === 'string' && typeof d.module === 'string') this.approvalInForce = { id: d.id, module: d.module };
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

	private async act<R>(verb: string, method: string, params: Record<string, unknown>, exclusive = true): Promise<R | null> {
		if (exclusive) this.busy = verb;
		this.refusal = null;
		try {
			return await this.control.request<R>(method, params);
		} catch (err) {
			this.refusal = toRefusal(verb, err);
			return null;
		} finally {
			if (exclusive && this.busy === verb) this.busy = null;
		}
	}

	/** Read the installed agent clients. A failed read is no refusal of anything the person did. */
	async readClients(): Promise<void> {
		try {
			this.clients = clientsOf(await this.control.request('seat.clients', {}));
		} catch {
			this.clients = null;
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
		if (this.takingBack) return false;
		this.takingBack = true;
		const res = await this.act<SessionClaimResult>('Take Back', 'seat.take_back', { name: this.host.name }, false).finally(() => (this.takingBack = false));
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

/** After `seat.approval_used`: the run marked used, and a request with no runs left gone. */
function usedUp(requests: SeatRequest[], d: Record<string, unknown>): SeatRequest[] {
	return requests.flatMap((r) => {
		if (r.id !== d.id) return [r];
		if (d.left === 0) return [];
		return [{ ...r, runs: r.runs.map((x, i) => (i === d.run ? { ...x, used: true } : x)) }];
	});
}

function withQuestion(r: SeatRequest, topic: string, d: Record<string, unknown>): SeatRequest {
	const qs = Array.isArray(r.questions) ? r.questions : [];
	if (topic === 'seat.why') return { ...r, questions: [...qs, { by: str(d.by) ?? '', question: str(d.question) ?? '', answer: null }] };
	const open = qs.findIndex((q) => q.answer === null);
	if (open < 0) return r;
	return { ...r, questions: qs.map((q, i) => (i === open ? { ...q, answer: str(d.text) ?? '' } : q)) };
}
