/**
 * A stored model in one test type's store: what is entered, what the control service said of it, and
 * the five verbs (`<prefix>.model.preview`, `load`, `check`, `acknowledge`, `store`). One class for
 * every test type that starts from a stored model; the store gives it a `ModelHost`, which is what
 * differs between them. The service holds the model, compares it and decides.
 *
 * A run never starts another way than the one chosen here: Start waits for the model that is entered
 * to be loaded, and a model the service still holds is removed before a run that identifies.
 */

import { untrack } from 'svelte';
import type { MimoModelLoadResult, MimoModelPreview, MimoModelPreviewResult, MimoModelStored, MimoModelStoreResult } from '$lib/protocol/mimo';
import { canonical } from '../mimo/mimoSetup';
import type { AcquireState } from '../store.svelte';
import { refusalFacts, type Refusal } from '../words';
import {
	comparedKey,
	defaultModelDraft,
	identityWhy,
	loadParams,
	loadWhy,
	MODE_WORDS,
	modelName,
	previewParams,
	previewWhy,
	nextWords,
	noMoreBursts,
	readModelDraft,
	readRecent,
	refusedWords,
	remember,
	saidByPreview,
	startAtLevelWhy,
	storeParams,
	VERDICT_WORDS,
	type ModelDraft,
	type ModelRunState,
	type ModelSaid,
	type ModelStatus,
	type RecentModel,
	type WhatNext
} from './model';

/** What differs between the test types that start from a stored model. */
export interface ModelHost {
	/** The methods' and the event's prefix: `mimo_random`, `random`, `mixed`, `twr`. */
	readonly prefix: string;
	/** Where the draft is kept across reloads. */
	readonly draftKey: string;
	readonly storage: Storage | null;
	/** False for a window that only watches: it keeps no draft. */
	readonly drafts: boolean;
	readonly acq: AcquireState;
	/** The run as the service last said it, with no live frame over it. */
	readonly status: ModelRunState | null;
	readonly connected: boolean;
	readonly isController: boolean;
	/** The setup is locked: a run is live. */
	readonly locked: boolean;
	/** Why the run and its model are another's to decide on, a test series' say, or null. Absent: they never are. */
	readonly heldFor?: string | null;
	readonly busy: string | null;
	readonly refusal: Refusal | null;
	/** The setup or the table on the screen is another than the one the service holds. */
	readonly setupDiffers: boolean;
	/** Why the setup cannot be applied now, or null. */
	readonly applyWhy: string | null;
	/** The setup's test article, which names the design when it is left blank. */
	readonly article: string;
	readonly drives: { index: number; description: string }[];
	/** The schedule is manual, so there is nothing for Start at Level to shorten. */
	readonly manual: boolean;
	/** The setup holds the run for a review after identification, and after a model is taken. */
	readonly review: boolean;
	/** The test type takes a model stored with one control only. */
	readonly oneControl: boolean;
	/** Where the source is chosen, and where the test article is entered: "on the Control tab". */
	readonly places: { source: string; article: string };
	/** The test type has Start at Level at all; TWR does not. */
	readonly startAtLevel: boolean;
	/** The check after the run is offered in Compare too. */
	readonly afterInCompare: boolean;
	/** `check` takes `recent`: the check made at the end of the last test in place of a burst. */
	readonly takesRecent: boolean;
	/** Why this run's identification cannot be stored, beyond what every test type asks, or null. */
	readonly storeWhy: string | null;
	/** Something the test type says beside the mode chosen, or null. */
	readonly modeNote: string | null;
	/** One request, with `busy` and the refusal set as the store sets them; null when refused. */
	act<R>(verb: string, method: string, params?: Record<string, unknown>): Promise<R | null>;
	/** Make the service hold this setup and table, configured and with no model. */
	applyForModel(): Promise<boolean>;
	/** The test type has a page of its own for the check and the store form: go there. Absent: they come over the plots. */
	show?(page: 'check' | 'store'): void;
	/** The test type's own Stop. */
	stop(): Promise<boolean>;
	/** A state object a verb answered with. */
	take(state: unknown): void;
	/** The service's newer word on the present run's model. */
	setModel(model: ModelStatus): void;
}

