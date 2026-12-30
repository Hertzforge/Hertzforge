/**
 * The Series board's working state, against the control service's `series.*` methods
 * (schema/PROTOCOL.md, "Series Run by Rules").
 *
 * The service runs the series and decides; this store holds what it says, keeps the record up to
 * date beside it, and sends what a person does. A signature sends the digest that is on the screen,
 * so what is signed is what was shown. The station and the controller seat are the Acquire store's.
 */

import { RequestError, type ServiceClient } from '$lib/protocol/client.svelte';
import { SERIES_TOPIC, type SeriesChoice, type SeriesCurves, type SeriesDecision, type SeriesList, type SeriesRecord, type SeriesStatus, type SeriesStep, type SeriesToSign, type SeriesVerb, type SeriesWhole } from '$lib/protocol/series';
import type { AcquireState } from '../store.svelte';
import { toRefusal, type Refusal } from '../words';
import { SeriesPlanDraft } from './seriesPlan.svelte';
import { notNow, obj, SIMULATOR_ONLY, str } from './seriesWords';

const PATH_KEY = 'hertzforge.acquire.series.path.v1';

export interface SeriesOptions {
	local?: Storage | null;
	drafts?: boolean;
}

function localStorageOf(): Storage | null {
	try {
		return typeof window === 'undefined' ? null : window.localStorage;
	} catch {
		return null;
	}
}

/** Under way: started, and neither at its end nor ended. */
const UNDER_WAY: readonly SeriesStatus['state'][] = ['running', 'waiting_for_signature', 'stopped'];

/** What a person has typed at one stop or one signature and not sent yet. */
export interface SeriesDraft {
	/** The stop or the signature it is for: at another one it starts empty. */
	of: string;
	read: boolean;
	choice: SeriesChoice | null;
	/** The agent's proposal being taken, by its entry. */
	taking: number | null;
	reason: string;
	untouched: string | null;
}

const EMPTY: Omit<SeriesDraft, 'of'> = { read: false, choice: null, taking: null, reason: '', untouched: null };

/** What would keep a plan from being built, as the service found it. */
export interface PlanStops {
	/** The plan it was asked of (`SeriesStore.asks`). */
	of: string;
	/** What stands against each test, by the test on the screen. */
	tests: Record<number, string[]>;
	/** What stands against the plan as a whole. */
	plan: string[];
	/** Why the service could not say. */
	unread: string | null;
}

export class SeriesStore {
	readonly control: ServiceClient;
	private readonly local: Storage | null;

	status = $state.raw<SeriesStatus | null>(null);
	/** The record of decisions, in order. */
	entries = $state.raw<SeriesDecision[]>([]);
	/** The series there are to load, read while none is under way. */
	list = $state.raw<SeriesList | null>(null);
	/** The folder a prepared series is loaded from, as typed. */
	path = $state('');
	/** The person's own name, typed for each act: it is let go once the act is taken, so nobody acts in another's name. */
	operator = $state('');
	/** Kept here, so a look at another workspace loses nothing typed. */
	draft = $state<SeriesDraft>({ of: '', ...EMPTY });
	/** What the last act came to, where no status says it. */
	note = $state<string | null>(null);
	busy = $state<string | null>(null);
	refusal = $state.raw<Refusal | null>(null);
	syncError = $state<string | null>(null);
	/** The series being put together, kept across workspaces and a reload. */
	readonly plan: SeriesPlanDraft;
	/** What the service said would keep the plan from being built, and the plan it was asked of. */
	judged = $state.raw<PlanStops | null>(null);
	private judging = $state.raw<string | null>(null);
	private reading: Promise<void> | null = null;
	private readAgain = false;

	constructor(
		readonly acq: AcquireState,
		options: SeriesOptions = {}
	) {
		this.control = acq.control;
		this.local = options.drafts === false ? null : options.local === undefined ? localStorageOf() : options.local;
		try {
			this.path = this.local?.getItem(PATH_KEY) ?? '';
		} catch {
			/* storage refused */
		}
		this.plan = new SeriesPlanDraft(this.local);
		this.control.on(SERIES_TOPIC, (d) => this.onStatus(d as unknown as SeriesStatus));
	}

