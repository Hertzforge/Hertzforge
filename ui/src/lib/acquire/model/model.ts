/**
 * A run started from a stored model, as the setup and the run's screens of every test type hold
 * it: what the operator enters to store or load one, what is sent, why a step waits, and the
 * control service's words for a comparison and a check in the screen's own. Pure: `StoredModel`
 * keeps the draft and sends it. The service compares, checks and decides; nothing here judges a
 * model.
 */

import type {
	MimoModelCheck,
	MimoModelExtent,
	MimoModelGauge,
	MimoModelGaugeReading,
	MimoModelIdentity,
	MimoModelIdentityItem,
	MimoModelLoadParams,
	MimoModelLedger,
	MimoModelLedgerEntry,
	MimoModelMode,
	MimoModelPreview,
	MimoModelPreviewParams,
	MimoModelRow,
	MimoModelSetupState,
	MimoModelSorting,
	MimoModelStatus,
	MimoModelStoreParams,
	MimoModelVerdict,
	MimoModelReading,
	ModelDecided,
	ModelBandNotJudged,
	ModelBurst,
	ModelClimb,
	MimoModelHoldReason,
	MimoModelPattern,
	ModelClosedHold,
	ModelOpenHold,
	ModelPlaying,
	ModelTimes
} from '$lib/protocol/mimo';
import { formatNumber } from '$lib/viz/format';
import { canonical } from '../mimo/mimoSetup';

/** A run's `model`, whichever test type it is of. */
export type ModelStatus = MimoModelStatus;

/** What the cards read of a run's state. */
export interface ModelRunState {
	run_id: string | null;
	state: string;
	phase: string;
	model?: ModelStatus;
	/** The schedule, lowest level first. */
	levels_db?: number[] | null;
	/** Holds of earlier checks on this setup that no person has answered, the oldest first. */
	open_holds?: ModelOpenHold[];
	/** MIMO Random's: what is open on the setup of a run with no stored model in use. */
	setup_hold?: { waiting: boolean; open_holds: ModelOpenHold[] };
}

/** What is on the station, as the operator states it for a store or a load; blank is not stated. */
export interface IdentityDraft {
	design: string;
	part_number: string;
	revision: string;
	serial: string;
	fixture: string;
	fixture_part: string;
	fixture_serial: string;
	fasteners: string;
	torque: string;
	orientation: string;
	notes: string;
	/** Amplifier settings by drive channel. */
	gains: Record<string, string>;
}

/** A line of the identity form. */
export type IdentityKey = Exclude<keyof IdentityDraft, 'gains'>;

export interface ModelDraft {
	/** Where the run's FRF comes from. */
	source: 'identify' | 'model';
	path: string;
	/** The hash of the model previewed in that folder: what a load is held to. Not kept over a reload. */
	hash: string;
	mode: MimoModelMode;
	/** Null: the highest level stored. */
	level_db: number | null;
	check_after: boolean;
	store_path: string;
	identity: IdentityDraft;
}

export interface RecentModel {
	path: string;
	/** The design and serial number, for the list. */
	name: string;
}

const RECENT_KEPT = 8;

export function defaultModelDraft(): ModelDraft {
	return {
		source: 'identify',
		path: '',
		hash: '',
		mode: 'compare',
		level_db: null,
		check_after: false,
		store_path: '',
		identity: { design: '', part_number: '', revision: '', serial: '', fixture: '', fixture_part: '', fixture_serial: '', fasteners: '', torque: '', orientation: '', notes: '', gains: {} }
	};
}

/** A draft kept across a reload. Start at Level is not kept: it stands on a statement made each time. */
export function readModelDraft(raw: string | null): ModelDraft {
	const base = defaultModelDraft();
	if (!raw) return base;
	try {
		const saved = JSON.parse(raw) as Partial<ModelDraft>;
		const out = { ...base, ...saved };
		out.identity = { ...base.identity, ...(saved.identity ?? {}) };
		out.identity.gains = { ...(saved.identity?.gains ?? {}) };
		delete (out as { recent?: unknown }).recent;
		if (out.source !== 'model') out.source = 'identify';
		if (out.mode !== 'step') out.mode = 'compare';
		delete (out as { signed?: unknown }).signed;
		out.hash = '';
		return out;
	} catch {
		return base;
	}
}

/** The models kept in a draft of before the list was one for every test type, or in the list itself. */
export function readRecent(raw: string | null): RecentModel[] {
	try {
		const saved = JSON.parse(raw ?? 'null') as RecentModel[] | { recent?: RecentModel[] } | null;
		const list = Array.isArray(saved) ? saved : saved?.recent;
		return Array.isArray(list) ? list.filter((r) => typeof r?.path === 'string' && typeof r?.name === 'string') : [];
	} catch {
		return [];
	}
}

export function remember(recent: RecentModel[], m: RecentModel): RecentModel[] {
	return [m, ...recent.filter((r) => r.path !== m.path)].slice(0, RECENT_KEPT);
}

/** A model's design and unit in a line: "Bracket, B-1, revision A, serial SN 1". */
export function modelName(m: { design: { name?: string | null; part_number?: string | null; revision?: string | null }; unit?: { serial?: string | null } | null }): string {
	const d = m.design;
	return [d.name, d.part_number, d.revision ? `revision ${d.revision}` : '', m.unit?.serial ? `serial ${m.unit.serial}` : ''].filter(Boolean).join(', ') || 'Design not stated';
}

// --- what is sent ----------------------------------------------------------------------------

/** Only the members stated; the service reads a missing one as not stated. */
function stated<K extends string>(o: Record<K, string>): Partial<Record<K, string>> | undefined {
	const kept = (Object.entries(o) as [K, string][]).map(([k, v]) => [k, v.trim()] as const).filter(([, v]) => v !== '');
	return kept.length ? (Object.fromEntries(kept) as Partial<Record<K, string>>) : undefined;
}

export function identityParams(d: IdentityDraft, drives: number[]): MimoModelIdentity {
	const out: MimoModelIdentity = {};
	const design = stated({ name: d.design, part_number: d.part_number, revision: d.revision });
	const unit = stated({ serial: d.serial });
	const fixture = stated({ name: d.fixture, part_number: d.fixture_part, serial: d.fixture_serial });
	const mounting = stated({ fasteners: d.fasteners, torque: d.torque, orientation: d.orientation, notes: d.notes });
	const gains = drives.map((channel) => ({ channel, setting: (d.gains[String(channel)] ?? '').trim() })).filter((g) => g.setting !== '');
	if (design) out.design = design;
	if (unit) out.unit = unit;
	if (fixture) out.fixture = fixture;
	if (mounting) out.mounting = mounting;
	if (gains.length) out.amplifier_gains = gains;
	return out;
}

export function storeParams(d: ModelDraft, drives: number[]): MimoModelStoreParams {
	return { path: d.store_path.trim(), identity: identityParams(d.identity, drives) };
}

