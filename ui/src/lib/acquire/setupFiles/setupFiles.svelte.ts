/**
 * The shared setup bar's state, one per test screen: Save Setup (the draft into the open project),
 * Open Setup (a saved setup from the project) and Open Setup From Run (the setup a run's record
 * in the project holds).
 *
 * Opening fills the draft and nothing else. A setup for another module or protocol is refused
 * before the draft is touched; one made with a different channel table, or one the draft cannot
 * hold exactly, waits for the operator with every difference named. Once in the draft it is
 * checked by the control service's dry run as an edit is, and the service's refusals are shown
 * in its own words. Nothing here applies, arms or starts anything.
 */

import { sameKey } from '../setup';
import { BEFORE_SEED } from '../tableHome';
import { PROTOCOL, type ChannelRow, type ProjectSummary } from '$lib/protocol/types';
import { canonical, carried, MODULE_TITLES, vetSetup, type SetupListing, type SetupModule, type SetupOrigin, type TestSetupObject, type Vetting } from './setupFile';
import type { SetupHost } from './setupHosts';
import { issuedWords, revisionsOf } from '$lib/project/issued';
import { applySets, controlsWithoutLimits, markOf, namesLeft, SEED_MODULES, seedList, tableChanges, tableToSet, typedMatches, vetSeed, type SeedAnswer, type SeedList, type SeedOffer, type SeedTable, type SeedVetting } from './seed';
import type { SetupOriginState } from './setupOrigin.svelte';

/** The analysis service's client, or anything that answers as it does. */
export interface AnalysisClient {
	readonly isOpen: boolean;
	request<R = Record<string, unknown>>(method: string, params?: Record<string, unknown>, options?: { timeoutMs?: number }): Promise<R>;
}

/** The open project, as the shell keeps it. */
export interface ProjectSink {
	readonly summary: ProjectSummary | null;
	apply(summary: ProjectSummary): void;
}

export interface Note {
	tone: 'pass' | 'warn' | 'info';
	text: string;
	/** Of a draft just filled: the run the test had then, '' for none. That nothing is applied is said until it has another. */
	filledOver?: string;
	/** What is said after it while the project has not been saved. */
	unsaved?: string;
}

/** What is said of a draft just filled, until it is applied. */
const NOT_APPLIED = 'Nothing is applied or armed: the control service checks it as it checks a typed setup, and it is applied only when you apply it.';

/** A seed read and vetted, waiting for the operator: what it changes, and its protective numbers to type. */
export interface PendingSeed {
	name: string;
	answer: SeedAnswer;
	vetting: SeedVetting;
	/** What the operator has typed for each protective number, by its path. */
	typed: Record<string, string>;
	/** What it was read with, to read it again on other lines. */
	options: SeedOptions;
	/** The station's channel table it was matched to, as a key; it is taken into no other. */
	table: string;
}

/** What an object with several curves is read at, and the lines it is asked for on. */
export interface SeedOptions {
	channel?: string;
	record?: number;
	tones?: string;
	lines?: { fs_hz: number; n_pts: number };
}

/** A seed for several controls whose channel table is not the station's: the table is applied first. */
export interface PendingTable {
	name: string;
	options: SeedOptions;
	table: SeedTable;
	/** The station's table it was compared to, as a key. */
	from: string;
	/** What applying it changes, a line for each channel. */
	changes: string[];
	/** Each control it makes that has no abort limits, in words. */
	noLimits: string[];
	/** What the seed says, to name the specification and each control's channel before the table is applied. */
	answer: SeedAnswer;
}

/** The station as it was before a seed's channel table, kept until the seed is taken. */
interface FormerTable {
	rows: ChannelRow[];
	/** The table the seed applied, as a key. */
	applied: string;
	seedControls: number[];
	/** It was not itself an earlier seed's table nobody had applied. */
	own: boolean;
}

/** A setup read and vetted, waiting for the operator to see its differences. */
export interface Pending {
	name: string;
	setup: TestSetupObject;
	origin: SetupOrigin;
	vetting: Vetting;
}

/**
 * The channel table as what a seed's values rest on: which channel is which, whatever abort limits
 * its rows have. Limits typed before the seed is taken move none of its values.
 */
const withoutAborts = (rows: ChannelRow[] | null): string => canonical(rows?.map((r) => ({ ...r, abort: null })) ?? null);

function words(err: unknown): string {
	return err instanceof Error ? err.message : String(err);
}