/** What the run's own actions read of a model. */
export interface ModelGate {
	/** The service holds a model and the operator chose to identify: Apply Setup removes it. */
	remove: boolean;
	/** Why Arm and Start wait for the model, or null. */
	startWhy: string | null;
	/** Why Proceed waits while the run holds for the check, or null. */
	proceedWhy: string | null;
}

export const NO_MODEL: ModelGate = { remove: false, startWhy: null, proceedWhy: null };

export const MODEL_VERBS = {
	preview: 'Preview Model',
	load: 'Load Model',
	check: 'Run the Check',
	recent: 'Use the Last Check',
	acknowledge: 'Acknowledge the Change',
	identify: 'Identify Instead',
	store: 'Store as a Model'
} as const;

/** The models stored or loaded on this computer's screens, for every test type: one list by storage. */
class RecentModels {
	list = $state<RecentModel[]>([]);
	constructor(private readonly storage: Storage | null) {
		this.list = readRecent(readKey(storage, RECENT_KEY));
	}
	add(m: RecentModel) {
		this.list = remember(this.list, m);
		writeKey(this.storage, RECENT_KEY, JSON.stringify(this.list));
	}
	/** A model met again on every reading of the run that stored it: it keeps its place in the list. */
	meet(m: RecentModel) {
		if (!this.list.some((x) => x.path === m.path)) this.add(m);
	}
	/** A test type's own list, of before there was one. */
	take(old: RecentModel[]) {
		for (const r of old.toReversed()) if (!this.list.some((x) => x.path === r.path)) this.add(r);
	}
}

const RECENT_KEY = 'hertzforge.acquire.models.recent.v1';
const RECENT = new WeakMap<Storage, RecentModels>();

export function recentModels(storage: Storage | null): RecentModels {
	if (!storage) return new RecentModels(null);
	const have = RECENT.get(storage) ?? new RecentModels(storage);
	RECENT.set(storage, have);
	return have;
}

export class StoredModel {
	/** What is entered to start from a stored model, or to store one. */
	draft = $state<ModelDraft>(defaultModelDraft());
	/**
	 * The reason given for saying nothing was touched since the model was measured, or null when
	 * nobody has said so. Never kept: it is said again for every run.
	 */
	untouched = $state<string | null>(null);
	/** Who says so: typed for that statement, and never kept either. */
	vouchedBy = $state('');
	/** The model this screen loaded: the run it is on, and what was sent, as a key. */
	private loaded = $state.raw<{ runId: string | null; key: string; hash: string; mode: ModelStatus['mode'] } | null>(null);
	/** What the service said of the model in the folder entered, and what it was asked with. */
	previewed = $state.raw<{ key: string; preview: MimoModelPreview } | null>(null);
	/** What the service last said of the setup against the model. */
	private said = $state.raw<ModelSaid | null>(null);
	private levelRefused = $state.raw<{ key: string; message: string } | null>(null);
	/** The model stored from a run. */
	private stored = $state.raw<{ runId: string | null; model: MimoModelStored } | null>(null);
	/** The hold on which the last check was asked for in place of a burst and refused. */
	private recentRefused = $state.raw<string | null>(null);
	/** The page opened over the run's plots: the check, or the store form. */
	page = $state<'check' | 'store' | null>(null);
	/** When the service last said how far the burst is, on this screen's clock, ms. */
	private heardAt = $state(0);
	/** Models stored or loaded before, on any test type's screen. */
	readonly recents: RecentModels;

	constructor(readonly host: ModelHost) {
		const kept = readKey(host.storage, host.draftKey);
		this.draft = readModelDraft(kept);
		this.recents = recentModels(host.storage);
		this.recents.take(readRecent(kept));
		host.acq.control.on(`${host.prefix}.model`, (d) => {
			const ev = d as unknown as { run_id?: string | null; model?: ModelStatus | null };
			const s = this.host.status;
			if (!s || !ev.model || s.run_id !== ev.run_id) return;
			this.host.setModel(ev.model);
			this.heardAt = performance.now();
			this.adopt({ ...s, model: ev.model });
		});
	}

	/** Keep the draft across reloads. Called inside the store's own effect root. */
	watch() {
		$effect(() => {
			const text = JSON.stringify($state.snapshot(this.draft));
			untrack(() => writeKey(this.host.storage, this.host.draftKey, text));
		});
	}

	// ---- the run ------------------------------------------------------------------------------

