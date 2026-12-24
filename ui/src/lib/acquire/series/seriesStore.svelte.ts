/**
 * The Series board's working state, against the control service's `series.*` methods
 * (schema/PROTOCOL.md, "Series Run by Rules").
 *
 * The service runs the series and decides; this store holds what it says, keeps the record up to
 * date beside it, and sends what a person does. A signature sends the digest that is on the screen,
 * so what is signed is what was shown. The station and the controller seat are the Acquire store's.
 */

import type { ServiceClient } from '$lib/protocol/client.svelte';
import { SERIES_TOPIC, type SeriesChoice, type SeriesDecision, type SeriesRecord, type SeriesStatus, type SeriesStep, type SeriesToSign } from '$lib/protocol/series';
import type { AcquireState } from '../store.svelte';
import { toRefusal, type Refusal } from '../words';
import { obj, str } from './seriesWords';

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

export class SeriesStore {
	readonly control: ServiceClient;
	private readonly local: Storage | null;

	status = $state.raw<SeriesStatus | null>(null);
	/** The record of decisions, in order. */
	entries = $state.raw<SeriesDecision[]>([]);
	/** The folder a prepared series is loaded from, as typed. */
	path = $state('');
	busy = $state<string | null>(null);
	refusal = $state.raw<Refusal | null>(null);
	syncError = $state<string | null>(null);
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

	// --- reading ------------------------------------------------------------------------------

	async sync(): Promise<void> {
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

	// --- what a person does -------------------------------------------------------------------

	setPath(path: string): void {
		this.path = path;
		try {
			this.local?.setItem(PATH_KEY, path);
		} catch {
			/* storage refused */
		}
	}

	load(): Promise<boolean> {
		return this.act('Load', 'series.load', { path: this.path.trim() });
	}

	resume(folder: string): Promise<boolean> {
		return this.act('Open a Saved Series', 'series.load', { resume: folder });
	}

	/** Sign what `shown` holds: its digest, whatever has come to be signed since. */
	sign(shown: SeriesToSign, untouched: string | null): Promise<boolean> {
		return this.act('Sign', 'series.sign', { digest: shown.digest, ...said(untouched) });
	}

	start(): Promise<boolean> {
		return this.act('Start the Series', 'series.start');
	}

	release(choice: SeriesChoice, reason: string, untouched: string | null): Promise<boolean> {
		const why = reason.trim();
		return this.act('Release the Stop', 'series.release', { choice, ...(why ? { reason: why } : {}), ...said(untouched) });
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
		try {
			this.onStatus(await this.control.request<SeriesStatus>(method, params));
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
