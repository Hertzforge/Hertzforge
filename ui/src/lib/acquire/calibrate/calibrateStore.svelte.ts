/**
 * Station calibration's working state, against the control service's `calibrate.*` methods
 * (schema/PROTOCOL.md, "Station Calibration").
 *
 * The station and the seat are the service's and shared with every test type; this store keeps
 * the operator's setup (the mode, the meter, the operator's name), the plan the service showed, the
 * run's state as the service sends it, the station's records, and the verbs. The service holds every
 * protection: it opens nothing before the acknowledgment, keeps the station at zero while a person
 * acts, and refuses the acknowledgment and the review to an agent.
 */
import type { CalibrationRecordAnswer } from './calibrateResults';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import {
	CALIBRATE_TOPICS,
	isCalibrateRun,
	type CalibrateChoices,
	type CalibrateMode,
	type CalibratePlanResult,
	type CalibrateRecords,
	type CalibrateRun,
	type CalibrateSetup,
	type CalibrateState
} from '$lib/protocol/calibrate';
import { toRefusal, type Refusal } from '../words';

const SETUP_KEY = 'hertzforge.acquire.calibrate.setup.v1';

/** The operator's setup, as typed. */
export interface CalibrateDraft {
	mode: CalibrateMode;
	meter: string;
	operator: string;
	source: string;
	ambient_c: string;
	warm_up_min: string;
}

export function defaultDraft(): CalibrateDraft {
	return { mode: 'calibrate', meter: '', operator: '', source: '', ambient_c: '', warm_up_min: '' };
}

/** A draft from what was kept, with anything missing or wrong at its default. */
export function loadDraft(raw: string | null): CalibrateDraft {
	const d = defaultDraft();
	if (!raw) return d;
	try {
		const o = JSON.parse(raw) as Partial<CalibrateDraft>;
		const mode = o.mode === 'verify' || o.mode === 'quick_check' || o.mode === 'calibrate' ? o.mode : d.mode;
		const text = (v: unknown) => (typeof v === 'string' ? v : '');
		return { mode, meter: text(o.meter), operator: text(o.operator), source: text(o.source), ambient_c: text(o.ambient_c), warm_up_min: text(o.warm_up_min) };
	} catch {
		return d;
	}
}

function number(text: string): number | null {
	const t = text.trim();
	if (t === '') return null;
	const v = Number(t);
	return Number.isFinite(v) ? v : null;
}

/** The setup as the service takes it: blanks left out. */
export function toSetup(d: CalibrateDraft): CalibrateSetup {
	const out: CalibrateSetup = { mode: d.mode };
	if (d.meter.trim()) out.meter = d.meter.trim();
	if (d.source.trim()) out.source = d.source.trim();
	if (d.operator.trim()) out.operator = d.operator.trim();
	const a = number(d.ambient_c);
	if (a !== null) out.ambient_c = a;
	const w = number(d.warm_up_min);
	if (w !== null) out.warm_up_min = w;
	return out;
}

/** Why the draft cannot be sent as it is, or null. */
export function draftProblem(d: CalibrateDraft): string | null {
	if (d.mode !== 'quick_check' && !d.operator.trim()) return 'A calibration or a verification names its operator, for the record.';
	if (d.ambient_c.trim() && number(d.ambient_c) === null) return 'The ambient temperature is a number of degrees Celsius.';
	if (d.warm_up_min.trim() && number(d.warm_up_min) === null) return 'The warm-up is a number of minutes.';
	return null;
}

function storage(): Storage | null {
	try {
		return typeof window === 'undefined' ? null : window.localStorage;
	} catch {
		return null;
	}
}

/** The part of the service client the store uses. */
export type CalibrateClient = Pick<ServiceClient, 'request' | 'on'>;

export class CalibrateStore {
	draft = $state<CalibrateDraft>(defaultDraft());
	status = $state.raw<CalibrateState | null>(null);
	plan = $state.raw<CalibratePlanResult | null>(null);
	records = $state.raw<CalibrateRecords | null>(null);
	/** The record whose results are open. */
	shown = $state.raw<CalibrationRecordAnswer | null>(null);
	/** The meters and outputs to choose from, or null before the first scan. */
	choices = $state.raw<CalibrateChoices | null>(null);
	busy = $state<string | null>(null);
	refusal = $state.raw<Refusal | null>(null);
	syncError = $state<string | null>(null);

	private readonly local: Storage | null;

	constructor(
		readonly control: CalibrateClient,
		options: { local?: Storage | null } = {}
	) {
		this.local = options.local === undefined ? storage() : options.local;
		try {
			this.draft = loadDraft(this.local?.getItem(SETUP_KEY) ?? null);
		} catch {
			this.draft = defaultDraft();
		}
		this.control.on(CALIBRATE_TOPICS.state, (d) => {
			this.status = d as unknown as CalibrateState;
		});
	}