/** `untouched` is the reason given, or null when nobody declared the setup untouched, and `name` who says so. */
export function loadParams(d: ModelDraft, untouched: string | null, name: string, drives: number[], afterInCompare = false): MimoModelLoadParams {
	return {
		path: d.path.trim(),
		content_hash: d.hash.trim(),
		mode: d.mode,
		...(d.level_db !== null ? { level: { overall_db: d.level_db } } : {}),
		identity: identityParams(d.identity, drives),
		...(untouched !== null ? { untouched: { reason: untouched.trim() }, operator: name.trim() } : {}),
		// In Compare only a test type whose card offers it asks for the check after the run.
		check_after: (afterInCompare || d.mode !== 'compare') && d.check_after
	};
}

/** What a preview is asked with: a load's members that say which model, and what is on the station. */
export function previewParams(d: ModelDraft, untouched: string | null, drives: number[]): MimoModelPreviewParams {
	const { path, level, identity, untouched: said } = loadParams(d, untouched, '', drives);
	return { path, ...(level ? { level } : {}), identity, ...(said ? { untouched: said } : {}) };
}

/** The part of a load the comparison of the setup rests on, as a key: not the mode, the level or the check after. */
export function comparedKey(p: MimoModelLoadParams): string {
	return canonical({ path: p.path, content_hash: p.content_hash, identity: p.identity ?? {}, untouched: p.untouched ?? null });
}

// --- why a step waits ------------------------------------------------------------------------

/** Why what is entered cannot be stored or loaded, by what is missing, or null. */
export function identityWhy(d: IdentityDraft, article: string, articleAt: string): string | null {
	if (!d.design.trim() && !article.trim()) return `Name the article's design, here or as the test article ${articleAt}.`;
	if (!d.fixture.trim() && (d.fixture_part.trim() || d.fixture_serial.trim())) return 'Name the fixture its part or serial number belongs to.';
	return null;
}

export function previewWhy(d: ModelDraft, untouched: string | null): string | null {
	if (!d.path.trim()) return "Give the model's folder.";
	if (d.level_db !== null && !Number.isFinite(d.level_db)) return 'Give the response level in dB, or use the highest.';
	if (untouched !== null && !untouched.trim()) return 'Say how you know nothing was touched, or turn that statement off.';
	if (!d.identity.fixture.trim() && (d.identity.fixture_part.trim() || d.identity.fixture_serial.trim())) return 'Name the fixture its part or serial number belongs to.';
	return null;
}

export function loadWhy(d: ModelDraft, untouched: string | null, name: string, article: string, articleAt: string): string | null {
	const own = previewWhy(d, untouched);
	if (own) return own;
	if (untouched !== null && !name.trim()) return 'Give the name of the person who says that nothing was touched.';
	if (!d.hash) return 'Preview the model first: a load takes the model you have seen.';
	return identityWhy(d.identity, article, articleAt);
}

/** What the service last said of the setup, previewing or loading this model, and what it was said of. */
export interface ModelSaid {
	key: string;
	setup: MimoModelSetupState;
	because: string[];
	/** A preview's: what a load in Start at Level would be refused with. */
	refusal?: string | null;
}

/** What a preview says of Start at Level, or null when there was no setup to say it of. */
export function saidByPreview(p: MimoModelPreview, key: string): ModelSaid | null {
	const c = p.comparison;
	if (!c) return null;
	const r = p.modes.start_at_level.refusal;
	// A run that ended only means the setup is applied again before the load.
	return { key, setup: c.identity.setup, because: c.identity.not_same_because, refusal: r && r.reason !== 'wrong_state' ? r.message : null };
}

/**
 * Why Start at Level cannot be chosen, or null. Only the control service decides it: from its own
 * comparison of this model with what is entered now, or its refusal. Until it has said the setup is
 * the same, the mode is not offered.
 */
export function startAtLevelWhy(x: { said: ModelSaid | null; key: string; manual: boolean; refused: { key: string; message: string } | null; unnamed?: string | null }): string | null {
	if (x.manual) return 'Start at Level shortens an automatic schedule; this one is manual.';
	if (x.refused && x.refused.key === x.key) return x.refused.message;
	// Without the article's design the service compares nothing, applied setup or not.
	if (!x.said && x.unnamed) return `${x.unnamed} Then preview the model again.`;
	if (!x.said) return 'Preview the model with the setup applied first: the control service then says whether this setup allows it.';
	if (x.said.key !== x.key) return 'What is entered has changed since the control service compared it. Preview the model again.';
	if (x.said.setup !== 'same') return `Only for the same unit on a setup nobody has touched. ${x.said.because.length ? sentence(inFormWords(x.said.because[0])) : SETUP_WORDS[x.said.setup].text}`;
	if (x.said.refusal) return x.said.refusal;
	return null;
}

// --- words -----------------------------------------------------------------------------------

/** A phrase of the service's as a sentence. */
export function sentence(s: string): string {
	const t = s.trim();
	if (!t) return '';
	return t[0].toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? '' : '.');
}

/** The modes a preview or a load says a test type does not offer at all: `start_at_level` for TWR. */
export function modeNotOffered(p: MimoModelPreview | null, mode: MimoModelMode): boolean {
	return p?.modes[mode].refusal?.reason === `${mode}_not_offered`;
}

/** Seconds as the time cards say them: whole seconds, and minutes past a minute and a half. */
export function seconds(s: number): string {
	if (s <= 0) return 'Nothing';
	if (s < 10) return `About ${formatNumber(s, 2)} s`;
	return `About ${Math.round(s)} s`;
}

/**
 * How long the drive plays before the test's own schedule, by the way the run starts. A check made a
 * moment before, at the end of the last test, stands for the burst and plays nothing.
 */
export function timeRows(t: ModelTimes): { id: string; label: string; /** What the drives play. */ plays: string; burst: string; without: string }[] {
	return [
		{ id: 'identify', label: 'Identifies for itself, or Compare', plays: 'The identification', burst: seconds(t.identification_s), without: seconds(t.identification_s) },
		{ id: 'model', label: 'Starts from the model', plays: 'A check burst', burst: seconds(t.check_burst_s), without: seconds(0) }
	];
}

export const MODE_WORDS: Record<MimoModelMode, { label: string; help: string }> = {
	compare: { label: 'Compare', help: 'The run identifies as it always does, then says how that differs from the model. Nothing of the model is used, and no check burst is played. A changed article does not stop the run: the run page says so. One gauge apart from the rest does, for your review.' },
	step: { label: 'Step', help: "A check burst plays first. If the response is the model's, the model stands in for identification, and the schedule is the setup's own." },
	start_at_level: { label: 'Start at Level', help: "A check burst plays first. If the response is the model's, the model stands in for identification, and the lower levels are left out: the run engages 6 dB below full level, compares the response with the model's prediction, and goes to full level. Too far off, it goes back to the setup's schedule." }
};

export type Mark = 'pass' | 'warn' | 'fail' | 'unknown' | 'compared';

/** Each verdict by its own word and its own shape; color only follows. */
export const VERDICT_WORDS: Record<MimoModelVerdict, { word: string; mark: Mark; next: string }> = {
	current: { word: 'Current', mark: 'pass', next: "The response is the model's." },
	drifted: { word: 'Drifted', mark: 'warn', next: "Between the gates, a resonance moved, or a gauge could not be judged. The run keeps the setup's schedule." },
	changed: { word: 'Changed', mark: 'fail', next: 'Over the upper gate, or a resonance came or went. The run holds.' },
	not_judged_setup: { word: 'Not Judged (Setup)', mark: 'unknown', next: 'The input or the setup is at fault, so nothing is said of the article. Correct it and check again.' },
	not_judged_burst: { word: 'Not Judged (Burst)', mark: 'unknown', next: 'Noise alone could make what the burst read, or it was too short to tell. Compare, or the run\'s own identification, are the ways on.' },
	compared_only: { word: 'Compared Only', mark: 'compared', next: "The unit or the setup is not the model's own, so the reading is given no verdict." }
};

