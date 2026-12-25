/**
 * A run started from a stored model, as the setup and the run's screens hold it: what the
 * operator enters to store or load one, what is sent, why a step waits, and the control
 * service's words for a comparison and a check in the screen's own. Pure: the store keeps the
 * draft and sends it. The service compares, checks and decides; nothing here judges a model.
 */

import type {
	MimoModelCheck,
	MimoModelExtent,
	MimoModelGauge,
	MimoModelGaugeReading,
	MimoModelHoldReason,
	MimoModelIdentity,
	MimoModelIdentityItem,
	MimoModelLoadParams,
	MimoModelLedger,
	MimoModelLedgerEntry,
	MimoModelMode,
	MimoModelPreview,
	MimoModelPreviewParams,
	MimoModelSetupState,
	MimoModelSorting,
	MimoModelStatus,
	MimoModelStoreParams,
	MimoModelVerdict,
	MimoStatus
} from '$lib/protocol/mimo';
import { formatFixed, formatNumber } from '$lib/viz/format';
import { canonical } from './mimoSetup';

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
	/** Models stored or loaded here before, newest first. */
	recent: RecentModel[];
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
		mode: 'step',
		level_db: null,
		check_after: false,
		store_path: '',
		identity: { design: '', part_number: '', revision: '', serial: '', fixture: '', fixture_part: '', fixture_serial: '', fasteners: '', torque: '', orientation: '', notes: '', gains: {} },
		recent: []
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
		if (!Array.isArray(out.recent)) out.recent = [];
		if (out.source !== 'model') out.source = 'identify';
		if (out.mode !== 'compare') out.mode = 'step';
		out.hash = '';
		return out;
	} catch {
		return base;
	}
}

export function remember(recent: RecentModel[], m: RecentModel): RecentModel[] {
	return [m, ...recent.filter((r) => r.path !== m.path)].slice(0, RECENT_KEPT);
}