	get status(): ModelRunState | null {
		return this.host.status;
	}

	/** The run's model, as the service has it. */
	get model(): ModelStatus | null {
		return this.status?.model ?? null;
	}

	/** The run holds for the check, or for a person after it. */
	get holding(): boolean {
		return this.status?.phase === 'model_check';
	}

	/** The check burst is playing. */
	get playing(): boolean {
		return this.status?.phase === 'check_burst';
	}

	/** The model the service holds for the next run; not a finished run's. */
	get current(): ModelStatus | null {
		return this.status?.state === 'finished' ? null : this.model;
	}

	/** The run changed state. Called by the store for every state it takes. */
	onState(was: ModelRunState | null, s: ModelRunState) {
		this.heardAt = performance.now();
		this.adopt(s);
		if (was?.run_id !== s.run_id) {
			this.recentRefused = null;
			if (this.page === 'check' || s.state === 'configured') this.page = null;
		}
		const checking = s.phase === 'model_check' || s.phase === 'check_burst';
		const before = was?.run_id === s.run_id && (was?.phase === 'model_check' || was?.phase === 'check_burst');
		// The check is what the run waits for: its page comes over the empty plots, and leaves when the run goes on.
		if (checking && !before) this.show('check');
		else if (!checking && before && s.state === 'running' && this.page === 'check') this.page = null;
	}

	/** This screen started the run: the next one's setup is another moment's, and is said again. */
	started() {
		this.untouched = null;
		this.vouchedBy = '';
		this.said = null;
		this.previewed = null;
		this.levelRefused = null;
		if (this.draft.mode === 'start_at_level') this.draft.mode = 'compare';
	}

	/** Bring the check or the store form up. */
	show(page: 'check' | 'store') {
		if (this.host.show) this.host.show(page);
		else this.page = page;
	}

	/** Seconds left of the burst that plays: the service's word, less the time since. */
	secondsLeft(now: number): number {
		return Math.max(0, (this.model?.playing?.seconds_left ?? 0) - (now - this.heardAt) / 1000);
	}

	/** What the run does once it goes on: its schedule, and whether it stops first for a review. */
	get next(): WhatNext {
		return { levels: this.status?.levels_db ?? [], manual: this.host.manual, review: this.host.review };
	}

	/** What follows the check by itself, before it is run. */
	get afterCheck(): string {
		return `If the response is the model's, ${nextWords(this.next, this.model?.mode === 'start_at_level')} If it is not, the run stops for a person with nothing driven.`;
	}

	/** Holds on this setup a run that identifies by itself is told of: nothing holds it. */
	get besideStart() {
		const s = this.status;
		if (!s || s.state === 'finished' || (this.model && this.model.mode !== 'compare')) return [];
		// A hold the run itself waits for is on its own page.
		return s.open_holds ?? (s.setup_hold?.waiting ? [] : (s.setup_hold?.open_holds ?? []));
	}

	/** What the run's own actions wait on. */
	get gate(): ModelGate {
		return { remove: this.toRemove, startWhy: this.startWhy, proceedWhy: this.holding ? this.holdWhy : null };
	}

	/** What a run that holds for the check waits for, in a line. */
	get holdWhy(): string {
		switch (this.model?.waiting) {
			case 'acknowledge':
				return 'The check of the stored model holds the run for a person. Stop the run, or go on with a reason.';
			case 'identify':
				return `${noMoreBursts(this.status?.model)}. Let the run identify instead, or stop it.`;
			default:
				return 'The run holds for the check of the stored model. Nothing plays until it is run.';
		}
	}

	// ---- choosing and loading -----------------------------------------------------------------

	private get driveChannels(): number[] {
		return this.host.drives.map((d) => d.index);
	}

	private get load_() {
		return loadParams(this.draft, this.untouched, this.vouchedBy, this.driveChannels, this.host.afterInCompare);
	}

	/** The service holds a model for the next run and the operator chose to identify. */
	get toRemove(): boolean {
		return this.status?.state === 'configured' && !!this.model && this.draft.source === 'identify';
	}

	/** What is entered differs from what the model on the service was loaded with. */
	get stale(): boolean {
		const l = this.loaded;
		return !!this.model && !!l && l.runId === this.status?.run_id && l.key !== canonical(this.load_);
	}