/** A verdict as a run's own screen says it: Compare plays no check burst, so none is named there. */
export const verdictOf = (verdict: MimoModelVerdict, m: Pick<MimoModelStatus, 'mode'> | null): { word: string; mark: Mark } =>
	verdict === 'not_judged_burst' && m?.mode === 'compare' ? { ...VERDICT_WORDS[verdict], word: 'Not Judged' } : VERDICT_WORDS[verdict];

export const SETUP_WORDS: Record<MimoModelSetupState, { word: string; mark: Mark; text: string }> = {
	same: { word: 'Same Setup', mark: 'pass', text: 'The same unit, on a setup declared untouched since the model was measured.' },
	remounted: { word: 'Re-mounted', mark: 'compared', text: 'The same unit, on a setup not declared untouched.' },
	other_unit: { word: 'Other Unit', mark: 'warn', text: 'Another unit of the design, so a difference includes the unit.' },
	partial: { word: 'Not Fully Stated', mark: 'unknown', text: 'Not enough is stated on both sides to say it is the same unit and setup.' }
};

const MADE_WORDS: Record<MimoModelPreview['made']['by'], string> = {
	model_finder: 'By Model Finder',
	stored_from_test: 'Stored from a test',
	refreshed: 'A refresh, kept from a check after a run',
	converted: 'Converted from another file',
	computed: "Worked out from a structure's definition, not measured"
};

/** How a model was made: what made it, on what, and the run it came from. */
export function madeWords(m: MimoModelPreview['made']): string {
	const on = m.by === 'computed' ? '' : m.source === 'SIM' ? ', on the simulator' : ', on hardware';
	return `${MADE_WORDS[m.by] ?? m.by.replaceAll('_', ' ')}${on}${m.run ? `, run ${m.run.folder ?? m.run.run_uid}` : ''}`;
}

/** The levels stored, lowest index first, the one a load reads said last. */
export function levelsWords(p: Pick<MimoModelPreview, 'levels' | 'level'>): string {
	const db = p.levels.map((l) => (l.overall_db === null ? '-' : signed(l.overall_db, 1)));
	return p.levels.length === 1 ? levelWords(p) : `${db.join(', ')} dB. ${levelWords(p)}`;
}

/** The resonance that moved and decided the verdict, by its number and its shift. */
const movedWords = (r: NonNullable<ModelDecided['resonance']>): string => `resonance ${r.mode} moved ${signed(r.shift_percent, 2)}%, from ${hz(r.f_before_hz)} to ${hz(r.f_after_hz)} Hz`;

const listed = (v: string[]) => (v.length < 2 ? (v[0] ?? '') : `${v.slice(0, -1).join(', ')} and ${v[v.length - 1]}`);
/** How many bands are named one by one. */
const NAMED = 3;

/** The bands a check could not judge, and why, as a clause; empty when it judged them all. */
export function bandsWords(bands: readonly ModelBandNotJudged[] | null | undefined): string {
	const all = bands ?? [];
	if (!all.length) return '';
	const name = (some: readonly ModelBandNotJudged[]) => {
		const at = some.map((b) => b.center_hz).sort((a, b) => a - b);
		return at.length > NAMED ? `${at.length} bands from ${hz(at[0])} to ${hz(at[at.length - 1])} Hz` : `the ${listed(at.map(hz))} Hz ${at.length > 1 ? 'bands' : 'band'}`;
	};
	const whole = all.filter((b) => b.whole);
	const rest = all.filter((b) => !b.whole);
	const unique = (v: number[]) => [...new Set(v)].sort((a, b) => a - b).map(String);
	const channels = unique(rest.flatMap((b) => b.gauges ?? []));
	const said = [whole.length ? name(whole) : '', rest.length ? `${name(rest)} of ${channels.length > 1 ? 'channels' : 'channel'} ${listed(channels)}` : ''].filter(Boolean).join(', and ');
	const modes = unique(all.flatMap((b) => b.modes ?? []));
	const them = all.length > 1 ? 'them' : 'it';
	return `${said} could not be judged: noise alone could make ${them}${modes.length ? `, and ${modes.length > 1 ? 'resonances' : 'resonance'} ${listed(modes)} ${modes.length > 1 ? 'are' : 'is'} in ${them}` : ''}`;
}

/** What gives a verdict where noise left none. A check burst's length is the service's. */
export function toJudge(c: Pick<MimoModelCheck, 'verdict' | 'reading'>, mode: MimoModelMode): string | null {
	if (c.verdict !== 'not_judged_burst' || !c.reading?.bands_not_judged?.length) return null;
	return mode === 'compare'
		? "More averages or more level in this setup's identification gives a verdict there."
		: "More level gives a verdict there, where the setup lets the check play louder. Or load the model in Compare, with more averages in this setup's identification.";
}

/** What a verdict was decided on besides its number, for the end of a clause. */
function besides(d: ModelDecided): string {
	const aside = bandsWords(d.bands_not_judged);
	return `${decidedBy(d)}${aside && `; ${aside}`}`;
}

function decidedBy(d: ModelDecided): string {
	if (d.by === 'resonance_moved') return `, and ${d.resonance ? movedWords(d.resonance) : 'a resonance moved'}, so it does not read Current`;
	if (d.by === 'resonance') return ', and a resonance came or went, which reads Changed at any difference';
	return d.by === 'gauge_not_judged' ? ', and a gauge could not be judged, so it does not read Current' : '';
}

/** The number a verdict was decided on, with the gauge it is of when it is a gauge's. */
export function decidedWords(d: ModelDecided): string {
	return `${change(d.value)} off in the band at ${hz(d.center_hz)} Hz${d.channel === null ? '' : ` on channel ${d.channel}`}${besides(d)}`;
}

/** One check in the ledger, beside its verdict: how far off, and on what unit. */
export function ledgerWords(e: MimoModelLedgerEntry): string {
	return [e.decided ? decidedWords(e.decided) : '', e.unit_serial ? `serial ${e.unit_serial}` : 'serial number not stated'].filter(Boolean).join(', ');
}

export const PATTERN_WORDS: Record<MimoModelPattern, string> = {
	resonance_moved: 'A resonance moved: the article or its fixture',
	resonance_appeared: 'A resonance appeared: the article or its fixture',
	resonance_gone: 'A resonance is gone: the article or its fixture',
	damping_changed: 'A resonance kept its frequency and its damping changed: the article or its fixture',
	common_gain: 'One gain explains the change: the input, not the article',
	one_gauge: 'One gauge disagrees with the rest: that sensor, its cable or its mounting',
	low_frequency_disagreement: 'The low frequencies disagree: a sensor or the mounting',
	delay_changed: 'The delay changed: the front end or its configuration',
	gauge_missing: 'A gauge is missing',
	gauge_saturated: 'A gauge clipped',
	coherence_lost: 'Coherence was lost',
	gauge_not_judged: 'A gauge could be judged on too few lines',
	over_prediction: 'A gauge read far over what the model predicts: check its sensitivity in the channel table, then its cable and its mounting',
	limit_reached: 'A response reached a limit of the test: that gauge, the setup or the limit',
	unsorted: 'The change fits none of the known patterns'
};