	/** The run the service holds, or null. */
	get run(): CalibrateRun | null {
		return isCalibrateRun(this.status) ? this.status : null;
	}

	get isLive(): boolean {
		const s = this.run?.state;
		return s === 'running' || s === 'measuring';
	}

	/** Keep the draft for the next session. */
	keep(): void {
		try {
			this.local?.setItem(SETUP_KEY, JSON.stringify(this.draft));
		} catch {
			/* storage refused; the draft just does not persist */
		}
	}

	async sync(): Promise<void> {
		try {
			const [s, r] = await Promise.all([
				this.control.request<CalibrateState>('calibrate.state'),
				this.control.request<CalibrateRecords>('calibrate.records')
			]);
			this.status = s;
			this.records = r;
			this.syncError = null;
		} catch (err) {
			this.syncError = toRefusal('Read the control service', err).message;
		}
	}

	private async act<T>(verb: string, method: string, params: Record<string, unknown> = {}): Promise<T | null> {
		this.busy = verb;
		this.refusal = null;
		try {
			const r = await this.control.request<T>(method, params);
			return r;
		} catch (err) {
			this.refusal = toRefusal(verb, err);
			return null;
		} finally {
			this.busy = null;
		}
	}

	private take(s: CalibrateState | null): boolean {
		if (s === null) return false;
		this.status = s;
		return true;
	}

	/** Look for the meters and outputs, and drop a kept choice that is no longer there. */
	async scan(): Promise<boolean> {
		const c = await this.act<CalibrateChoices>('Scan', 'calibrate.choices');
		if (!c || !Array.isArray(c.meters)) return false;
		this.choices = c;
		if (!c.meters.some((m) => m.name === this.draft.meter)) {
			const only = !c.bench_meter && c.meters.length === 1 ? c.meters[0].name : '';
			this.draft.meter = only;
		}
		// The first output is the blank choice.
		if (!c.outputs.slice(1).includes(this.draft.source)) this.draft.source = '';
		return true;
	}

	/** The steps a calibration would take, without opening the station. */
	async showPlan(): Promise<boolean> {
		const p = await this.act<CalibratePlanResult>('Show the Plan', 'calibrate.plan', { ...toSetup(this.draft) });
		this.plan = p;
		return p !== null;
	}

	/** Configure the run and start it: it waits on its first step. */
	async begin(): Promise<boolean> {
		this.keep();
		const c = await this.act<CalibrateState>('Configure', 'calibrate.configure', { ...toSetup(this.draft) });
		if (!this.take(c)) return false;
		return this.take(await this.act<CalibrateState>('Start', 'calibrate.start'));
	}

	async acknowledge(statements: string[]): Promise<boolean> {
		return this.take(await this.act<CalibrateState>('Acknowledge', 'calibrate.acknowledge', { statements }));
	}

	async confirm(): Promise<boolean> {
		return this.take(await this.act<CalibrateState>('Connected', 'calibrate.confirm'));
	}

	async limits(product: string, pctReading: number, pctRange: number): Promise<boolean> {
		return this.take(
			await this.act<CalibrateState>('Enter the Limits', 'calibrate.limits', { product, pct_reading: pctReading, pct_range: pctRange })
		);
	}

	async review(accept: boolean): Promise<boolean> {
		return this.take(await this.act<CalibrateState>(accept ? 'Accept the Corrections' : 'Decline the Corrections', 'calibrate.review', { accept }));
	}

	/** A manual meter's value, entered through the instrument. */
	async enterReading(value: number): Promise<boolean> {
		const meter = this.draft.meter.trim();
		if (!meter) return false;
		const r = await this.act<unknown>('Enter the Reading', 'instrument.action', { instrument: meter, command: 'enter', args: { value } });
		return r !== null;
	}

	async stop(): Promise<boolean> {
		return this.take(await this.act<CalibrateState>('Stop', 'calibrate.stop'));
	}

	async abort(): Promise<boolean> {
		return this.take(await this.act<CalibrateState>('Abort', 'calibrate.abort'));
	}

	/** Forget an ended run, and read the records again. */
	async clear(): Promise<boolean> {
		const ok = this.take(await this.act<CalibrateState>('New Calibration', 'calibrate.clear'));
		if (ok) await this.loadRecords();
		return ok;
	}

	async loadRecords(): Promise<void> {
		const r = await this.act<CalibrateRecords>('Read the Records', 'calibrate.records');
		if (r) this.records = r;
	}

	/** One record whole, to look at, print or save. */
	async readRecord(record_id: string): Promise<CalibrationRecordAnswer | null> {
		return (await this.act<CalibrationRecordAnswer>('Read the Record', 'calibrate.record', { record_id })) ?? null;
	}

	/** Show a record's results, or put them away. */
	async show(record_id: string | null): Promise<void> {
		this.shown = record_id === null ? null : await this.readRecord(record_id);
	}
}