	/** What is entered differs from what the preview shown was asked with. */
	get previewStale(): boolean {
		return !!this.previewed && this.previewed.key !== canonical(previewParams(this.draft, this.untouched, this.driveChannels));
	}

	/** Another folder: nothing seen of the last one is said of it, its hash least of all. */
	setPath(path: string) {
		if (path === this.draft.path) return;
		this.draft.path = path;
		this.draft.hash = '';
		this.previewed = null;
	}

	/** Why the model cannot be previewed, or null. It is open to a screen that is not in control. */
	get previewWhy(): string | null {
		if (this.host.locked) return 'A model is chosen before the run starts.';
		if (!this.host.connected) return 'The control service is not connected.';
		return (this.host.busy ? `Waiting for ${this.host.busy}.` : null) ?? previewWhy(this.draft, this.untouched);
	}

	/** Ask what the model in the folder is and what a load of it would answer. Nothing is loaded. */
	async preview(): Promise<boolean> {
		if (this.previewWhy) return false;
		const params = previewParams(this.draft, this.untouched, this.driveChannels);
		const key = canonical(params);
		const res = await this.act<MimoModelPreviewResult>(MODEL_VERBS.preview, 'preview', params);
		// The folder was changed while it was read: the answer is another folder's.
		if (this.draft.path.trim() !== params.path) return false;
		this.previewed = res ? { key, preview: res.preview } : null;
		this.draft.hash = res?.preview.content_hash ?? '';
		this.levelRefused = null;
		// Compared now, with what was sent; what is entered since then is not what the answer is about.
		const compared = comparedKey({ ...params, content_hash: this.draft.hash, mode: 'step' });
		this.said = res ? saidByPreview(res.preview, compared) : null;
		return res !== null;
	}

	/** Why Arm and Start wait for the model, or null. */
	get startWhy(): string | null {
		if (this.toRemove) return 'The service holds a stored model for this run. Apply the setup again to identify instead.';
		if (this.draft.source !== 'model' || this.status?.state !== 'configured') return null;
		if (!this.model) return `Load the stored model first, ${this.host.places.source}.`;
		return this.stale ? `What is entered for the stored model has changed since it was loaded. Load it again, ${this.host.places.source}.` : null;
	}

	/** Where the identification comes from, for the setup's summary. */
	get sourceWords(): string {
		if (this.draft.source !== 'model') return 'Measured in this run';
		return this.current ? `Stored model, ${MODE_WORDS[this.current.mode].label}` : 'Stored model, not loaded yet';
	}

	/** What the setup still lacks before a run, for the setup's own list; null when nothing. */
	get missing(): string | null {
		if (this.draft.source !== 'model') return null;
		if (!this.current) return `load the stored model, ${this.host.places.source}.`;
		return this.stale ? `load the stored model again, ${this.host.places.source}: what is entered has changed since.` : null;
	}

	/** Hold this setup on the service, then compare the model with it. A finished run is cleared, so it is asked for. */
	async applyAndPreview(): Promise<boolean> {
		if (this.previewWhy || this.applyWhy) return false;
		return (await this.host.applyForModel()) && this.preview();
	}

	get applyWhy(): string | null {
		return this.seatWhy('apply the setup') ?? this.host.applyWhy;
	}

	/** What the article on the station lacks by name, or null: the service compares nothing without it. */
	get unnamed(): string | null {
		return identityWhy(this.draft.identity, this.host.article, this.host.places.article);
	}

	/** Why Start at Level cannot be chosen, or null. The service decides it. */
	get startAtLevelWhy(): string | null {
		return startAtLevelWhy({ said: this.said, key: comparedKey(this.load_), manual: this.host.manual, refused: this.levelRefused, unnamed: this.unnamed });
	}

	/** The setup on this screen, or the channel table, is not what the service would load onto. */
	get setupDiffers(): boolean {
		return this.host.setupDiffers || !!this.previewed?.preview.comparison?.table_changed;
	}

	/** A load is made onto the setup and the table the service holds: whether these go first. */
	get applyBeforeLoad(): boolean {
		return this.status?.state !== 'configured' || this.setupDiffers;
	}

	private seatWhy(verb: string): string | null {
		if (!this.host.connected) return 'The control service is not connected.';
		if (!this.host.isController) return `Take control to ${verb}.`;
		return this.host.busy ? `Waiting for ${this.host.busy}.` : null;
	}