/** Why a check left the run holding, each as a short line. */
export const HOLD_WORDS: Record<MimoModelHoldReason, string> = {
	over_upper_gate: 'over the upper gate',
	common_gain: 'one gain on the drives',
	one_gauge: 'one gauge reads apart from the rest',
	resonance: 'a resonance came or went',
	polarity: 'a channel states the other polarity',
	over_prediction: 'a gauge read far over the prediction',
	limit_reached: "a response reached one of the test's limits",
	changed_in_run: 'the response changed during the last run',
	added_up: 'small changes have added up since the measurement',
	setup_fault: 'a gauge could not be used',
	burst_not_judged: 'the burst could not be judged',
	earlier_hold: 'an earlier hold was not acknowledged',
	ledger_unusable: "the model's ledger cannot be used"
};

/** A day and time as the screen's reader writes them, to the minute. */
export function when(unix: number): string {
	return new Date(unix * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

/** The holds open on this measurement and this setup, the oldest first. */
export function openHolds(m: Pick<ModelStatus, 'history'> | null | undefined): ModelOpenHold[] {
	const h = m?.history;
	// A service from before there was a list gives the newest alone.
	return h?.open_holds ?? (h?.open_hold ? [h.open_hold] : []);
}

/** A list key: a hold may be in no ledger. */
export const holdKey = (h: Pick<ModelOpenHold, 'seq' | 'run_uid' | 'folder'>) => `${h.folder} ${h.run_uid} ${h.seq}`;

/** One open hold: when it was raised, what the check read, on which unit, why it held, and where it is kept. */
export function openHoldWords(h: ModelOpenHold): string {
	// What the check itself found is its own; the holds before it are in this list by themselves.
	const why = h.why?.split(/, and (?:an earlier check|\d+ earlier checks) of this model/)[0];
	const unit = h.unit_serial ? `serial ${h.unit_serial}` : 'a unit whose serial number was not stated';
	// A climb has no model to read against yet, and no ledger.
	if (h.test === 'model_finder') return `${when(h.at_unix)}: a Model Finder run held, on ${unit}${why ? `. ${sentence(why)}` : '.'} Run ${h.run_uid}, in ${h.folder}.`;
	return `${when(h.at_unix)}: read ${VERDICT_WORDS[h.verdict].word}${h.decided ? `, ${decidedWords(h.decided)}` : ''}, on ${unit}${why ? `. ${sentence(why)}` : '.'} Model in ${h.folder}, ${h.seq === null ? 'not in its ledger' : `ledger entry ${h.seq}`}.`;
}

/** The holds a person's word closed. */
export function closedWords(closes: ModelClosedHold[]): string {
	if (!closes.length) return '';
	const each = closes.map((h) => `${h.seq === null ? `run ${h.run_uid}` : `ledger entry ${h.seq}`} of ${h.folder}`);
	return `It closed ${closes.length === 1 ? 'the hold of' : `${closes.length} holds:`} ${each.join('; ')}.`;
}

/** Where a person's word was kept: the model's ledger and the service's register of holds. `ledger`
 * says that it took the check, so it was left as it is on purpose. */
export function recordedWords(files: string[], ledger = false): string {
	if (!files.length) return '';
	return files.length > 1 ? `Recorded in ${files.join(' and ')}.` : ledger ? `Recorded in the service's register of holds, ${files[0]}.` : `The model's ledger could not take it. Recorded in the service's register of holds only, ${files[0]}.`;
}

/** The folders that have this identification already. */
export function alreadyStoredWords(folders: string[]): string {
	return `The same measurement is already stored in ${folders.join(', ')}. A hold on one of these folders is a hold on all of them.`;
}

/** What open holds do to a run that uses the model. */
export function openHoldsEffect(n: number): string {
	return `Nobody has given a reason for ${n === 1 ? 'it' : 'them'} yet, so the next run from a stored model on this setup stops for a person after its check, whichever model it uses, whatever that reads and whichever unit is on the station.`;
}

/** What a run that identifies by itself is told beside Start. */
export function openHoldsBeside(n: number, started = false): string {
	return `This run is not held. The next run that starts from a stored model will be, until somebody gives a reason for ${n === 1 ? 'it' : 'them'} at its check.${started ? '' : ' Look at the article before you start.'}`;
}

/** A ledger that cannot be used, and what it does to the next run. */
export function ledgerProblemWords(problem: string): string {
	return `${problem} So a hold that nobody has acknowledged may be missed, and a run that uses this model holds for a person after its check. Put the right ledger back, or go on with a reason: that starts a new ledger, and the old file is kept.`;
}

/** A hold that could not be written, and what it does until it is. */
export function notRecordedWords(why: string): string {
	return `${why} Each load in Step or Start at Level tries again. Compare uses nothing of the model and can be loaded.`;
}

/** Whether the run waits on a person's reason only for what came before it. */
export function onlyEarlierHold(m: ModelStatus | null | undefined): boolean {
	return !!m?.hold && m.hold.because.every((b) => b === 'earlier_hold' || b === 'ledger_unusable');
}

/** How many check bursts a run may still play. */
export function burstsWords(b: ModelStatus['bursts']): string {
	const left = b.left === 0 ? 'none left' : `${b.left} left`;
	return b.played === 0 ? `None played yet, up to ${b.left}` : `${b.played} of ${b.played + b.left} played, ${left}`;
}

/** Under this share of the band's lines the service does not judge a gauge. */
const GAUGE_JUDGED = 0.5;

/** One gauge of a check by its mark and word, beside how far off it reads. */
export function gaugeReadingWords(g: MimoModelGaugeReading, gates: MimoModelCheck['gates'], r?: Pick<MimoModelReading, 'gauges_not_judged' | 'bands_not_judged'> | null): { mark: Mark; word: string } {
	if (g.changed) return g.worst && g.worst.value > gates.changed_above ? { mark: 'fail', word: 'Over the upper gate' } : { mark: 'warn', word: 'Between the gates' };
	if (g.judged < GAUGE_JUDGED) return { mark: 'unknown', word: `Not judged: ${Math.round(g.judged * 100)}% of the lines` };
	if (r?.gauges_not_judged?.includes(g.channel)) return { mark: 'unknown', word: 'Not judged: noise alone could make most of its bands' };
	const aside = r?.bands_not_judged?.some((b) => b.gauges?.includes(g.channel));
	return { mark: 'pass', word: aside ? 'Under the lower gate in the bands judged' : 'Under the lower gate' };
}

/** The gauge that reads the most by itself. */
export function worstGauge(c: Pick<MimoModelCheck, 'gauges'>): MimoModelGaugeReading | null {
	return c.gauges.reduce<MimoModelGaugeReading | null>((a, g) => (g.worst && g.worst.value > (a?.worst?.value ?? -1) ? g : a), null);
}

export function gaugeWords(g: MimoModelGauge): string {
	return `the model's channel ${g.channel}${g.node !== undefined ? ` at ${g.node}${g.direction ?? ''}` : ''}`;
}

/** A gauge that read over the prediction, or one that disagrees while the others moved in the same
 * band: which it is cannot be told from the reading, so the article is named with the sensor. */
export function oneGaugeWords(c: Pick<MimoModelCheck, 'gauges' | 'gates'>): string {
	const worst = worstGauge(c);
	const at = worst?.worst?.center_hz;
	const others = c.gauges.filter((g) => g.channel !== worst?.channel && g.worst && at && Math.abs(Math.log2(g.worst.center_hz / at)) < 0.5 && g.worst.value > c.gates.current_below / 2);
	return others.length
		? `One gauge reads the most, and ${others.length === 1 ? `channel ${others[0].channel} moved` : `${others.length} others moved`} in the same part of the band. That can be the article or its fixture as well as this gauge, its cable or its mounting. Look at the article first`
		: PATTERN_WORDS.one_gauge;
}

/** A gauge's own gain change, said when it is one: a hundredth of a dB is not. */
const GAIN_SAID_DB = 0.05;

/** What the check sorted, with what it names. */
export function sortingWords(s: MimoModelSorting, c?: Pick<MimoModelCheck, 'gauges' | 'gates'>): string {
	const more = [
		s.gauges?.length ? s.gauges.map(gaugeWords).join(', ') : '',
		s.modes?.length ? `${s.modes.length === 1 ? 'resonance' : 'resonances'} ${s.modes.join(', ')} in the model` : '',
		s.gain_change_db !== undefined && Math.abs(s.gain_change_db) >= GAIN_SAID_DB ? `${signed(s.gain_change_db, 1)} dB` : '',
		s.delay_change_s !== undefined ? `${formatNumber(s.delay_change_s * 1e6, 3)} microseconds` : '',
		s.note ? s.note[0].toLowerCase() + s.note.slice(1).replace(/\.$/, '') : ''
	].filter(Boolean);
	const what = s.pattern === 'one_gauge' && c ? oneGaugeWords(c) : (PATTERN_WORDS[s.pattern] ?? s.pattern.replaceAll('_', ' '));
	return `${what}${more.length ? ` (${more.join('; ')})` : ''}.`;
}

export function extentWords(e: MimoModelExtent | null): string | null {
	switch (e?.kind) {
		case 'nowhere':
			return 'The change is under the lower gate everywhere, or no more than noise.';
		case 'one_gauge':
			return `The change is on one gauge${e.gauge ? `: ${gaugeWords(e.gauge)}` : ''}.`;
		case 'one_drive':
			return `The change is from one drive${e.drive !== undefined ? `: the model's channel ${e.drive}` : ''}.`;
		case 'one_band':
			return e.first_center_hz === undefined || e.last_center_hz === undefined || e.first_center_hz === e.last_center_hz
				? `The change is in one third-octave band${e.first_center_hz !== undefined ? `, at ${formatNumber(e.first_center_hz, 4)} Hz` : ''}.`
				: `The change is in one part of the band, ${formatNumber(e.first_center_hz, 4)} to ${formatNumber(e.last_center_hz, 4)} Hz.`;
		case 'everywhere':
			return 'The change is wider than one gauge, one drive or one part of the band.';
		default:
			return null;
	}
}

export function signed(v: number, digits: number): string {
	const t = v.toFixed(digits);
	// No sign on what rounds to nothing: "-0.0" reads as a change.
	return Number(t) === 0 ? (0).toFixed(digits) : `${v > 0 ? '+' : ''}${t}`;
}

/** A difference from the model as a share of the response, to a tenth of a percent wherever it is told: here, in a series, on the model's page and in its report. */
export function change(v: number): string {
	const p = v * 100;
	return p > 0 && p < 0.05 ? 'under 0.1%' : `${p.toFixed(1)}%`;
}

/** A gate, as the readings beside it are written. */
export function gateValue(v: number): string {
	return `${(v * 100).toFixed(1)}%`;
}

/** A frequency, the same everywhere on the cards: to a tenth under 1 kHz. */
export function hz(f: number): string {
	return f < 1000 ? formatNumber(Number(f.toFixed(1)), 5) : formatNumber(f, 5);
}

/** One resonance gone and one come, not far apart: the same one, moved. */
export function movedTo(r: NonNullable<MimoModelCheck['reading']>): { from: number; to: number } | null {
	const [gone, come] = [r.resonances_gone, r.resonances_appeared];
	if (gone.length !== 1 || come.length !== 1) return null;
	const [from, to] = [gone[0].f_hz, come[0].f_hz];
	return Math.abs(Math.log2(to / from)) < 0.25 ? { from, to } : null;
}

/** Where a reading stands against the gates, in words. */
export function gateWords(c: Pick<MimoModelCheck, 'reading' | 'gates' | 'verdict'>): string | null {
	const v = c.reading?.worst_third_octave.value;
	if (v === undefined || c.verdict.startsWith('not_judged')) return null;
	if (v < c.gates.current_below) return 'Under the lower gate';
	return v > c.gates.changed_above ? 'Over the upper gate' : 'Between the gates';
}

/** Item names of the service's, as the forms and the channel table call them. */
const ITEM_WORDS: Record<string, string> = {
	'fixture.name': 'fixture',
	'fixture.part_number': 'fixture part number',
	'fixture.serial': 'fixture serial number',
	'mounting.fasteners': 'fasteners',
	'mounting.torque': 'torque',
	'mounting.orientation': 'orientation',
	'mounting.notes': 'mounting notes',
	'sensitivity.mv_per_unit': 'sensitivity, mV per unit',
	'sensitivity.source': 'where the sensitivity came from',
	'sensitivity.record_sha256': 'calibration record',
	'sensor.make': 'sensor make',
	'sensor.model': 'sensor model',
	'sensor.serial': 'sensor serial number',
	calibration_record_sha256: 'calibration record',
	part_number: 'part number',
	amplifier_gains: 'amplifier settings',
	sample_rate: 'sample rate'
};

/** A phrase of the service's with its item names as the form writes them. */
export function inFormWords(s: string): string {
	let out = s.replace(/^(?:declared|design|station|channels|transformations|unit): /, '');
	for (const [name, words] of Object.entries(ITEM_WORDS)) out = out.replace(new RegExp(`(?<![\\w.])${name.replace('.', '\\.')}(?![\\w.])`, 'g'), words);
	return out;
}

const ITEM_PARTS: Record<string, string> = { design: 'Design', unit: 'Unit', station: 'Station', channels: 'Channel', transformations: 'Transformation', declared: 'Stated' };

/** One difference between the model and the test, as a table row. */
export function differenceWords(i: MimoModelIdentityItem): { where: string; model: string; test: string } {
	const name = ITEM_WORDS[i.name] ?? i.name.replace(/[._]/g, ' ');
	const part = `${ITEM_PARTS[i.part] ?? i.part}${i.channel !== undefined ? ` ${i.channel}` : ''}`;
	return { where: i.part === 'design' || i.part === 'unit' || i.part === 'declared' ? sentence(`${i.part === 'design' && i.name === 'name' ? 'design' : name}`).slice(0, -1) : `${part}: ${name}`, model: i.model ?? 'Not stated', test: i.test ?? 'Not stated' };
}

/** A test at another sample rate than the model's can read as a change with nothing touched. */
export function rateWords(differences: MimoModelIdentityItem[] | undefined): string | null {
	const d = differences?.find((x) => x.part === 'station' && x.name === 'sample_rate');
	return d ? `The model was measured at ${d.model} and this test samples at ${d.test}. The response can read differently for that alone, with nothing touched. Sample at the model's rate to compare like with like.` : null;
}

/** What an abrupt step means for whoever uses the model, as `core.article_model_reading.ABRUPT` says it on the model's own page. */
export const ABRUPT_WORDS = 'The response jumped between levels here. Do not rely on the model between this level and the one below it, or above it, until what changed is known.';
export const jumpedTitle = (n: number): string => (n === 1 ? 'The Response Jumped at One Level' : `The Response Jumped at ${n} Levels`);
/** How a closing survey read when the model was stored, as `core.article_model_reading.CLOSING` says it. */
export const CLOSING_SAID: Record<NonNullable<ModelClimb['closing']>['state'], { word: string; mark: Mark | 'returning'; message: string }> = {
	unchanged: { word: 'Unchanged by This Run', mark: 'pass', message: 'The closing survey matched the opening one.' },
	not_back: { word: 'Not Back Within the Time Allowed', mark: 'returning', message: 'No closing survey matched the opening one within the time or the exposure allowed. That does not say whether the article will come back.' },
	different: { word: 'Different at the End of the Run', mark: 'warn', message: 'The closing surveys did not match the opening one and did not see it coming back. A low-level survey later will show whether it recovers.' },
	not_judged: { word: 'Not Judged', mark: 'unknown', message: 'The closing survey could not be compared with the opening one.' }
};

/** The level a check compares with, where it is not the level read. */
export function checkedWords(l: ModelStatus['level']): string | null {
	return l.checked === undefined || l.checked === l.index ? null : `Level ${l.checked}, the model's survey. A louder level is measured with a drive shaped to the article, which reads a narrow resonance otherwise.`;
}

/** The level read, of those stored, by the model's own number, counted from 0 as its page and Model Finder count. */
export function levelWords(m: Pick<ModelStatus, 'level'>): string {
	const l = m.level;
	const of = l.of === 1 ? 'The one level stored' : `Level ${l.index}, ${l.chosen === 'highest' ? 'the highest' : `the nearest to ${l.asked_db} dB`} of the ${l.of} stored`;
	return `${of}, ${signed(l.overall_db, 1)} dB from the model's own reference`;
}

export function lastCheck(m: ModelStatus | null | undefined): MimoModelCheck | null {
	return m?.checks.at(-1) ?? null;
}

/** A person's answer, kept beside the checks with the reading it answers: not another check. */
export function isAcknowledgment(c: MimoModelCheck): boolean {
	return c.closes !== undefined || c.action.kind === 'accepted_by_person';
}

/** The last check that read something of its own. */
export function lastReading(m: ModelStatus | null | undefined): MimoModelCheck | null {
	return m?.checks.findLast((c) => !isAcknowledgment(c)) ?? lastCheck(m);
}

/** A reading against the refresh, or against the check before the run, beside the reading against the measurement. */
export interface OtherReading {
	id: 'refresh' | 'before';
	label: string;
	verdict: MimoModelVerdict;
	decided: ModelDecided | null;
}

/** The same burst against what else the service compared it with. The measurement's own reading is the check's. */
export function otherReadings(c: MimoModelCheck, used?: RefreshUsed): OtherReading[] {
	const out: OtherReading[] = [];
	const row = (id: OtherReading['id'], label: string, x: { verdict: MimoModelVerdict; decided?: ModelDecided | null }) => out.push({ id, label, verdict: x.verdict, decided: x.decided ?? null });
	if (c.against_refresh) row('refresh', `Against ${refreshAt(c.against_refresh.seq, used)}`, c.against_refresh);
	if (c.against_before) row('before', "Against this run's check before the test", c.against_before);
	return out;
}

/** Which measurement the run starts from: the model's own, or the refresh kept from a later check. */
export function refreshWords(r: ModelStatus['refresh'] | null | undefined, mode?: MimoModelMode | null): string | null {
	if (!r) return null;
	// In Compare the run identifies for itself.
	const does = mode === 'compare' ? 'The run is compared with' : 'The run starts from';
	const used = r.used
		? `${does} the model's refresh of ${when(r.used.at_unix)} (ledger entry ${r.used.seq}). Every check is read against the measurement as well.`
		: `${does} the model as it was measured.`;
	return r.problem ? `${used} A newer refresh could not be used: ${sentence(r.problem)}` : used;
}

/** The setup's standing, with the unit first: a unit nobody can tell is not "the same unit". */
export function setupWords(setup: MimoModelSetupState, unit?: Pick<MimoModelIdentityItem, 'outcome'> | null, because: string[] = []): { word: string; mark: Mark; text: string } {
	if (setup === 'remounted' && unit && unit.outcome !== 'same') return { word: 'Unit Not Known', mark: 'unknown', text: 'Give the serial number: the model and this test must both state it to say this is the same unit.' };
	// Declared untouched, and not the model's setup all the same: say what differs.
	if (setup === 'remounted' && because.length && !because.some((b) => /declared the setup untouched/.test(b))) return { ...SETUP_WORDS.remounted, word: 'Not the Same Setup', text: `The same unit, declared untouched, but the setup is not the model's. ${sentence(inFormWords(because[0]))}` };
	return SETUP_WORDS[setup];
}

/** What the run does next, once it takes the model or the test's own identification. */
export interface WhatNext {
	levels: number[];
	/** Each level waits for the operator. */
	manual: boolean;
	/** The setup stops the run for a review before it drives. */
	review: boolean;
}

const LADDER_SAID = 6;

/** The schedule in a line: "-12, -6, then 0 dB". */
export function ladderWords(levels: number[]): string {
	const db = levels.map((l) => formatNumber(Number(l.toFixed(1)), 4));
	if (db.length === 0) return 'the first level';
	if (db.length === 1) return `${db[0]} dB`;
	return db.length > LADDER_SAID ? `${db[0]} dB, and up in ${db.length} levels to ${db[db.length - 1]} dB` : `${db.slice(0, -1).join(', ')}, then ${db[db.length - 1]} dB`;
}

/** Whether the drive starts by itself, and at what. */
export function nextWords(n: WhatNext, short = false): string {
	if (n.review) return 'the run stops for your review, and nothing is driven until you proceed.';
	if (n.manual) return `the drive starts at once, at ${n.levels.length ? `${formatNumber(n.levels[0], 4)} dB` : 'the first level'}, and waits there for you.`;
	return short ? 'the drive starts at once, 6 dB below full level, and then goes to full level.' : `the drive starts at once: ${ladderWords(n.levels)}.`;
}

/** What answering a hold does, and the word on the button that does it. */
export interface Answer {
	confirm: string;
	title: string;
	then: string;
}

/** What ended the burst before it was over, or null. An answer to it judges nothing: it allows another check. */
export function endedEarly(m: ModelStatus | null | undefined): 'limit_reached' | 'over_prediction' | null {
	const because = m?.hold?.because ?? [];
	return because.includes('limit_reached') ? 'limit_reached' : because.includes('over_prediction') ? 'over_prediction' : null;
}

/** Why a run that no check could judge plays no other burst. One held under a quiet test is not repeated. */
export function noMoreBursts(m: Pick<ModelStatus, 'bursts'> | null | undefined): string {
	return (m?.bursts.left ?? 0) > 0 ? 'Another check burst would read no better' : 'No check burst is left, and none could be judged';
}

/** The gauges of the test that no check reads, or null. */
export function notCheckedWords(m: ModelStatus | null | undefined): string | null {
	const g = m?.not_checked ?? [];
	return g.length ? `Not checked, since the model does not hold ${g.length === 1 ? 'it' : 'them'}: ${g.map((x) => `channel ${x.channel} (${x.label})`).join(', ')}.` : null;
}

export function answerOf(m: ModelStatus, n: WhatNext): Answer {
	const because = m.hold?.because ?? [];
	const early = endedEarly(m) !== null;
	if (early && m.bursts.left > 0) return { confirm: 'Allow Another Check', title: 'Allow Another Check', then: 'Nothing is driven when you confirm. The run waits, and you may run the check again.' };
	if (m.waiting === 'identify' || early) return { confirm: 'Identify With This Reason', title: 'Let the Run Identify Instead', then: "The drive starts as soon as you confirm: the run plays its own identification, and the model is only compared with what it finds. " + sentence(`after that, ${nextWords(n)}`) };
	const title = onlyEarlierHold(m) ? (because.includes('ledger_unusable') ? 'Go On With a New Ledger' : 'Go On After an Earlier Hold') : 'Go On With This Reading';
	const step = m.mode === 'start_at_level' ? " Start at Level becomes Step: the run keeps the setup's own schedule." : '';
	return n.review
		? { confirm: 'Go On With This Reason', title, then: m.mode === 'compare' ? sentence(`when you confirm, ${nextWords(n)}`) : `When you confirm, the run takes the model and ${nextWords(n).replace(/^the run /, '')}${step}` }
		: { confirm: 'Start the Schedule With This Reason', title, then: `${sentence(nextWords(n).replace('at once', 'as soon as you confirm'))}${step}` };
}

/** Under this a reason says nothing to the one who reads it later. */
export const REASON_LEAST = 10;

/** Why a reason cannot be given as it stands, or null. */
export function reasonWhy(name: string, reason: string): string | null {
	if (!name.trim()) return 'Give your name.';
	return reason.trim().length < REASON_LEAST ? `Say why, in at least ${REASON_LEAST} characters.` : null;
}

type RefreshUsed = NonNullable<ModelStatus['refresh']>['used'];

/** A refresh by the day and time it was kept, where the run says it, or by its ledger entry. */
function refreshAt(seq: number, used?: RefreshUsed): string {
	return used?.seq === seq ? `its refresh of ${when(used.at_unix)}` : `its refresh, ledger entry ${seq}`;
}

/** By how much, with the gauge when it is a gauge's, and what else decided. */
function byWords(d: ModelDecided): string {
	return `${change(d.value)}${d.channel === null ? '' : ` on channel ${d.channel}`}${besides(d)}`;
}

const readsCurrent = (x: Pick<MimoModelCheck, 'verdict' | 'would_read'>) => (x.verdict === 'compared_only' ? x.would_read : x.verdict) === 'current';

/** The verdict in one line, with which reading it is about: a refresh in force decides, not the measurement. */
export function verdictWords(c: MimoModelCheck, used?: RefreshUsed): string | null {
	const a = c.against_refresh;
	const own = c.decided;
	const theirs = a?.decided;
	if (!a || !own || !theirs) return null;
	const at = refreshAt(a.seq, used);
	const measured = readsCurrent(c) ? 'Reads as the model was measured' : `Differs from the measurement by ${byWords(own)}`;
	const refresh = readsCurrent(a) ? `reads as ${at}` : `differs from ${at} by ${byWords(theirs)}`;
	return `${measured}, and ${refresh}. ${a.decides ? 'The run starts from the refresh, so the verdict is the one against it.' : 'The verdict is the one against the measurement.'}`;
}

/** What the verdict a run goes by was decided on: the refresh's reading where that decides. */
export function deciding(c: MimoModelCheck): (ModelDecided & { of: string }) | null {
	const a = c.against_refresh;
	const d = a?.decides ? a.decided : c.decided;
	return d ? { ...d, of: a?.decides ? 'the refresh' : 'the model' } : null;
}

/** That number for a line with no room for more than what decided. */
export function shortWords(d: ModelDecided): string {
	const at = `${change(d.value)}${d.channel === null ? '' : ` on channel ${d.channel}`}`;
	const aside = d.bands_not_judged?.length ? `, ${d.bands_not_judged.length === 1 ? `the ${hz(d.bands_not_judged[0].center_hz)} Hz band` : `${d.bands_not_judged.length} bands`} not judged` : '';
	if (d.by === 'resonance_moved') return `${at}, ${d.resonance ? `resonance ${d.resonance.mode} moved ${signed(d.resonance.shift_percent, 2)}%` : 'a resonance moved'}${aside}`;
	return `${d.by === 'resonance' ? `A resonance came or went, ${at}` : d.by === 'gauge_not_judged' ? `${at}, a gauge not judged` : at}${aside}`;
}

/** Where the number a person signs for stands against the gates. */
export function differsWords(c: MimoModelCheck): string | null {
	const d = deciding(c);
	if (!d) return null;
	const label = c.gauges.find((g) => g.channel === d.channel)?.label;
	const gauge = d.channel === null ? '' : ` on channel ${d.channel}${label ? ` (${label})` : ''}`;
	return `This check differs from ${d.of} by ${change(d.value)}${gauge}, in the third-octave band at ${hz(d.center_hz)} Hz${besides(d)}. Under ${gateValue(c.gates.current_below)} reads Current, over ${gateValue(c.gates.changed_above)} reads Changed.`;
}

/**
 * What a run that identified by itself says across its page: the model it was compared with reads
 * another article, or one gauge stands apart. Null when there is nothing to say.
 */
export function bannerWords(m: ModelStatus | null | undefined, state: string | null): { head: string; text: string } | null {
	if (!m || m.held || m.mode_in_force !== 'compare') return null;
	const c = m.checks.findLast((x) => x.kind === 'before_test' && !isAcknowledgment(x));
	if (!c) return null;
	const ended = state === 'finished';
	const uses = ended ? 'The run used its own identification and nothing of the model.' : m.waiting === 'acknowledge' ? 'Nothing is driven until a person gives a reason.' : state === 'review' ? 'Nothing drives at test level until you proceed.' : 'The run goes on with its own identification.';
	const a = c.against_refresh?.decides ? c.against_refresh : c;
	if (a.verdict === 'changed' || a.would_read === 'changed') {
		const w = deciding(c);
		return { head: a.verdict === 'changed' ? 'Changed Since the Model' : 'Would Read Changed', text: `The response differs from the stored model's${w ? ` by ${change(w.value)} at ${hz(w.center_hz)} Hz${w.channel === null ? '' : ` on channel ${w.channel}`}${besides(w)}` : ''}. ${uses} ${ended ? 'Find' : 'Stop and find'} out why before trusting ${ended ? 'the test' : 'the article to it'}.` };
	}
	if (a.alarms.one_gauge) return { head: 'One Gauge Reads Apart From the Rest', text: `${oneGaugeWords(c)} ${uses}` };
	return null;
}

/** The state with the model of a `<prefix>.model` event in it; an event of another run changes nothing. */
export function withModel<S extends { run_id: string | null; model?: ModelStatus }>(s: S | null, ev: { run_id?: string | null; model?: ModelStatus | null }): S | null {
	if (!s || !ev.model || s.run_id !== ev.run_id) return s;
	return { ...s, model: ev.model };
}

// --- the burst ---------------------------------------------------------------------------------

/** One channel of a check burst against the test, as a row. */
export interface BurstRow {
	channel: number;
	label: string;
	burst: string;
	test: string;
	rms: string;
	peak: string;
}

const db1 = (v: number | null) => (v === null ? '-' : `${signed(v, 1)} dB`);

export function burstRows(b: ModelBurst): BurstRow[] {
	const loud = (x: { rms: number; peak: number }, unit: string) => `${formatNumber(x.rms, 3)} ${unit} rms, ${formatNumber(x.peak, 3)} ${unit} peak`;
	return b.channels.map((c) => ({ channel: c.channel, label: c.label, burst: loud(c.burst, c.unit), test: loud(c.test, c.unit), rms: db1(c.rms_db), peak: db1(c.peak_db) }));
}

/** What a burst is worth in plays of the test, or null for a test that dwells. */
export function playsWords(b: ModelBurst): string | null {
	if (b.plays === null) return null;
	const n = b.plays < 1 ? formatNumber(b.plays, 2) : String(Math.round(b.plays));
	return `In rms squared times seconds, one burst is about ${n} ${n === '1' ? 'play' : 'plays'} of the test.`;
}

/** What a part of the burst plays at, and how far it is. */
export function playingWords(p: ModelPlaying, left: number): string {
	const at = Math.abs(p.level_db) < 0.05 ? 'at its own level' : `${formatNumber(Math.abs(p.level_db), 3)} dB under its own level`;
	return `${p.after ? 'Checking after the run' : 'Checking'}: part ${p.part} of ${p.parts}, ${at}, ${Math.max(0, Math.round(left))} s left.`;
}

// --- what went wrong ------------------------------------------------------------------------------

/** What is said behind a reading whose hold the model's ledger could not take. */
export function onlyInRegister(m: MimoModelStatus): string {
	const kept = m.hold?.recorded === true && m.checks.at(-1)?.ledger_seq === null;
	return kept ? " The model's ledger could not take the hold, so the service's register of holds keeps it." : '';
}

/** A refusal's words without the computer's own: no error numbers, whole hashes or file grammar. */
export function plainWords(message: string): string {
	return message
		.replace(/(?:Read-only file system|The media is write protected\.)(?: \(os error \d+\))?/g, 'that disk or folder can only be read, so nothing can be written there')
		.replace(/(?:Not a directory|The directory name is invalid\.)(?: \(os error \d+\))?/g, 'that is a file or runs through one, not a folder')
		.replace(/(?:Permission denied|Access is denied\.)(?: \(os error \d+\))?/g, 'this computer does not let the control service in there')
		.replace(/(?:No such file or directory|The system cannot find the (?:file|path) specified\.)(?: \(os error \d+\))?/g, 'there is nothing at that path')
		.replace(/the text is not JSON this format accepts: line (\d+):[^.]*/g, 'the file is damaged or is not a model (line $1)')
		.replace(/ \(os error \d+\)/g, '')
		// a run's own name starts with the time it began, UTC
		.replace(/\brun (\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)-[0-9a-f]{8}\b/g, (_, y, mo, d, h, mi, s) => `run of ${when(Date.UTC(+y, +mo - 1, +d, +h, +mi, +s) / 1000)}`)
		.replace(/(sha256:[0-9a-f]{12})[0-9a-f]{52}/g, '$1...');
}

// --- the model against the setup -----------------------------------------------------------------

type Compared = NonNullable<MimoModelPreview['comparison']>;
/** A row of the channel table, as far as a model's row is looked up in it. */
export interface TableRow {
	index: number;
	enabled: boolean;
	role: string;
	description: string;
}

const ROLE_WORDS: Record<string, string> = { control: 'a control', monitor: 'a monitor', limit: 'a limit channel', drive: 'the drive' };

/** The model's gauge that this test has in its table with another job, by its label or its place in the table. */
function otherRole(row: { channel: number; label: string }, rows: TableRow[]): TableRow | null {
	return rows.find((r) => r.enabled && r.role !== 'drive' && r.description.trim() !== '' && r.description.trim() === row.label.trim()) ?? null;
}

/** The channels only one side has, each in a sentence that says what to do. */
export function channelWords(i: Pick<Compared['identity'], 'only_in_model' | 'only_in_test'>, rows: TableRow[], oneControl: boolean): string[] {
	const placeless = (side: MimoModelRow[]) => side.filter((r) => r.has_place === false).map((r) => r.label || `channel ${r.channel}`);
	const [inModel, inTest] = [placeless(i.only_in_model), placeless(i.only_in_test)];
	const place = 'a node and direction, and a gauge a channel type';
	const fix = [
		inModel.length ? `The model was stored with no whole place for ${inModel.join(', ')}, so no test can match it. Give each channel ${place} in the channel table, then measure the model again.` : '',
		inTest.length ? `This test has no whole place for ${inTest.join(', ')}. Give each channel ${place} in the channel table.` : ''
	].filter(Boolean);
	if (fix.length) return fix;
	const model = i.only_in_model.map((r) => {
		const here = otherRole(r, rows);
		if (here?.role === 'control') return `The model's ${r.label} is at another node or direction, or is another channel type, than this test's channel of that name.`;
		if (!here) return `The model's ${r.label || `channel ${r.channel}`} is not among the control and limit channels of this test.`;
		return `${r.label} is a control or limit channel in the model and ${ROLE_WORDS[here.role] ?? here.role} in this test.${oneControl ? ' This test type takes a model stored with one control.' : ''}`;
	});
	return [...new Set([...model, ...i.only_in_test.map((r) => `This test's ${r.label || `channel ${r.channel}`} is not in the model.`)])];
}

/** Why a load that stands in for identification is refused whatever else is entered, in one sentence. */
export function refusedWords(c: Compared, rows: TableRow[], oneControl: boolean): string | null {
	const first = c.cannot_stand_in_because[0];
	if (!first) return null;
	if (/no match/.test(first)) return channelWords(c.identity, rows, oneControl)[0] ?? sentence(inFormWords(first));
	const at = first.match(/^the (design|fixture|station) differs/);
	if (at?.[1] === 'design') return "This is a model of another design, so it cannot take the place of this test's identification.";
	if (at?.[1] === 'fixture') return "The model was measured on another fixture, so it cannot take the place of this test's identification.";
	return sentence(inFormWords(first));
}
