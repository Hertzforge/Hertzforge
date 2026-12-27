/**
 * Plain words for a MIMO TWR run: what the run is doing, how it ended and what stopped it (naming
 * the channel), the prediction's hold, the ladder. Display only: every number is the service's,
 * and nothing here computes a measurement. Plays are numbered from 1 on screen; a row's `index`
 * counts from 0. Channels are named by their channel table id ("Control 3" is the table's row 3).
 */

import type {
	MimoTwrControlPrediction,
	MimoTwrEnd,
	MimoTwrOutcome,
	MimoTwrPhase,
	MimoTwrPlayRow,
	MimoTwrPrediction,
	MimoTwrRunState,
	MimoTwrState,
	MimoTwrTrip,
	MimoTwrTripKind,
	MimoTwrUnseenDrive,
	MimoTwrUnseenHoldChoice
} from '$lib/protocol/mimoTwr';
import type { Status } from '$lib/protocol/types';
import { formatNumber } from '$lib/viz/format';
import { clock } from '../words';

export const MTWR_OUTCOME_WORDS: Record<MimoTwrOutcome, string> = {
	completed: 'Completed',
	operator_stop: 'Stopped on Command',
	operator_abort: 'Aborted on Command',
	safe_stop: 'Stopped by a Guard',
	aborted: 'Aborted by a Protection',
	not_converged: 'Stopped: A Rung Did Not Pass',
	law_fault: 'Stopped: No Usable Drive From the Control Law',
	fault: 'Stopped on a Fault'
};

export function mtwrOutcomeTone(outcome: MimoTwrOutcome): Status {
	if (outcome === 'completed') return 'pass';
	if (outcome === 'operator_stop') return 'info';
	return 'fail';
}

export const MTWR_PHASE_WORDS: Record<MimoTwrPhase, string> = {
	idle: 'Idle',
	feasibility_blocked: 'A check before arming failed',
	armed: 'Station open, nothing driven',
	sysid: 'Identifying the structure',
	predicting: 'Predicting what the drives can reach',
	coherence_hold: 'Held: identification did not reach its coherence',
	prediction_hold: 'Held: a control cannot reach its reference',
	unseen_drive_hold: 'Held: the next play has too much unseen drive or drive outside the band',
	awaiting_review: 'Prediction ready, waiting for you',
	iterating: 'Playing a correction',
	playing: 'Playing a repeat at full level',
	waiting: 'Between plays',
	holding: 'The level is ready to leave, waiting for you',
	stopping: 'Stopping after this play',
	stopped: 'Stopped',
	aborted: 'Aborted'
};

export const MTWR_STATE_WORDS: Record<MimoTwrRunState, string> = {
	unconfigured: 'Setup Not Applied',
	configured: 'Ready to Arm',
	blocked: 'Blocked',
	armed: 'Armed',
	running: 'Running',
	review: 'Holding for Review',
	held: 'Held',
	stopping: 'Stopping',
	finished: 'Finished'
};

const num = (v: number, d = 4) => formatNumber(v, d);

/** What tripped, in a sentence that names the channel. */
export const TRIP_WORDS: Record<MimoTwrTripKind, (t: MimoTwrTrip) => string> = {
	envelope: (t) => `Control ${t.channel} left its envelope's abort band: ${num(t.value)} against ${num(t.bound)}`,
	limit_peak: (t) => `Limit channel ${t.channel} went over its peak bound: ${num(t.value)} against ${num(t.bound)}`,
	limit_rms: (t) => `Limit channel ${t.channel} went over its running rms bound: ${num(t.value)} against ${num(t.bound)}`,
	drive_vpk: (t) => `Drive ${t.channel} went over its ceiling: ${num(t.value)} V pk against ${num(t.bound)} V`,
	input_overload: (t) => `Channel ${t.channel} overloaded its input range`,
	response_lost: (t) => `The response on channel ${t.channel} was lost`,
	alignment: (t) => `The response on channel ${t.channel} did not line up with its reference`,
	divergence: (t) => `The error grew for ${num(t.value, 3)} plays in a row (the limit is ${num(t.bound, 3)})`,
	not_converged: (t) => `A level spent its plays without a pass: the worst error was ${num(t.value, 3)} % against a gate of ${num(t.bound, 3)} %`,
	law_fault: (t) => `The control law gave no usable drive ${num(t.value, 3)} times in a row`,
	operator: () => 'The operator ended the run',
	station: () => 'The station stopped delivering frames',
	unseen_share: (t) => `The unseen drive (all drive outside the band and, with more drives than controls, the part the controls do not see) carried ${num(t.value, 3)} % of the drive's energy, against a limit of ${num(t.bound, 3)} %`,
	unseen_peak: (t) =>
		`The unseen drive (all drive outside the band and, with more drives than controls, the part the controls do not see) peaked at ${num(t.value, 3)} % of ${t.channel ? `drive ${t.channel}'s` : 'its'} ceiling, against a limit of ${num(t.bound, 3)} %`
};