	// --- what it says -------------------------------------------------------------------------

	get connected(): boolean {
		return this.acq.connected;
	}

	get isController(): boolean {
		return this.acq.isController;
	}

	get state(): SeriesStatus['state'] {
		return this.status?.state ?? 'none';
	}

	get loaded(): boolean {
		return this.state !== 'none';
	}

	get underWay(): boolean {
		return UNDER_WAY.includes(this.state);
	}

	/** Its steps are being carried out: it has the station. */
	get isLive(): boolean {
		return this.state === 'running';
	}

	/** A stop is asked for and the step under way has not ended yet. */
	get stopping(): boolean {
		return this.isLive && this.entries.at(-1)?.rule === 'stop_asked';
	}

	get step(): SeriesStep | null {
		const s = this.status;
		return s && s.step !== null ? (s.steps[s.step] ?? null) : null;
	}

	/** A hardware station is selected, on which the service refuses to run a series. */
	get hardware(): boolean {
		return this.acq.selected?.source === 'HARDWARE';
	}

	/** The unit of a gauge named as the series names it (`1X+`), from its row of the station's table; null with no such row. */
	unitOf(gauge: string): string | null {
		return this.acq.rows.find((r) => `${r.node}${r.direction}` === gauge)?.units ?? null;
	}

	/** What the record says of the model in use: whose it is and where it was measured. */
	get model(): { hash: string; design: string; unit: string | null; source: string } | null {
		const hash = this.status?.model;
		if (!hash) return null;
		const saw = [...this.entries].reverse().find((e) => e.saw?.outcome === 'model' && e.saw.content_hash === hash)?.saw;
		return { hash, design: str(obj(saw).design), unit: str(obj(saw).unit) || null, source: str(obj(saw).source) };
	}

	/** Seconds since the start, to its last entry once it is over. */
	elapsed(nowMs: number): number | null {
		const s = this.status;
		if (!s || s.started_unix === null) return null;
		const end = this.underWay ? nowMs / 1000 : (this.entries.at(-1)?.at_unix ?? null);
		return end === null ? null : Math.max(0, end - s.started_unix);
	}

	/** Why a person's act on the series waits, or null. */
	get whyNot(): string | null {
		if (!this.connected) return 'The control service is not connected.';
		if (!this.isController) return 'Take control first: a series is signed, started and released by the person who holds the station.';
		if (this.busy !== null) return `${this.busy} is under way.`;
		return null;
	}

	/**
	 * Why the service would refuse one act now, or null: who is in control, what the series takes
	 * as it stands (the status says it), and the station. Ending a series needs no simulator.
	 */
	whyNo(verb: SeriesVerb, choice: SeriesChoice | null = null): string | null {
		if (this.whyNot) return this.whyNot;
		if (this.status && !this.status.takes.includes(verb)) return notNow(verb, this.state);
		const drives = verb === 'build' || verb === 'load' || verb === 'sign' || verb === 'start' || (verb === 'release' && choice !== 'end');
		return drives && this.hardware ? SIMULATOR_ONLY : null;
	}

	// --- reading ------------------------------------------------------------------------------

	async sync(): Promise<void> {
		this.list = null;
		try {
			this.onStatus(await this.control.request<SeriesStatus>('series.status'));
			this.syncError = null;
		} catch (err) {
			this.syncError = toRefusal('Read the Series', err).message;
		}
	}

	private onStatus(s: SeriesStatus): void {
		const was = this.status;
		this.status = s;
		if (s.state === 'none' || was?.folder !== s.folder) this.entries = [];
		if (s.state !== 'none') void this.readRecord();
		if (!this.underWay && (this.list === null || was?.state !== s.state || was?.folder !== s.folder)) void this.readList();
	}

	/** The board is on screen: a model or a series may have been stored since it was last read. */
	opened(): void {
		if (this.connected && this.status && !this.underWay) void this.readList();
	}

