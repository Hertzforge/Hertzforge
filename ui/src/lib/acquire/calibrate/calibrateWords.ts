/**
 * Station calibration in words: the modes, the run's states, each step a run waits on, and the
 * points as rows of the as-found and as-left table. A result is always shown in words and with a
 * shape of its own, never by colour alone.
 */
import type {
	CalibrateChoices,
	CalibrateMode,
	CalibrateRun,
	CalibrateRunState,
	CalibrateWaiting,
	ChannelRef,
	Measurement,
	Point,
	Proposal,
	Verdict
} from '$lib/protocol/calibrate';

export const MODE_WORDS: Record<CalibrateMode, { title: string; summary: string }> = {
	calibrate: {
		title: 'Calibrate',
		summary: 'As found, corrections on your acceptance, then as left. Writes a calibration record and sets the next due date.'
	},
	verify: {
		title: 'Verify',
		summary: 'As found only. Writes a verification record and changes nothing on the station.'
	},
	quick_check: {
		title: 'Quick Check',
		summary: 'At most 1 V on any output, no acknowledgment and no record. An indication only.'
	}
};

export const STATE_WORDS: Record<CalibrateRunState, string> = {
	configured: 'Configured',
	running: 'Running',
	measuring: 'Measuring',
	finished: 'Finished',
	stopped: 'Stopped',
	aborted: 'Aborted',
	failed: 'Failed'
};

/** A result in words and the shape drawn beside it. */
export const VERDICT_WORDS: Record<Verdict, { words: string; mark: string }> = {
	pass: { words: 'Pass', mark: '✓' },
	conditional_pass: { words: 'Pass (in guard band)', mark: '◐' },
	conditional_fail: { words: 'Fail (in guard band)', mark: '◑' },
	fail: { words: 'Fail', mark: '✗' },
	indication: { words: 'Indication', mark: '•' }
};

/** An as-found result out of tolerance in a calibration: a correction follows, so it is no failure. */
const NEEDS_CORRECTION = { words: 'Needs correction', mark: '△' };
/** An error no correction can take out: the signal is not reaching the channel. */
const CHECK_CONNECTION = { words: 'Check the connection', mark: '✗' };
/** The largest share of a level that a correction takes out, and its largest offset in volts. */
const CORRECTABLE = { share: 0.02, offset_v: 0.05 };

/** What the table shows, said above it. */
export const POINTS_WORDS: Record<CalibrateMode, string> = {
	calibrate:
		'As Found is how the channel reads before this calibration. One that needs correction is a normal find: accept the correction, and it is measured again. As Left is the result that counts.',
	verify: 'As Found is how the channel reads now, with the corrections in force. Nothing is changed.',
	quick_check: 'As Found is how the channel reads now, with the corrections in force. An indication only.'
};

export function channelName(c: ChannelRef): string {
	return `${c.device_id}/${c.channel}`;
}

/** What the run waits on, as a heading for the step's panel. */
export function waitingTitle(w: CalibrateWaiting | null, meterWaiting = false): string {
	if (meterWaiting) return 'Enter the Meter Reading';
	switch (w?.kind) {
		case 'acknowledgment':
			return 'Acknowledge Before Anything Is Driven';
		case 'limits':
			return 'Enter the Device Limits';
		case 'connection':
			return 'Make the Connection';
		case 'review':
			return 'Review the Corrections';
		case 'nothing':
			return 'Measuring';
		case 'finished':
			return 'Finished';
		default:
			return 'Not Started';
	}
}

/** Whether every statement of the acknowledgment has been ticked. */
export function acknowledged(statements: string[], ticked: boolean[]): boolean {
	return statements.length > 0 && statements.every((_, i) => ticked[i] === true);
}

/** The run's progress in words: `Step 12 of 50`. */
export function progressWords(r: CalibrateRun): string {
	if (r.steps === 0) return '';
	return `Step ${Math.min(r.step + 1, r.steps)} of ${r.steps}`;
}

/** A number of volts with its unit, to the microvolt. */
export function volts(v: number | null | undefined, rms = false): string {
	if (v === null || v === undefined || !Number.isFinite(v)) return '-';
	return `${v.toFixed(6)} V${rms ? ' rms' : ''}`;
}

/** An error in millivolts, signed. */
export function millivolts(v: number | null | undefined): string {
	if (v === null || v === undefined || !Number.isFinite(v)) return '-';
	const mv = v * 1000;
	return `${mv >= 0 ? '+' : ''}${mv.toFixed(3)} mV`;
}

export interface PointRow {
	key: string;
	channel: string;
	quantity: string;
	nominal: string;
	tolerance: string;
	asFound: { error: string; verdict: Verdict; words: string; mark: string };
	asLeft: { error: string; verdict: Verdict; words: string; mark: string } | null;
	/** The result that stands: as left where there is one, else as found. */
	standing: Verdict;
	/** Out of tolerance as found, in a calibration that has not measured it again yet. */
	toCorrect: boolean;
}

const failed = (v: Verdict) => v === 'fail' || v === 'conditional_fail';

/** Whether an error is one that a correction can take out. */
const correctable = (p: Point, m: Measurement = p.as_found) => Math.abs(m.error) <= CORRECTABLE.share * Math.abs(p.nominal) + CORRECTABLE.offset_v;