/** The unseen drive's hold choices, as the hold card offers them. */
export const UNSEEN_CHOICE_WORDS: Record<MimoTwrUnseenHoldChoice, { label: string; help: string }> = {
	replay_last: { label: 'Replay Last Drive', help: 'Play the last drive that was played once more, at the lower of the level it was played at and the level in force; it never raises the level.' },
	rung_down: { label: 'Down One Level', help: 'Take the last drive that was played to one level below the lower of the level it was played at and the level in force; the next play is yours.' },
	end: { label: 'End the Run', help: 'End the run safe here.' }
};

export function isUnseenDriveHold(s: Pick<MimoTwrState, 'state' | 'phase'> | null | undefined): boolean {
	return s?.state === 'held' && s.phase === 'unseen_drive_hold';
}

/** A play's unseen drive in short words: its share and its worst peak against the ceiling; empty when not read. */
export function unseenWords(u: MimoTwrUnseenDrive | null | undefined): string {
	if (!u) return '';
	const share = `${formatNumber(u.share_pct, 3)} % of the energy`;
	const worst = u.peak_pct.length ? `, peak ${formatNumber(Math.max(...u.peak_pct), 3)} % of a ceiling` : '';
	return `${share}${worst}`;
}

/** How the run ended, in plain words, naming the channel at fault and where in the record. */
export function endWords(end: MimoTwrEnd | null, fsHz: number | null = null): string {
	if (!end) return '';
	const head = MTWR_OUTCOME_WORDS[end.outcome] ?? end.outcome;
	const t = end.trip;
	if (!t) return `${head}. ${end.message}`.trim();
	const where = (frame: number | null) => (frame !== null && fsHz ? `, ${formatNumber(frame / fsHz, 4)} s into the record` : '');
	const w = t.worst;
	const worst = w ? `; the play's worst was ${num(w.value)} against ${num(w.bound)}, ${formatNumber(w.value / w.bound, 3)} times the band, on control ${w.channel}${where(w.at_frame)}` : '';
	return `${head}. ${TRIP_WORDS[t.kind]?.(t) ?? t.kind}${where(t.at_frame)}${worst}.`;
}

/** A control's three numbers from the prediction, each percent of its reference's rms: the share on lines the model does not trust, the part unreachable on the lines it trusts, and the two together. */
export function predictionCells(c: Pick<MimoTwrControlPrediction, 'unreachable_pct' | 'untrusted_pct' | 'unreachable_total_pct'>): { untrusted: string; unreachable: string; total: string } {
	const pct = (v: number) => (v > 0 && v < 0.01 ? '< 0.01 %' : `${formatNumber(v, 3)} %`);
	return { untrusted: pct(c.untrusted_pct), unreachable: pct(c.unreachable_pct), total: pct(c.unreachable_total_pct) };
}

/** A predicted motion in its unit, against the limit where one was entered. */
export function motionCell(value: number | null, limit: number | null, unit: string, digits = 3): string {
	if (value === null) return '-';
	return `${formatNumber(value, digits)}${limit !== null ? ` of ${formatNumber(limit, 3)}` : ''} ${unit}`;
}

/** The held controls of a prediction, held first. */
export function heldControls(p: MimoTwrPrediction | null | undefined): string[] {
	return (p?.controls ?? []).filter((c) => c.held).map((c) => c.channel);
}

/**
 * What the engine holds a control on: the part of its reference unreachable on the trusted lines
 * and the untrusted share (what the identification cannot see) together, the root of the sum of
 * their squares, percent of the reference's rms. A widened gate must be over it.
 */