/** A model's design and unit in a line: "Bracket, B-1, revision A, serial SN 1". */
export function modelName(m: Pick<MimoModelStatus, 'design' | 'unit'>): string {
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

/** `untouched` is the reason given, or null when nobody declared the setup untouched. */
export function loadParams(d: ModelDraft, untouched: string | null, drives: number[]): MimoModelLoadParams {
	return {
		path: d.path.trim(),
		content_hash: d.hash.trim(),
		mode: d.mode,
		...(d.level_db !== null ? { level: { overall_db: d.level_db } } : {}),
		identity: identityParams(d.identity, drives),
		...(untouched !== null ? { untouched: { reason: untouched.trim() } } : {}),
		// Compare plays nothing made from the model unless it is asked to, and the screen does not ask.
		check_after: d.mode !== 'compare' && d.check_after
	};
}

/** What a preview is asked with: a load's members that say which model, and what is on the station. */
export function previewParams(d: ModelDraft, untouched: string | null, drives: number[]): MimoModelPreviewParams {
	const { path, level, identity, untouched: said } = loadParams(d, untouched, drives);
	return { path, ...(level ? { level } : {}), identity, ...(said ? { untouched: said } : {}) };
}

/** The part of a load the comparison of the setup rests on, as a key: not the mode, the level or the check after. */
export function comparedKey(p: MimoModelLoadParams): string {
	return canonical({ path: p.path, content_hash: p.content_hash, identity: p.identity ?? {}, untouched: p.untouched ?? null });
}

// --- why a step waits ------------------------------------------------------------------------

/** Why what is entered cannot be stored or loaded, by what is missing, or null. */
export function identityWhy(d: IdentityDraft, article: string): string | null {
	if (!d.design.trim() && !article.trim()) return "Name the article's design, here or as the test article on the Run Record tab.";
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

export function loadWhy(d: ModelDraft, untouched: string | null, article: string): string | null {
	const own = previewWhy(d, untouched);
	if (own) return own;
	if (!d.hash) return 'Preview the model first: a load takes the model you have seen.';
	return identityWhy(d.identity, article);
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
export function startAtLevelWhy(x: { said: ModelSaid | null; key: string; manual: boolean; refused: { key: string; message: string } | null }): string | null {
	if (x.manual) return 'Start at Level shortens an automatic schedule; this one is manual.';
	if (x.refused && x.refused.key === x.key) return x.refused.message;
	if (!x.said) return 'Preview the model with the setup applied first: the control service then says whether this setup allows it.';
	if (x.said.key !== x.key) return 'What is entered has changed since the control service compared it. Preview the model again.';
	if (x.said.setup !== 'same') return `Only for the same unit on a setup nobody has touched. ${x.said.because.length ? sentence(x.said.because[0]) : SETUP_WORDS[x.said.setup].text}`;
	if (x.said.refusal) return x.said.refusal;
	return null;
}

/** The status with a `mimo_random.model` event's model in it; an event of another run changes nothing. */
export function withModel(s: MimoStatus | null, ev: { run_id?: string | null; model?: MimoModelStatus | null }): MimoStatus | null {
	if (!s || !ev.model || s.run_id !== ev.run_id) return s;
	return { ...s, model: ev.model };
}

// --- words -----------------------------------------------------------------------------------

/** A phrase of the service's as a sentence. */
export function sentence(s: string): string {
	const t = s.trim();
	if (!t) return '';
	return t[0].toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? '' : '.');
}

export const MODE_WORDS: Record<MimoModelMode, { label: string; help: string }> = {
	compare: { label: 'Compare', help: 'The run identifies as it always does, then says how that differs from the model. Nothing of the model is used. It holds for a person when one gauge disagrees with the rest.' },
	step: { label: 'Step', help: "The model stands in for identification. The schedule is the setup's own." },
	start_at_level: { label: 'Start at Level', help: "The model stands in for identification, and the start is shortened: the run engages 6 dB below full level, compares the response with the model's prediction, and goes to full level. Too far off, it goes back to the setup's schedule." }
};

export type Mark = 'pass' | 'warn' | 'fail' | 'unknown' | 'compared';

/** Each verdict by its own word and its own shape; color only follows. */
export const VERDICT_WORDS: Record<MimoModelVerdict, { word: string; mark: Mark; next: string }> = {
	current: { word: 'Current', mark: 'pass', next: "The response is the model's." },
	drifted: { word: 'Drifted', mark: 'warn', next: "Between the gates, or a gauge could not be judged. The run keeps the setup's schedule." },
	changed: { word: 'Changed', mark: 'fail', next: 'Over the upper gate, or a resonance came or went. The run holds.' },
	not_judged_setup: { word: 'Not Judged (Setup)', mark: 'unknown', next: 'The input or the setup is at fault, so nothing is said of the article. Correct it and check again.' },
	not_judged_burst: { word: 'Not Judged (Burst)', mark: 'unknown', next: 'The burst was too short or too quiet to tell.' },
	compared_only: { word: 'Compared Only', mark: 'compared', next: "The unit or the setup is not the model's own, so the reading is given no verdict." }
};

export const SETUP_WORDS: Record<MimoModelSetupState, { word: string; mark: Mark; text: string }> = {
	same: { word: 'Same Setup', mark: 'pass', text: 'The same unit, on a setup declared untouched since the model was measured.' },
	remounted: { word: 'Re-mounted', mark: 'compared', text: 'The same unit, on a setup not declared untouched.' },
	other_unit: { word: 'Other Unit', mark: 'warn', text: 'Another unit of the design, so a difference includes the unit.' },
	partial: { word: 'Not Fully Stated', mark: 'unknown', text: 'Not enough is stated on both sides to say it is the same unit and setup.' }
};

const MADE_WORDS: Record<MimoModelPreview['made']['by'], string> = {
	model_finder: 'By a survey made for the model',
	stored_from_test: 'Stored from a test',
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

/** One check in the ledger, beside its verdict: how far off, and on what unit. */
export function ledgerWords(e: MimoModelLedgerEntry): string {
	return [e.worst_third_octave ? `worst band ${change(e.worst_third_octave.value)} at ${formatNumber(e.worst_third_octave.center_hz, 4)} Hz` : '', e.unit_serial ? `serial ${e.unit_serial}` : 'serial number not stated'].filter(Boolean).join(', ');
}

export const PATTERN_WORDS: Record<MimoModelSorting['pattern'], string> = {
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
	over_prediction: 'A gauge read far over what the model predicts, so the burst was ended',
	unsorted: 'The change fits none of the known patterns'
};

/** Why a check left the run holding, each as a short line. */
export const HOLD_WORDS: Record<MimoModelHoldReason, string> = {
	over_upper_gate: 'Over the upper gate',
	common_gain: 'One gain on the drives',
	one_gauge: 'The change is at one gauge',
	resonance: 'A resonance came or went',
	polarity: 'A channel states the other polarity',
	over_prediction: 'Far over the prediction',
	setup_fault: 'A gauge could not be used',
	burst_not_judged: 'The burst could not be judged',
	earlier_hold: 'An earlier hold was not acknowledged',
	ledger_unusable: 'The record of earlier checks cannot be used'
};

/** The hold an earlier run left open, and what it does to the next one. */
export function openHoldWords(h: NonNullable<MimoModelLedger['open_hold']>): string {
	const next = 'Nobody has acknowledged it, so the next run from a stored model on this setup holds for a person after its check, whichever model it uses and whatever that reads.';
	if (h.test === 'model_finder') return `The Model Finder run ${h.run_uid}${h.unit_serial ? ` on serial ${h.unit_serial}` : ' on a unit whose serial number was not stated'} was held${h.why ? `: ${h.why}` : ''}. ${next}`;
	return `A check of the model in ${h.folder} read ${VERDICT_WORDS[h.verdict].word}${h.unit_serial ? ` on serial ${h.unit_serial}` : ' on a unit whose serial number was not stated'} and held its run ${h.run_uid}${h.why ? `: ${h.why}` : ''}. ${next}`;
}

/** A record of earlier checks that cannot be used, and what it does to the next run. */
export function ledgerProblemWords(problem: string): string {
	return `${problem} So a hold that nobody has acknowledged may be missed, and a run that uses this model holds for a person after its check. Put the right file back, or go on with a reason: that starts a new one, and the old file is kept.`;
}

/** A hold that cannot be kept now, which the service says, and what can be done meanwhile. */
export function notRecordedWords(why: string): string {
	return `${why} Each load in Step or Start at Level tries again. Compare uses nothing of the model and can be loaded.`;
}

/** Where a person's acknowledgment was kept: the model's ledger and the service's register, or
 * the register alone, `ledger` saying whether the ledger was left as it is on purpose. */
export function recordedWords(files: string[], ledger = false): string {
	if (!files.length) return '';
	return files.length > 1 ? `Recorded in ${files.join(' and ')}.` : ledger ? `Recorded in the service's register of holds, ${files[0]}.` : `The model's ledger could not take it. Recorded in the service's register of holds only, ${files[0]}.`;
}

/** The folders that have this identification already. */
export function alreadyStoredWords(folders: string[]): string {
	return `The same measurement is already stored in ${folders.join(', ')}. A hold on one of these folders is a hold on all of them.`;
}

/** Whether the run waits on a person's reason only for what came before it. */
export function onlyEarlierHold(m: MimoModelStatus | null | undefined): boolean {
	return !!m?.hold && m.hold.because.every((b) => b === 'earlier_hold' || b === 'ledger_unusable');
}

/** Whether the run waits because a response far over the model's prediction ended the burst. */
export function overPrediction(m: MimoModelStatus | null | undefined): boolean {
	return !!m?.hold?.because.includes('over_prediction');
}

/** How many check bursts a run may still play. */
export function burstsWords(b: MimoModelStatus['bursts']): string {
	const left = b.left === 0 ? 'none left' : `${b.left} left`;
	return `${b.played} of ${b.played + b.left} played, ${left}`;
}

/** Under this share of the band's lines the service does not judge a gauge. */
const GAUGE_JUDGED = 0.5;

/** One gauge of a check by its mark and word, beside how far off it reads. */
export function gaugeReadingWords(g: MimoModelGaugeReading, gates: MimoModelCheck['gates']): { mark: Mark; word: string } {
	if (g.changed) return g.worst && g.worst.value > gates.changed_above ? { mark: 'fail', word: 'Over the upper gate' } : { mark: 'warn', word: 'Between the gates' };
	if (g.judged < GAUGE_JUDGED) return { mark: 'unknown', word: `Not judged: ${Math.round(g.judged * 100)}% of the lines` };
	return { mark: 'pass', word: 'Under the lower gate' };
}

/** The gauge that reads the most by itself. */
export function worstGauge(c: Pick<MimoModelCheck, 'gauges'>): MimoModelGaugeReading | null {
	return c.gauges.reduce<MimoModelGaugeReading | null>((a, g) => (g.worst && g.worst.value > (a?.worst?.value ?? -1) ? g : a), null);
}

export function gaugeWords(g: MimoModelGauge): string {
	return `the model's channel ${g.channel}${g.node !== undefined ? ` at ${g.node}${g.direction ?? ''}` : ''}`;
}

/** What the check sorted, with what it names. */
export function sortingWords(s: MimoModelSorting): string {
	const more = [
		s.gauges?.length ? s.gauges.map(gaugeWords).join(', ') : '',
		s.modes?.length ? `${s.modes.length === 1 ? 'resonance' : 'resonances'} ${s.modes.join(', ')}` : '',
		s.gain_change_db !== undefined ? `${signed(s.gain_change_db, 2)} dB` : '',
		s.delay_change_s !== undefined ? `${formatNumber(s.delay_change_s * 1e6, 3)} microseconds` : '',
		s.note ?? ''
	].filter(Boolean);
	return `${PATTERN_WORDS[s.pattern] ?? s.pattern.replaceAll('_', ' ')}${more.length ? ` (${more.join('; ')})` : ''}.`;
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
	return `${v > 0 ? '+' : ''}${v.toFixed(digits)}`;
}

/** A difference from the model as the reading's figure: 0.05 is five percent of the response. */
export function change(v: number): string {
	return formatFixed(v, 3);
}

/** Where a reading stands against the gates, in words. */
export function gateWords(c: Pick<MimoModelCheck, 'reading' | 'gates' | 'verdict'>): string | null {
	const v = c.reading?.worst_third_octave.value;
	if (v === undefined || c.verdict.startsWith('not_judged')) return null;
	if (v < c.gates.current_below) return 'Under the lower gate';
	return v > c.gates.changed_above ? 'Over the upper gate' : 'Between the gates';
}

const ITEM_PARTS: Record<string, string> = { design: 'Design', unit: 'Unit', station: 'Station', channels: 'Channel', transformations: 'Transformation', declared: 'Stated' };

/** One difference between the model and the test, as a table row. */
export function differenceWords(i: MimoModelIdentityItem): { where: string; model: string; test: string } {
	const name = i.name.replace(/[._]/g, ' ');
	const part = `${ITEM_PARTS[i.part] ?? i.part}${i.channel !== undefined ? ` ${i.channel}` : ''}`;
	return { where: `${part}: ${name}`, model: i.model ?? 'Not stated', test: i.test ?? 'Not stated' };
}

/** The level read, of those stored. */
export function levelWords(m: Pick<MimoModelStatus, 'level'>): string {
	const l = m.level;
	const of = l.of === 1 ? 'The one level stored' : `Level ${l.index + 1} of ${l.of}, ${l.chosen === 'highest' ? 'the highest' : `the nearest to ${l.asked_db} dB`}`;
	return `${of}, ${signed(l.overall_db, 1)} dB from the reference`;
}

export function lastCheck(m: MimoModelStatus | null | undefined): MimoModelCheck | null {
	return m?.checks.at(-1) ?? null;
}