	async readList(): Promise<void> {
		try {
			this.list = await this.control.request<SeriesList>('series.list');
		} catch {
			// The folder can still be typed, and the next change reads it again.
		}
	}

	/** Read the entries after the last one held. One read at a time; a change meanwhile reads again. */
	private readRecord(): Promise<void> {
		if (this.reading) {
			this.readAgain = true;
			return this.reading;
		}
		this.reading = this.readOn().finally(() => (this.reading = null));
		return this.reading;
	}

	private async readOn(): Promise<void> {
		do {
			this.readAgain = false;
			const folder = this.status?.folder;
			const after = this.entries.at(-1)?.seq ?? 0;
			try {
				const r = await this.control.request<SeriesRecord>('series.record', { after });
				if (this.status?.folder !== folder) this.readAgain = this.status?.state !== 'none';
				else if (r.entries.length) this.entries = [...this.entries, ...r.entries];
			} catch {
				// The next change, or the next connection, reads it again.
			}
		} while (this.readAgain);
	}

	/** A test's reference as issued and as tailored, or a refusal's words. */
	async curves(test: string): Promise<SeriesCurves | string> {
		try {
			return await this.control.request<SeriesCurves>('series.read', { test });
		} catch (err) {
			return toRefusal('Read the Curves', err).message;
		}
	}

	/** The loaded series whole, for its folder's place; null when it cannot be read. */
	async whole(): Promise<SeriesWhole | null> {
		try {
			return await this.control.request<SeriesWhole>('series.read');
		} catch (err) {
			this.refusal = toRefusal('Read the Series', err);
			return null;
		}
	}

	// --- what a person does -------------------------------------------------------------------

	setPath(path: string): void {
		this.refusal = null;
		this.path = path;
		try {
			this.local?.setItem(PATH_KEY, path);
		} catch {
			/* storage refused */
		}
	}

	setOperator(name: string): void {
		this.operator = name;
	}

	/** The draft for this stop or signature: what was typed for it before, or an empty one. */
	draftFor(of: string): SeriesDraft {
		if (this.draft.of !== of) this.draft = { of, ...EMPTY };
		return this.draft;
	}

	/** Told the name of a series the service has loaded; set by the shell, and never waited for. */
	onLoaded: ((name: string | null) => void) | null = null;

	load(path: string = this.path): Promise<boolean> {
		return this.act('Load', 'series.load', { path: path.trim() });
	}

	/** Make the series of the plan and load it. It signs nothing. */
	async build(): Promise<boolean> {
		if (this.busy !== null) return false;
		this.busy = 'Build the Series';
		this.refusal = null;
		this.note = null;
		let path: string;
		try {
			path = (await this.control.request<{ path: string }>('series.build', { plan: this.plan.wire() })).path;
		} catch (err) {
			this.refusal = toRefusal('Build the Series', err);
			return false;
		} finally {
			this.busy = null;
		}
		const done = await this.load(path);
		if (!done) await this.readList();
		return done;
	}

	/** What the setups' reading depends on: the tests and the station's channel table, and the whole plan once only its name is wanted. */
	readonly asks = $derived.by<string | null>(() => {
		const p = this.plan;
		if (!p.draft.tests.length) return null;
		const { name: _, notes: __, ...rest } = p.wire();
		return JSON.stringify([this.acq.server?.revision ?? null, this.list?.models.length ?? 0, p.named ? rest : p.draft.tests.map((t) => t.id)]);
	});