export class SetupFiles {
	listing = $state.raw<SetupListing | null>(null);
	pending = $state.raw<Pending | null>(null);
	/** Why the last setup asked for was not opened, in words. */
	refused = $state<string | null>(null);
	note = $state.raw<Note | null>(null);
	busy = $state<string | null>(null);
	saveName = $state('');
	saveNotes = $state('');
	/** The saved setup a save would replace, waiting for the operator's word. */
	replacing = $state<string | null>(null);
	/** What the open project offers this screen as seeds. */
	seedOffers = $state.raw<SeedOffer[] | null>(null);
	seedPending = $state<PendingSeed | null>(null);
	/** The channel table a seed needs, waiting for the operator. */
	tablePending = $state.raw<PendingTable | null>(null);
	/** What was there before the channel table of a seed not yet taken. */
	private former = $state.raw<FormerTable | null>(null);
	/** The seed being read, by its name. */
	reading = $state<string | null>(null);
	/** Counts the seeds asked for: an answer to one put away is dropped. */
	private turn = 0;
	/** The test screens that take each specification this one does not, by its name. */
	seedScreens = $state.raw<ReadonlyMap<string, SetupModule[]>>(new Map());

	constructor(
		readonly host: SetupHost,
		private readonly analysis: AnalysisClient,
		private readonly project: ProjectSink,
		readonly origin: SetupOriginState
	) {}

	/** The test's run, by its id; '' for none. */
	private get runNow(): string {
		return (this.host.store as { run?: { run_id?: string | null } | null }).run?.run_id ?? '';
	}

	/** The note as it is true now: a setup applied since the draft was filled is not said to be unapplied. */
	get said(): Note | null {
		const note = this.note;
		if (note?.unsaved && this.project.summary?.modified) return { ...note, text: `${note.text} ${note.unsaved}` };
		if (note?.filledOver !== undefined && this.host.store && (this.host.store as { setupStatus?: string }).setupStatus === 'applied') return { ...note, text: `${note.text} It is identical to the setup the control service holds.` };
		return note?.filledOver === undefined || (this.runNow && this.runNow !== note.filledOver) ? note : { ...note, text: `${note.text} ${NOT_APPLIED}` };
	}

	get projectOpen(): boolean {
		return this.analysis.isOpen && this.project.summary !== null;
	}

	/** Why Save Setup cannot run now, or null. */
	get saveBlocked(): string | null {
		if (!this.projectOpen) return 'Open or start a project first: a setup is saved into it.';
		if (!this.host.config()) return 'The draft makes no setup yet.';
		return null;
	}

	/** Why the Open verbs cannot run now, or null. */
	get openBlocked(): string | null {
		if (!this.projectOpen) return 'Open a project first: setups are opened from it.';
		return this.host.locked();
	}

	/** This module's saved setups first, then the others, which open on their own screens. */
	get setups() {
		const all = this.listing?.setups ?? [];
		return [...all.filter((s) => s.module === this.host.module), ...all.filter((s) => s.module !== this.host.module)];
	}

	/** The project's runs that hold a setup, this module's first. */
	get runs() {
		const all = (this.listing?.runs ?? []).filter((r) => r.has_config);
		return [...all.filter((r) => r.module === this.host.module), ...all.filter((r) => r.module !== this.host.module)];
	}

	/** Why no run is proceeded to yet: the draft is not the setup that was asked for. */
	get awaiting(): string | null {
		if (this.reading) return `The seed of "${this.reading}" is being read. Take it, or cancel it, before a run.`;
		const p = this.seedPending ?? this.tablePending;
		return p && !p.answer.stopped?.length ? `The seed of "${p.name}" is not in the draft yet: take it, or cancel it, before a run.` : null;
	}

	/** Put away the seed being read: its answer is not waited for. */
	stopReading(): void {
		this.turn++;
		this.reading = null;
		this.busy = null;
	}

	/** A seed's channel table is applied and its seed is not taken. */
	get tableHeld(): boolean {
		return this.former !== null;
	}

	/** Where the draft came from, in words. */
	get originWords(): string {
		return this.origin.words;
	}

	/** The service's refusals of an opened setup, while it is as opened. */
	get serviceWords(): string[] {
		if (this.origin.origin.kind === 'typed' || this.origin.edited) return [];
		return this.host.findings();
	}