	get loadWhy(): string | null {
		if (this.host.locked) return 'A model is loaded before the run starts.';
		const own = this.seatWhy('load a model') ?? loadWhy(this.draft, this.untouched, this.vouchedBy, this.host.article, this.host.places.article);
		if (own) return own;
		if (this.draft.mode === 'start_at_level' && this.startAtLevelWhy) return this.startAtLevelWhy;
		if (this.refusedWhy) return this.refusedWhy;
		return this.applyBeforeLoad ? this.host.applyWhy : null;
	}

	/**
	 * What the comparison shown says a load in the mode chosen is refused with, or null. The load
	 * would apply the setup first and clear a finished run, for nothing.
	 */
	get refusedWhy(): string | null {
		const p = this.previewed?.preview;
		if (!p?.comparison || this.previewStale || this.setupDiffers) return null;
		const r = p.modes[this.draft.mode].refusal;
		const own = r && r.reason !== 'wrong_state' ? [r.message, ...refusalFacts(r.reason, undefined)].join(' ') : null;
		// Compare uses nothing of the model, so a model that cannot stand in is no reason there.
		return (this.draft.mode === 'compare' ? null : refusedWords(p.comparison, this.host.acq.rows, this.host.oneControl)) ?? own;
	}

	/** Load the model entered, after the setup and the table when the service does not hold them. */
	async load(): Promise<boolean> {
		if (this.loadWhy) return false;
		if (this.applyBeforeLoad && !(await this.host.applyForModel())) return false;
		const params = this.load_;
		const compared = comparedKey(params);
		const res = await this.act<MimoModelLoadResult>(MODEL_VERBS.load, 'load', params);
		if (!res) {
			const r = this.host.refusal;
			if (r?.reason === 'start_at_level_refused') this.levelRefused = { key: compared, message: r.message };
			return false;
		}
		const m = res.model as ModelStatus;
		this.levelRefused = null;
		this.said = { key: compared, setup: m.identity.setup, because: m.identity.not_same_because };
		// Before the model is shown: a load of this screen's own is not another client's.
		this.loaded = { runId: this.status?.run_id ?? null, key: canonical(params), hash: m.content_hash, mode: m.mode };
		this.host.setModel(m);
		this.recents.add({ path: m.path, name: modelName(m) });
		return true;
	}

	/** Choose a model stored or loaded here before, and look at what its folder holds now. */
	async useRecent(path: string) {
		const r = this.recents.list.find((m) => m.path === path);
		if (!r || this.host.locked) return;
		this.setPath(r.path);
		await this.preview();
	}

	/** A model another client loaded, or one loaded before a reload: the choice shown is the service's. */
	private adopt(s: ModelRunState) {
		const m = s.model;
		if (this.host.heldFor || !m || s.state !== 'configured' || !this.host.drafts || this.host.busy === MODEL_VERBS.load) return;
		const l = this.loaded;
		if (l && l.runId === s.run_id && l.hash === m.content_hash && l.mode === m.mode) return;
		if (m.path !== this.draft.path) this.previewed = null;
		this.draft = { ...this.draft, source: 'model', path: m.path, hash: m.content_hash, mode: m.mode, level_db: m.level.asked_db, check_after: m.check_after };
		this.untouched = m.declared_by?.reason ?? null;
		this.said = { key: comparedKey(this.load_), setup: m.identity.setup, because: m.identity.not_same_because };
		this.loaded = { runId: s.run_id, key: canonical(this.load_), hash: m.content_hash, mode: m.mode };
	}

	// ---- the check ----------------------------------------------------------------------------

	/** Why the check waits, or null while the run holds for it. */
	get checkWhy(): string | null {
		if (this.host.heldFor) return this.host.heldFor;
		if (!this.holding) return 'The check is asked for while the run holds for it.';
		const m = this.model;
		if (m?.waiting === 'acknowledge') return "Another check does not take the place of a person's reason. Go on with one, or stop the run.";
		if (m && m.bursts.left === 0) return 'This run has played every check burst it may. Let it identify instead, or stop it and find out why the check gives no verdict.';
		return this.seatWhy('run the check');
	}

