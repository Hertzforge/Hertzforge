/**
 * Station calibration in words: the modes, the run's states, each step a run waits on, and the
 * points as rows of the as-found and as-left table. A result is always shown in words and with a
 * shape of its own, never by colour alone.
 */
import type {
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
}

function measured(m: Measurement) {
	const v = VERDICT_WORDS[m.verdict];
	return { error: millivolts(m.error), verdict: m.verdict, words: v.words, mark: v.mark };
}

/** The points as rows of the as-found and as-left table, in the order they were measured. */
export function pointRows(points: Point[] | null | undefined): PointRow[] {
	return (points ?? []).map((p, i) => {
		const ac = p.quantity === 'ac_voltage';
		const tol = p.tolerance ? `±${millivolts((p.tolerance.upper - p.tolerance.lower) / 2).replace('+', '')}` : 'none';
		const left = p.as_left ? measured(p.as_left) : null;
		return {
			key: `${i}`,
			channel: channelName(p.channel),
			quantity: ac ? `AC ${p.hz ?? 1000} Hz` : 'DC',
			nominal: volts(p.nominal, ac),
			tolerance: tol,
			asFound: measured(p.as_found),
			asLeft: left,
			standing: (p.as_left ?? p.as_found).verdict
		};
	});
}

/** How many points stand as passes, and how many fail. */
export function tally(rows: PointRow[]): { pass: number; fail: number; other: number } {
	let pass = 0;
	let fail = 0;
	let other = 0;
	for (const r of rows) {
		if (r.standing === 'pass' || r.standing === 'conditional_pass') pass += 1;
		else if (r.standing === 'fail' || r.standing === 'conditional_fail') fail += 1;
		else other += 1;
	}
	return { pass, fail, other };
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