	/** Read what the project offers (`project.setups`). */
	async refresh(): Promise<void> {
		if (!this.analysis.isOpen) return;
		try {
			this.listing = await this.analysis.request<SetupListing>('project.setups', {});
		} catch (err) {
			this.note = { tone: 'warn', text: `The project's setups could not be listed: ${words(err)}` };
		}
	}

	/** The title last put in as the name to save by. */
	private offered = '';
	/** Offer the setup's title as the name to save it by, in place of nothing or of the title it had before: a name typed stays. */
	offerName(title: string): void {
		if (this.saveName && this.saveName !== this.offered) return;
		this.saveName = this.offered = title;
	}

	/** Save the draft's setup into the project under `saveName` (`project.save_setup`). */
	async save(replace = false): Promise<boolean> {
		const why = this.saveBlocked;
		const config = this.host.config();
		const name = this.saveName.trim() || this.host.title().trim() || MODULE_TITLES[this.host.module];
		if (why || !config) {
			this.note = { tone: 'warn', text: why ?? 'The draft makes no setup yet.' };
			return false;
		}
		if (!replace && this.listing?.setups.some((s) => s.name === name)) {
			this.replacing = name;
			return false;
		}
		const setup: TestSetupObject = {
			module: this.host.module,
			protocol: this.host.protocol() ?? PROTOCOL,
			config,
			table: this.host.table(),
			title: this.host.title(),
			notes: this.saveNotes,
			origin: this.origin.recorded,
			...(this.host.referenceName?.() ? { reference_name: this.host.referenceName() } : {})
		};
		this.busy = 'Saving the setup';
		try {
			const res = await this.analysis.request<{ name: string; project: ProjectSummary }>('project.save_setup', { name, setup, ...(replace ? { replace: true } : {}) });
			this.project.apply(res.project);
			this.cameFrom({ kind: 'setup', name: res.name, ...carried(setup.origin) });
			this.replacing = null;
			this.note = { tone: 'pass', text: `Saved as "${res.name}" in the project.`, unsaved: 'Save the project to keep it.' };
			await this.refresh();
			return true;
		} catch (err) {
			this.note = { tone: 'warn', text: `The setup was not saved: ${words(err)}` };
			return false;
		} finally {
			this.busy = null;
		}
	}

	/** Open a saved setup by its name in the project. */
	openSaved(name: string): Promise<boolean> {
		return this.open(name, (s) => ({ kind: 'setup', name, ...carried(s.origin) }));
	}

	/** Open the setup a run record in the project holds, by the record's name. */
	openRun(name: string): Promise<boolean> {
		return this.open(name, (s) => s.origin);
	}

	private async open(name: string, originOf: (s: TestSetupObject) => SetupOrigin): Promise<boolean> {
		this.refused = null;
		this.pending = null;
		this.note = null;
		const why = this.openBlocked;
		if (why) {
			this.refused = why;
			return false;
		}
		this.busy = `Opening "${name}"`;
		let setup: TestSetupObject;
		try {
			setup = (await this.analysis.request<{ setup: TestSetupObject }>('project.open_setup', { name })).setup;
		} catch (err) {
			this.refused = `"${name}" was not opened: ${words(err)}`;
			return false;
		} finally {
			this.busy = null;
		}
		const vetting = vetSetup(setup, { module: this.host.module, protocol: this.host.protocol(), rows: this.host.rows(), roundTrip: (c) => this.host.roundTrip(c) });
		if (vetting.refused) {
			this.refused = vetting.refused;
			return false;
		}
		const pending = { name, setup, origin: originOf(setup), vetting };
		if (vetting.table.length || vetting.config.length) {
			this.pending = pending;
			return false;
		}
		return this.take(pending);
	}

	/** The operator has seen the differences: the draft takes the setup. */
	confirm(): boolean {
		const p = this.pending;
		if (!p) return false;
		// The screen may have changed while the question was open: the setup is vetted again.
		const why = this.host.locked();
		if (why) {
			this.refused = why;
			this.pending = null;
			return false;
		}
		return this.take(p);
	}

	/**
	 * Put away what waits. A seed whose channel table was applied changed the station: the former
	 * table is put back first, and while it cannot be, the seed stays and why is said. The table goes
	 * back as the seed's came, restored, so no run arms on it before the operator reviews it.
	 */
	async cancel(): Promise<boolean> {
		this.pending = null;
		this.replacing = null;
		this.tablePending = null;
		if (this.former && !(await this.putBack())) return false;
		this.seedPending = null;
		return true;
	}