	/** Why the last check cannot stand for a burst, or null when it can be asked. */
	get recentWhy(): string | null {
		if (this.recentRefused !== null && this.recentRefused === this.status?.run_id) return 'The service would not take the last check for this run. Run the check.';
		const last = this.model?.history.last;
		if (this.checkWhy) return this.checkWhy;
		if (last?.kind !== 'after_test') return 'No check was made after the last test, so there is none to use. Run the check.';
		return ['current', 'drifted', 'compared_only'].includes(last.verdict) ? null : `The last check read ${VERDICT_WORDS[last.verdict].word}, so it cannot stand for this one. Run the check.`;
	}

	/** Play the check burst. The reading comes with the service's next word on the model. */
	async check(): Promise<boolean> {
		if (this.checkWhy) return false;
		const res = await this.act<unknown>(MODEL_VERBS.check, 'check');
		if (res) this.host.take(res);
		return res !== null;
	}

	/** Take the check made at the end of the last test in place of a burst. The service allows it or refuses. */
	async useLastCheck(): Promise<boolean> {
		if (this.recentWhy) return false;
		const run = this.status?.run_id ?? null;
		const res = await this.act<unknown>(MODEL_VERBS.recent, 'check', { recent: true });
		if (res) this.host.take(res);
		else if (this.host.refusal?.reason === 'no_recent_check') this.recentRefused = run;
		return res !== null;
	}

	/** The run holds for a person: past a reading, or to identify in its own way. */
	private get needsReason(): boolean {
		const w = this.model?.waiting;
		return w === 'acknowledge' || w === 'identify';
	}

	/** Why the run cannot be let go on past its check, or null while it waits for a person's reason. */
	get acknowledgeWhy(): string | null {
		if (this.host.heldFor) return this.host.heldFor;
		if (!this.holding || !this.needsReason) return 'The run does not wait for a reason.';
		return this.seatWhy('go on past the check');
	}

	/** Go on after a check that holds the run for a person, with a person's reason under the name typed for it. */
	async acknowledge(name: string, reason: string): Promise<boolean> {
		if (!name.trim() || !reason.trim() || this.acknowledgeWhy) return false;
		const res = await this.act<unknown>(this.model?.waiting === 'identify' ? MODEL_VERBS.identify : MODEL_VERBS.acknowledge, 'acknowledge', { reason: reason.trim(), operator: name.trim() });
		if (res) this.host.take(res);
		return res !== null;
	}

	// ---- storing ------------------------------------------------------------------------------

	/** Why this run has nothing to store, whatever is entered, or null. */
	get nothingToStore(): string | null {
		const s = this.status;
		if (this.model?.held) return 'This run holds a stored model and measured no identification of its own, so there is nothing new to store.';
		if (s?.state !== 'finished' && s?.phase !== 'awaiting_review') return 'A model is stored from an identification, once the run holds for review or has ended.';
		return this.host.storeWhy;
	}

	/** Why this run's identification cannot be stored now, or null. */
	get storeWhy(): string | null {
		const own = this.nothingToStore ?? this.seatWhy('store a model');
		if (own) return own;
		if (!this.draft.store_path.trim()) return 'Give a new folder for the model.';
		return identityWhy(this.draft.identity, this.host.article, this.host.places.article);
	}

	/** The model stored from the present run, or null. */
	get storedHere(): MimoModelStored | null {
		return this.stored && this.stored.runId === this.status?.run_id ? this.stored.model : null;
	}

	/** Store this run's identification as a model in a new folder. */
	async store(): Promise<boolean> {
		if (this.storeWhy) return false;
		const runId = this.status?.run_id ?? null;
		const res = await this.act<MimoModelStoreResult>(MODEL_VERBS.store, 'store', storeParams(this.draft, this.driveChannels));
		if (!res) return false;
		this.stored = { runId, model: res.model };
		this.recents.add({ path: res.model.path, name: modelName(res.model) });
		return true;
	}

	private act<R>(verb: string, method: string, params: object = {}): Promise<R | null> {
		return this.host.act<R>(verb, `${this.host.prefix}.model.${method}`, params as Record<string, unknown>);
	}
}

function readKey(storage: Storage | null, key: string): string | null {
	try {
		return storage?.getItem(key) ?? null;
	} catch {
		return null;
	}
}

function writeKey(storage: Storage | null, key: string, value: string) {
	try {
		storage?.setItem(key, value);
	} catch {
		/* storage refused; the draft just does not persist */
	}
}