export function outOfReachPct(c: { unreachable_pct: number; untrusted_pct: number }): number {
	return Math.hypot(c.unreachable_pct, c.untrusted_pct);
}

/** A control's place against its gate in the prediction, and the hold's answer once given. */
export function gateWords(c: MimoTwrControlPrediction): { over: boolean; words: string } {
	if (c.held) return { over: true, words: 'Over: held' };
	if (c.choice === 'judge_reachable') return { over: false, words: outOfReachPct(c) > c.gate_pct ? 'Over its gate: judged on the reachable reference' : 'Judged on the reachable reference' };
	if (c.choice === 'widen_tolerance') return { over: false, words: `Gate widened to ${formatNumber(c.gate_pct, 3)} %` };
	return outOfReachPct(c) > c.gate_pct ? { over: true, words: 'Over: answered' } : { over: false, words: 'Within' };
}

export function isPredictionHold(s: Pick<MimoTwrState, 'state' | 'phase'> | null | undefined): boolean {
	return s?.state === 'held' && s.phase === 'prediction_hold';
}

/** The words a held run shows above its choices. */
export function holdWords(p: MimoTwrPrediction | null | undefined): string {
	const held = (p?.controls ?? []).filter((c) => c.held);
	if (!held.length) return '';
	const each = held.map((c) => `control ${c.channel}, ${formatNumber(outOfReachPct(c), 3)} % against a gate of ${formatNumber(c.gate_pct, 3)} %`);
	return `Part of the reference is out of reach at ${each.join('; ')}. Choose for each: judge it against the part the drives can reach (said on the record), or widen its gate over that part.`;
}

/** The step of the ladder in words: "2 of 5, -9 dB". */
export function rungWords(s: Pick<MimoTwrState, 'rung' | 'levels_db'> | null): string {
	if (!s || s.rung === null || !s.levels_db.length) return '-';
	return `${s.rung + 1} of ${s.levels_db.length}, ${formatNumber(s.levels_db[s.rung], 3)} dB`;
}

/** Each rung of the ladder with its plays and whether it passed, for the ladder card. */
export function ladderRungs(levels: readonly number[], rows: readonly MimoTwrPlayRow[], rung: number | null): { db: number; plays: number; passed: boolean; now: boolean }[] {
	return levels.map((db, i) => {
		const at = rows.filter((r) => r.kind === 'play' && r.rung === i);
		return { db, plays: at.length, passed: at.some((r) => r.verdict.passed), now: rung === i };
	});
}

/** A rung's verdict in words; the rung a run ended on was stopped there, whatever its plays. */
export function rungVerdict(r: { plays: number; passed: boolean; now: boolean }, ended: boolean): string {
	if (r.passed) return 'Passed';
	if (r.now) return ended ? 'Stopped here' : r.plays ? 'Correcting' : 'Starting';
	return r.plays ? 'Not passed' : '-';
}

/** The run's phase; one that completed is not only stopped. */
export const phaseWords = (s: Pick<MimoTwrState, 'phase' | 'end'>): string => (s.phase === 'stopped' && s.end?.outcome === 'completed' ? 'Completed' : (MTWR_PHASE_WORDS[s.phase] ?? s.phase));

/** The repeats played and asked for. */
export function repeatWords(s: (Pick<MimoTwrState, 'plays'> & Partial<Pick<MimoTwrState, 'end'>>) | null): string {
	if (!s) return '-';
	const p = s.plays;
	// played once, the play that passed full level is the one asked for
	if (s.end?.outcome === 'completed' && p.repeats === 0) return 'none after the one that passed';
	return p.of_repeats === null ? `${p.repeats}` : `${p.repeats} of ${p.of_repeats}`;
}

/**
 * Identification under way: how long it has run, against the service's bound when there is one.
 * The bound counts every step of the level search, so a structure that answers at the first level
 * finishes well inside it (the NI loopback: 1:45 against 2:46).
 */
export function identificationWords(ranS: number, takesS: number | null): string {
	const ran = clock(Math.max(0, ranS));
	if (takesS === null || !(takesS > 0)) return `Running, ${ran}`;
	if (ranS > takesS) return `Running, ${ran}, past the ${clock(takesS)} it was bounded by`;
	return `Running, ${ran} of at most ${clock(takesS)}`;
}