	/** The screen is left: what waits is put away, and the drafts follow the station's table again. */
	async leave(): Promise<void> {
		this.stopReading();
		this.host.awaitSeed?.(null);
		if (await this.cancel()) return;
		this.release();
		this.seedPending = null;
	}

	private release(): void {
		this.former = null;
		this.host.holdDrafts?.(false);
	}

	private async putBack(): Promise<boolean> {
		const f = this.former!;
		if (canonical(this.host.rows()) !== f.applied) {
			this.release();
			this.note = { tone: 'warn', text: "The channel table was changed after the seed's was applied, so it is left as it is now." };
			return true;
		}
		this.busy = 'Putting the former channel table back';
		const why = await this.host.setTable!(f.rows, BEFORE_SEED).finally(() => (this.busy = null));
		if (why) {
			this.refused = `The former channel table was not put back: ${why} The draft is as it was. Cancel again to put the table back.`;
			return false;
		}
		this.host.seedControls?.(f.seedControls);
		this.release();
		this.seedPending = null;
		this.host.awaitSeed?.(null);
		const applied = await this.host.settleTable?.(f.own);
		this.note = applied
			? { tone: 'pass', text: 'The seed was not taken: the former channel table is back and applied, and the draft is as it was.' }
			: { tone: 'warn', text: 'The seed was not taken: the former channel table is back and the draft is as it was. Review and apply the table in Channels before a run is armed.' };
		return true;
	}

	// ---- seeds -----------------------------------------------------------------------------------

	/** Whether any project object can seed this screen. */
	get seedable(): boolean {
		return SEED_MODULES.includes(this.host.module);
	}

	/** Read what the project offers this screen as seeds (`project.seeds`). */
	async refreshSeeds(): Promise<void> {
		if (!this.analysis.isOpen || !this.seedable) return;
		try {
			this.seedOffers = (await this.analysis.request<{ seeds: SeedOffer[] }>('project.seeds', { module: this.host.module })).seeds;
		} catch (err) {
			this.note = { tone: 'warn', text: `The project's objects could not be listed: ${words(err)}` };
			return;
		}
		void this.findScreens();
	}

	/** What each object was issued as, in words, by its name, the ones in force first. */
	private get issuedLabels(): Map<string, string> {
		const objects = this.project.summary?.objects ?? [];
		return new Map(revisionsOf(objects).map(({ object }) => [object, issuedWords(objects.find((o) => o.name === object)) ?? '']));
	}

	/** The objects the project's environments have issued, by name. */
	get issuedNames(): Set<string> {
		return new Set(this.issuedLabels.keys());
	}

	/** What is offered, apart from what cannot be picked. */
	get seedList(): SeedList {
		return seedList(this.seedOffers ?? [], this.issuedNames, this.seedScreens, MODULE_TITLES[this.host.module], this.issuedLabels);
	}

	/** Ask which screens take the specifications this one does not; the list says nothing of them until the service has answered. */
	private async findScreens(): Promise<void> {
		if (!this.seedList.not.some((n) => this.issuedNames.has(n.name))) return;
		const others = SEED_MODULES.filter((m) => m !== this.host.module);
		const answers = await Promise.all(others.map((module) => this.analysis.request<{ seeds: SeedOffer[] }>('project.seeds', { module }).then((r) => r.seeds, () => [])));
		const found = new Map<string, SetupModule[]>();
		answers.forEach((offers, i) => {
			for (const o of offers) if (!o.refused) found.set(o.name, [...(found.get(o.name) ?? []), others[i]]);
		});
		this.seedScreens = found;
	}

	/** Apply the channel table a seed needs, then read the seed into the draft it makes. */
	async applySeedTable(): Promise<boolean> {
		const p = this.tablePending;
		if (!p) return false;
		const locked = this.host.locked();
		if (locked) {
			this.refused = locked;
			return false;
		}
		if (!this.host.setTable) return false;
		this.busy = 'Applying the channel table';
		const was = $state.snapshot(this.host.rows() ?? []) as ChannelRow[];
		if (canonical(was) !== p.from) {
			this.busy = null;
			return this.chooseSeed(p.name, p.options);
		}
		const seedControls = this.host.seedControls?.() ?? [];
		const own = !this.host.tableUnread?.();
		// the drafts stay as they are until the seed is taken: this one is what Cancel leaves
		this.host.holdDrafts?.(true);
		const why = await this.host.setTable(p.table.rows, p.name).finally(() => (this.busy = null));
		if (why) {
			this.host.holdDrafts?.(false);
			this.refused = `The channel table was not applied: ${why}`;
			return false;
		}
		this.former = { rows: was, applied: canonical(this.host.rows()), seedControls, own };
		const bare = controlsWithoutLimits(p.table.rows, was).map((r) => r.index);
		this.host.seedControls?.([...new Set([...seedControls, ...bare])]);
		if (await this.chooseSeed(p.name, p.options)) return true;
		// nothing to take after all: the station goes back to what it was, and why stays said
		const refused = this.refused;
		this.tablePending = null;
		await this.putBack();
		this.refused = [refused, this.former ? this.refused : null].filter(Boolean).join(' ');
		return false;
	}