function measured(m: Measurement) {
	const v = VERDICT_WORDS[m.verdict];
	return { error: millivolts(m.error), verdict: m.verdict, words: v.words, mark: v.mark };
}

/**
 * The points as rows of the as-found and as-left table, in the order they were measured. A
 * calibration corrects what it finds out of tolerance, so there it is not called a failure.
 */
export function pointRows(points: Point[] | null | undefined, mode: CalibrateMode = 'verify'): PointRow[] {
	return (points ?? []).map((p, i) => {
		const ac = p.quantity === 'ac_voltage';
		const tol = p.tolerance ? `±${millivolts((p.tolerance.upper - p.tolerance.lower) / 2).replace('+', '')}` : 'none';
		const left = p.as_left ? measured(p.as_left) : null;
		const found = measured(p.as_found);
		const out = mode === 'calibrate' && failed(p.as_found.verdict);
		if (failed(p.as_found.verdict) && !correctable(p)) Object.assign(found, CHECK_CONNECTION);
		else if (out) Object.assign(found, NEEDS_CORRECTION);
		if (p.as_left && left && failed(p.as_left.verdict) && !correctable(p, p.as_left)) Object.assign(left, CHECK_CONNECTION);
		return {
			key: `${i}`,
			channel: channelName(p.channel),
			quantity: ac ? `AC ${p.hz ?? 1000} Hz` : 'DC',
			nominal: volts(p.nominal, ac),
			tolerance: tol,
			asFound: found,
			asLeft: left,
			standing: (p.as_left ?? p.as_found).verdict,
			toCorrect: out && !left && correctable(p)
		};
	});
}

/** How many points stand as passes, how many wait for a correction, and how many fail. */
export function tally(rows: PointRow[]): { pass: number; toCorrect: number; fail: number; other: number } {
	let pass = 0;
	let toCorrect = 0;
	let fail = 0;
	let other = 0;
	for (const r of rows) {
		if (r.standing === 'pass' || r.standing === 'conditional_pass') pass += 1;
		else if (r.toCorrect) toCorrect += 1;
		else if (failed(r.standing)) fail += 1;
		else other += 1;
	}
	return { pass, toCorrect, fail, other };
}

/** The tally in words: `11 pass, 16 to correct, 2 indications`. */
export function tallyWords(t: ReturnType<typeof tally>): string {
	const parts = [`${t.pass} pass`];
	if (t.toCorrect) parts.push(`${t.toCorrect} to correct`);
	if (t.fail || !t.toCorrect) parts.push(`${t.fail} fail`);
	if (t.other) parts.push(`${t.other} ${t.other === 1 ? 'indication' : 'indications'}`);
	return parts.join(', ');
}

/**
 * What a review asks, said above its list. A channel that is out of tolerance with no correction
 * proposed is one that no correction can put right.
 */
export function reviewWords(proposals: Proposal[], points: Point[] | null | undefined): { text: string; choice: boolean } {
	const corrected = proposals.filter((p) => p.correction !== null);
	const beyond = proposals.filter(
		(p) => !p.correction && (points ?? []).some((q) => channelName(q.channel) === channelName(p.channel) && q.range_v === p.range_v && failed(q.as_found.verdict))
	);
	const text: string[] = [];
	if (beyond.length) {
		const names = beyond.map((p) => channelName(p.channel)).join(', ');
		text.push(`${names}: too far out to correct. Check the connection, then stop and run the calibration again.`);
	}
	if (corrected.length) text.push('Reading a little off before correction is normal. Accept, and each corrected channel is measured again.');
	else if (!beyond.length) text.push('Every channel here is close enough as it is. There is nothing to correct.');
	return { text: text.join(' '), choice: corrected.length > 0 };
}

/** A proposed correction in words. */
export function proposalWords(p: Proposal): string {
	if (!p.correction) return p.reason;
	const g = p.correction.gain;
	const o = p.correction.offset_v;
	return `gain ${g.toFixed(6)}, offset ${millivolts(o)}: ${p.reason}`;
}

/** The end of a run in one line, for the record card. */
export function endWords(r: CalibrateRun): string {
	if (r.state === 'finished' && r.record) {
		const due = r.record.due_on ? `, next due ${r.record.due_on}` : '';
		return `Record ${r.record.record_id} written; it ${r.record.passed ? 'passed' : 'did not pass'}${due}.`;
	}
	return r.message;
}

/** A meter in the Reference Meter list. */
export function meterLabel(m: CalibrateChoices['meters'][number]): string {
	const name = m.title || m.name;
	return m.connected === false ? `${name} (not connected)` : name;
}

/** Why there is no meter to choose, or which instrument is on USB but not listed; null when neither. */
export function meterNote(c: CalibrateChoices | null): string | null {
	if (!c) return null;
	const found = c.not_listed.map((n) => n.title).join(', ');
	if (found) return `On USB but not in this station's instrument list: ${found}. Add it to the list to use it as the meter.`;
	if (!c.meters.length && !c.bench_meter) return "This station's instrument list has no reference meter.";
	return null;
}