	/** Ask what would keep the plan from being built. With its name left out it is never built, only judged. */
	async judge(): Promise<void> {
		const of = this.asks;
		if (of === null || of === this.judging || of === this.judged?.of) return;
		this.judging = of;
		const plan = { ...this.plan.wire(), name: '' };
		const ids = this.plan.draft.tests.map((t) => t.id);
		const whole = this.plan.named;
		const stops: PlanStops = { of, tests: {}, plan: [], unread: null };
		try {
			await this.control.request('series.build', { plan });
			stops.unread = 'The control service did not say what it found';
		} catch (err) {
			const found = err instanceof RequestError && (err.reason as string) === 'bad_plan' ? err.detail?.problems : null;
			if (Array.isArray(found)) {
				for (const p of found as { step: number | null; reason: string; message: string }[]) {
					const id = p.step === null ? undefined : ids[p.step];
					if (id === undefined) {
						if (whole && p.reason !== 'no_name') stops.plan.push(p.message);
					} else if (whole || p.reason === 'would_stop' || p.reason === 'setup_not_read') {
						const who = `${plan.tests[p.step!].name}: `;
						const said = p.message.startsWith(who) ? p.message.slice(who.length) : p.message;
						(stops.tests[id] ??= []).push(said[0].toUpperCase() + said.slice(1));
					}
				}
			} else stops.unread = toRefusal('Check the Setups', err).message;
		}
		// A plan changed meanwhile is asked about by its own turn.
		if (this.judging === of) {
			this.judging = null;
			this.judged = stops;
		}
	}

	resume(folder: string): Promise<boolean> {
		return this.act('Open a Saved Series', 'series.load', { resume: folder });
	}

	/** Sign what `shown` holds: its digest, whatever has come to be signed since. */
	sign(shown: SeriesToSign, untouched: string | null): Promise<boolean> {
		return this.act('Sign', 'series.sign', { digest: shown.digest, operator: this.operator.trim(), ...said(untouched) });
	}

	/** Not to sign what `status.to_sign` holds: the whole, or one test of the second signature. */
	decline(test: string | null, reason: string): Promise<boolean> {
		const why = reason.trim();
		return this.act('Decline to Sign', 'series.decline', { operator: this.operator.trim(), ...(test ? { test } : {}), ...(why ? { reason: why } : {}) });
	}

	/** Put the loaded series down. It stays saved as it is, and drives nothing. */
	async unload(reason: string): Promise<boolean> {
		const why = reason.trim();
		const name = this.status?.name ?? 'The series';
		const by = this.operator.trim();
		const done = await this.act('Put the Series Down', 'series.unload', { operator: by, ...(why ? { reason: why } : {}) });
		if (done) this.note = `${name} was put down by ${by}. It drives nothing, and it is kept with the saved series.`;
		return done;
	}

	start(): Promise<boolean> {
		return this.act('Start the Series', 'series.start');
	}

	/** `proposal` is the agent's proposal the person takes, by its entry. */
	release(choice: SeriesChoice, reason: string, untouched: string | null, proposal: number | null = null): Promise<boolean> {
		const why = reason.trim();
		const operator = this.operator.trim();
		return this.act('Release the Stop', 'series.release', { choice, ...(why ? { reason: why } : {}), ...(operator ? { operator } : {}), ...(proposal === null ? {} : { proposal }), ...said(untouched) });
	}

	putAside(proposal: number, reason: string): Promise<boolean> {
		const why = reason.trim();
		return this.act('Put the Proposal Aside', 'series.put_aside', { proposal, operator: this.operator.trim(), ...(why ? { reason: why } : {}) });
	}

	/** Anybody's, at any time: it waits for no other act. */
	async stop(): Promise<boolean> {
		return this.act('Stop the Series', 'series.stop', {}, false);
	}

	dismissRefusal(): void {
		this.refusal = null;
	}

	private async act(verb: string, method: string, params: Record<string, unknown> = {}, exclusive = true): Promise<boolean> {
		if (exclusive) {
			if (this.busy !== null) return false;
			this.busy = verb;
		}
		this.refusal = null;
		this.note = null;
		try {
			const status = await this.control.request<SeriesStatus>(method, params);
			this.onStatus(status);
			if (method === 'series.load') this.onLoaded?.(status.name);
			if ('operator' in params) this.operator = '';
			return true;
		} catch (err) {
			this.refusal = toRefusal(verb, err);
			return false;
		} finally {
			if (exclusive) this.busy = null;
		}
	}
}

function said(untouched: string | null): { untouched?: { reason: string } } {
	return untouched === null ? {} : { untouched: { reason: untouched.trim() } };
}