	/**
	 * Read what the object `name` would fill (`project.seed`) and name every member it changes. The
	 * draft is untouched until the operator takes it with `takeSeed`.
	 */
	async chooseSeed(name: string, options: SeedOptions = {}): Promise<boolean> {
		// another object is another seed: the one before it is put away with its channel table
		if (this.former && this.seedPending && this.seedPending.name !== name && !(await this.cancel())) return false;
		this.refused = null;
		this.pending = null;
		this.tablePending = null;
		this.note = null;
		// with its table applied, a seed that cannot be read again stays, so that Cancel still undoes it
		if (!this.former) this.seedPending = null;
		const why = this.openBlocked;
		if (why) {
			this.refused = why;
			return false;
		}
		this.busy = `Reading "${name}"`;
		this.reading = name;
		const turn = ++this.turn;
		let answer: SeedAnswer;
		try {
			answer = namesLeft(await this.analysis.request<SeedAnswer>('project.seed', { name, module: this.host.module, ...(this.host.seedParams?.() ?? {}), ...(this.host.module.startsWith('mimo_') && this.host.rows() ? { table: this.host.rows() } : {}), ...options }));
		} catch (err) {
			if (turn === this.turn) this.refused = `"${name}" does not seed this setup: ${words(err)}`;
			return false;
		} finally {
			if (turn === this.turn) this.busy = this.reading = null;
		}
		if (turn !== this.turn) return false;
		const table = tableToSet(answer, this.host.rows());
		if (answer.stopped?.length && this.host.tableEdited?.()) {
			this.refused = `"${name}" was not taken: apply the edited channel table first. A seed is matched to the channel table in use, and the one on Channels has edits that are not applied. Press Apply Table there, or discard the edits, then choose the seed again.`;
			return false;
		}
		if (table) {
			const rows = this.host.rows() ?? [];
			this.seedPending = null;
			const noLimits = controlsWithoutLimits(table.rows, rows).map((r) => `Channel ${r.index}${r.description ? ` (${r.description})` : ''}`);
			this.tablePending = { name, options, table, from: canonical(rows), changes: tableChanges(table.rows, rows), noLimits, answer };
			return false;
		}
		const vetting = vetSeed(answer, { module: this.host.module, protocol: this.host.protocol(), config: this.host.config() ?? this.seedInto(answer), base: this.seedInto(answer), roundTrip: (c) => this.host.roundTrip(c), canImport: !!this.host.importSeed, suit: this.host.suit, needs: this.host.needs });
		if (vetting.refused) {
			this.refused = vetting.refused;
			return false;
		}
		this.seedPending = { name, answer, vetting, typed: Object.fromEntries(answer.protective.map((p) => [p.path, ''])), options, table: withoutAborts(this.host.rows()) };
		return true;
	}

	/**
	 * The setup a seed goes into: the draft's, or, where the draft makes none for want of a
	 * reference and the seed brings the whole reference, the draft with its reference left empty.
	 */
	private seedInto(answer: SeedAnswer): ReturnType<SetupHost["config"]> {
		// held as it was, the draft is not fitted to the seed's table: a copy of it is
		const config = this.former && this.host.fitted ? this.host.fitted() : this.host.config();
		if (config || !answer.sets.some((s) => s.path === 'reference')) return config;
		return this.host.seedBase?.() ?? null;
	}

	/** The protective numbers not yet typed as the seed gives them. */
	get untyped(): string[] {
		const p = this.seedPending;
		if (!p) return [];
		return p.answer.protective.filter((n) => !typedMatches(p.typed[n.path] ?? '', n.value)).map((n) => n.path);
	}

	/**
	 * The operator has seen what the seed changes and typed its protective numbers: what it needs is
	 * stored on the control service, and the draft takes it. Nothing is applied or armed.
	 */
	async takeSeed(): Promise<boolean> {
		const p = this.seedPending;
		if (!p) return false;
		const why = this.host.locked();
		if (why) {
			this.refused = why;
			if (!this.former) this.seedPending = null;
			return false;
		}
		if (withoutAborts(this.host.rows()) !== p.table) {
			this.refused = `The station's channel table changed since "${p.name}" was read, so its values may belong to other channels. Cancel, and choose it again.`;
			return false;
		}
		if (this.untyped.length) {
			this.refused = 'Type each protective number as the seed gives it before taking the seed.';
			return false;
		}
		this.refused = null;
		const now = this.seedInto(p.answer);
		if (!now) {
			this.refused = 'The draft makes no setup yet, so there is nothing to seed into.';
			if (!this.former) this.seedPending = null;
			return false;
		}
		const stored: { path: string; value: unknown }[] = [];
		for (const imp of p.answer.imports) {
			this.busy = imp.service === 'analysis' ? `Writing the drive file of "${p.name}"` : `Storing "${p.name}" on the control service`;
			try {
				const value = await this.host.importSeed!(imp);
				if (value === null) throw new Error('the control service did not store it');
				stored.push({ path: imp.set, value });
			} catch (err) {
				this.refused = `"${p.name}" was not taken: ${words(err)}`;
				if (!this.former) this.seedPending = null;
				return false;
			} finally {
				this.busy = null;
			}
		}
		this.seedPending = null;
		// a title nobody typed is written from the target, so it is written again from the new one
		const draft = () => (this.host.store as { setup?: { title?: string } }).setup;
		const follows = draft()?.title === '' && !p.answer.sets.some((s) => s.path === 'title');
		// the draft as it stands now (an import may have changed its reference), with the seed in
		const into = this.seedInto(p.answer) ?? now;
		const filled = applySets(into, [...p.answer.sets, ...p.answer.protective.map((n) => ({ path: n.path, value: n.value })), ...stored, ...markOf(p.answer, into)]);
		this.host.fill(this.host.suit?.(filled) ?? filled);
		this.release();
		const taken = draft();
		if (follows && taken) taken.title = '';
		const controls = new Set((this.host.rows() ?? []).filter((r) => r.enabled && r.role === 'control').map((r) => r.index));
		const made_controls = (this.host.seedControls?.() ?? []).filter((c) => controls.has(c));
		this.cameFrom({ ...p.answer.origin, ...(made_controls.length ? { made_controls } : {}) });
		this.note = { tone: 'info', text: `The draft holds ${p.answer.origin.fills} from "${p.name}".`, filledOver: this.runNow };
		return true;
	}

	/** The draft now holds a setup from `origin`. The station is told first: the draft's notes, and so its key, are marked from it. */
	private cameFrom(origin: SetupOrigin): void {
		this.host.keepOrigin(origin);
		this.origin.set(origin, this.host.key());
	}

	/**
	 * Ask how the specification the draft was seeded from stands in the project now (`project.setups`):
	 * a later revision may have been issued, or it was changed, since the seed was taken. The draft's
	 * notes are marked with it, so a setup applied before is to be applied again before its next run.
	 */
	async restand(): Promise<void> {
		const asked = this.origin.origin;
		if (!this.projectOpen || !asked.standing || !asked.object) return;
		let now: SetupOrigin | undefined;
		try {
			now = (await this.analysis.request<{ origin?: SetupOrigin }>('project.setups', { origin: asked })).origin;
		} catch {
			return; // what was said stands until the service answers
		}
		// another setup may have come into the draft while it answered
		if (!now?.standing || this.origin.origin !== asked || (now.standing.state === asked.standing.state && now.standing.words === asked.standing.words)) return;
		const edited = this.origin.edited;
		const origin = { ...asked, standing: now.standing };
		this.host.keepOrigin(origin);
		this.origin.set(origin, edited ? this.origin.openedKey : this.host.key());
	}

	private take(p: Pending): boolean {
		this.pending = null;
		const was = this.host.key();
		this.host.fill(p.setup.config, p.setup.table?.rows);
		if (p.setup.reference_name) this.host.nameReference?.(p.setup.reference_name);
		this.cameFrom(p.origin);
		this.note = { tone: 'info', text: `"${p.name}" is in the draft${sameKey(was, this.host.key()) ? ', which already held an identical setup' : ''}.`, filledOver: this.runNow };
		return true;
	}
}
