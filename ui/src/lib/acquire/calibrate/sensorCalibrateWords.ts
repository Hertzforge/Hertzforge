/**
 * Sensor calibration in words: the modes, the reference's classes and what each makes the result,
 * the mountings, each step a run waits on, the points as they are measured, the results table and
 * the response plot. A result is always shown in words and with a shape of its own, never by
 * colour alone.
 */
import type { Refusal } from '../words';
import type { SpectrumView } from '$lib/protocol/types';
import type { ChannelRef } from '$lib/protocol/calibrate';
import type {
	Arrangement,
	FrequencyPoint,
	MeasurePoint,
	PointRole,
	ReferenceClass,
	SensitivityPoint,
	SensorMode,
	SensorProgress,
	SensorResults,
	SensorRun,
	SensorRunState,
	SensorStep,
	SensorWaiting
} from '$lib/protocol/calibrateSensor';
import { VERDICT_WORDS, channelName } from './calibrateWords';

export const SENSOR_MODE_WORDS: Record<SensorMode, { title: string; summary: string }> = {
	sensor_check: {
		title: 'Sensor Check',
		summary: 'One point, at 159.2 Hz and 1 g unless set otherwise: the sensitivity measured against the one the channel table holds, or the model’s nominal. Writes a record and no new sensitivity.'
	},
	comparison: {
		title: 'Comparison',
		summary: 'The sensitivity at the reference frequency, then the deviation and phase at third-octave frequencies across the band. You accept the sensitivity found, or keep the one in use.'
	},
	linearity: {
		title: 'Linearity',
		summary: 'The sensitivity at several levels at the reference frequency. You accept the sensitivity found, or keep the one in use.'
	}
};

/** Each class of reference, and what it makes the result. */
export const CLASS_WORDS: Record<ReferenceClass, { title: string; what: string; kind: 'calibration' | 'check'; result: string }> = {
	reference_standard: {
		title: 'Reference Standard',
		what: 'A comparison standard with an accredited calibration across the band.',
		kind: 'calibration',
		result: 'The result is a calibration.'
	},
	calibrated_gauge: {
		title: 'Calibrated Gauge',
		what: 'An ordinary accelerometer with a current calibration card, usually one sensitivity at one frequency with a tolerance.',
		kind: 'check',
		result: 'The result is a check, not a calibration. The card’s tolerance gives a larger uncertainty, not a refusal.'
	},
	working: {
		title: 'Working Gauge',
		what: 'A gauge whose sensitivity was set by an earlier comparison here; name that record.',
		kind: 'check',
		result: 'The result is a check, not a calibration, and the record names the chain back to the earlier one.'
	}
};

export const ARRANGEMENT_WORDS: Record<Arrangement, { title: string; what: string }> = {
	stacked_on_reference: { title: 'On the Reference', what: 'The test sensor on the reference’s own top face. The only stack with no relative motion to enter, with a statement saying why.' },
	stacked_on_block: { title: 'On a Block', what: 'Both gauges on one block or fixture on the shaker. Enter the stack’s relative motion.' },
	side_by_side: { title: 'Side by Side', what: 'Both gauges beside each other on the shaker’s table. Enter the stack’s relative motion; it grows with frequency.' }
};

export const SENSOR_STATE_WORDS: Record<SensorRunState, string> = {
	configured: 'Planned',
	running: 'Running',
	measuring: 'Measuring',
	finished: 'Finished',
	aborted: 'Aborted',
	failed: 'Failed'
};

export const ROLE_WORDS: Record<PointRole, string> = {
	reference: 'Reference point',
	response: 'Response',
	linearity: 'Linearity',
	remount: 'Remount'
};

/** The record's kind in words. */
export function kindWords(kind: string | null | undefined): string {
	if (kind === 'calibration') return 'Calibration';
	if (kind === 'check') return 'Check';
	return kind ?? '-';
}

/** Whether the step waits on a person, whom the service refuses to an agent. */
export function personOnly(w: SensorWaiting | null): boolean {
	return w?.kind === 'acknowledgment' || w?.kind === 'review';
}

/** What the run waits on, as a heading for the step's panel. */
export function sensorWaitingTitle(w: SensorWaiting | null, state: SensorRunState | null = null): string {
	if (state === 'measuring') return 'Measuring';
	switch (w?.kind) {
		case 'acknowledgment':
			return 'Acknowledge Before Anything Is Driven';
		case 'connection':
			return 'Mount and Connect the Sensors';
		case 'swap':
			return 'Swap the Two Cables';
		case 'remount':
			return 'Remount the Test Sensor';
		case 'review':
			return 'Review the Sensitivity Found';
		case 'nothing':
			return 'Ready to Measure';
		case 'finished':
			return 'Finished';
		default:
			return 'Not Started';
	}
}

/** A number to `digits` places, or a dash. */
export function fixed(v: number | null | undefined, digits: number): string {
	if (v === null || v === undefined || !Number.isFinite(v)) return '-';
	return v.toFixed(digits);
}

/** A signed number to `digits` places, or a dash. */
export function signed(v: number | null | undefined, digits: number): string {
	if (v === null || v === undefined || !Number.isFinite(v)) return '-';
	const t = v.toFixed(digits);
	// a value that rounds to zero reads as +0.00, never -0.00
	if (Number(t) === 0) return `+${(0).toFixed(digits)}`;
	return t.startsWith('-') ? t : `+${t}`;
}

/** A frequency as an operator reads it: `159.2 Hz`, `1 kHz`. */
export function hzWords(hz: number): string {
	if (!Number.isFinite(hz)) return '-';
	if (hz >= 1000) return `${Number((hz / 1000).toPrecision(4))} kHz`;
	return `${Number(hz.toPrecision(4))} Hz`;
}

/** A step of the plan in words, for the plan's list. */
export function stepWords(s: SensorStep): string {
	switch (s.kind) {
		case 'acknowledge':
			return 'A person acknowledges the three statements.';
		case 'connect':
			return `Connect: the reference on ${channelName(s.reference_input)}, the test sensor on ${channelName(s.test_input)}.`;
		case 'measure':
			return `${ROLE_WORDS[s.role]} at ${hzWords(s.hz)}, ${fixed(s.level_g, 2)} g${s.connection === 'swapped' ? ', cables swapped' : ''}${s.mount > 0 ? `, mount ${s.mount + 1}` : ''}.`;
		case 'swap_cables':
			return 'Swap the two cables at the chassis.';
		case 'remount':
			return `Remount the test sensor (mount ${s.mount + 1}).`;
		case 'review':
			return 'A person accepts the sensitivity found, or keeps the one in use.';
	}
}

/** A refusal from the service in plain words. */
export function refusalWords(r: Refusal): string {
	const m = r.message.trim();
	const said = m ? m.charAt(0).toUpperCase() + m.slice(1) : '';
	const ended = /[.!?]$/.test(said) ? said : `${said}.`;
	if (r.reason === 'plan_refused') return `The service will not plan this calibration. ${ended}`;
	if (r.reason === 'person_only') return `${ended} A person at the station gives this step; an agent cannot.`;
	return `${r.verb} was refused. ${ended}`;
}

// ---------------------------------------------------------------------------------------------
// The reference's sensitivity

/**
 * A table typed one point per line: frequency in Hz, sensitivity in mV/g and, optionally, phase
 * in degrees, separated by commas, tabs or spaces. Returns the points in order of frequency, or
 * why the text is not a table.
 */
export function parseSensitivityTable(text: string): { points: SensitivityPoint[]; problem: string | null } {
	const points: SensitivityPoint[] = [];
	const lines = text.split(/\r?\n/).map((l) => l.trim()).filter((l) => l !== '');
	for (const [i, line] of lines.entries()) {
		const cells = line.split(/[\s,;]+/).filter((c) => c !== '');
		const nums = cells.map(Number);
		if (cells.length < 2 || cells.length > 3 || nums.some((v) => !Number.isFinite(v))) {
			return { points: [], problem: `Line ${i + 1} of the sensitivity table is not a frequency, a sensitivity and an optional phase.` };
		}
		if (!(nums[0] > 0) || !(nums[1] > 0)) return { points: [], problem: `Line ${i + 1} of the sensitivity table needs a positive frequency and sensitivity.` };
		points.push(cells.length === 3 ? { hz: nums[0], mv_per_g: nums[1], phase_deg: nums[2] } : { hz: nums[0], mv_per_g: nums[1] });
	}
	if (points.length === 0) return { points, problem: 'The sensitivity table has no points.' };
	points.sort((a, b) => a.hz - b.hz);
	for (let i = 1; i < points.length; i++) {
		if (points[i].hz === points[i - 1].hz) return { points: [], problem: `The sensitivity table gives ${points[i].hz} Hz twice.` };
	}
	return { points, problem: null };
}

/**
 * The reference's sensitivity at `hz` as the shell shows a reading as it comes in: one value
 * applies across the band; a table is read between its points on a logarithmic frequency axis.
 * Null outside a table (the service refuses such a point; it never extrapolates).
 */
export function referenceAt(points: SensitivityPoint[], hz: number): number | null {
	if (points.length === 0 || !(hz > 0)) return null;
	if (points.length === 1) return points[0].mv_per_g;
	const lo = points[0].hz;
	const hi = points[points.length - 1].hz;
	const near = (a: number, b: number) => Math.abs(a - b) <= 1e-9 * Math.max(a, b);
	if (hz < lo && !near(hz, lo)) return null;
	if (hz > hi && !near(hz, hi)) return null;
	for (let i = 1; i < points.length; i++) {
		const a = points[i - 1];
		const b = points[i];
		if (hz <= b.hz || i === points.length - 1) {
			const t = (Math.log(Math.min(Math.max(hz, a.hz), b.hz)) - Math.log(a.hz)) / (Math.log(b.hz) - Math.log(a.hz));
			return a.mv_per_g + t * (b.mv_per_g - a.mv_per_g);
		}
	}
	return null;
}

// ---------------------------------------------------------------------------------------------
// The points as they come in

export type LiveStatus = 'measured' | 'measuring' | 'next' | 'to_come';

export const LIVE_STATUS_WORDS: Record<LiveStatus, { words: string; mark: string }> = {
	measured: { words: 'Measured', mark: '●' },
	measuring: { words: 'Measuring', mark: '◔' },
	next: { words: 'Next', mark: '◌' },
	to_come: { words: 'To come', mark: '○' }
};

export interface LiveRow {
	/** The plan step's index. */
	step: number;
	point: MeasurePoint;
	what: string;
	status: LiveStatus;
	reading: SensorProgress | null;
	/** The reference's sensitivity times the ratio, before the channel mismatch is taken out. */
	asRead: number | null;
}

/** Every measuring step of the plan, with its reading where it has come in. */
export function liveRows(run: SensorRun | null, readings: Record<number, SensorProgress>, reference: SensitivityPoint[]): LiveRow[] {
	const steps = run?.plan?.steps ?? [];
	const rows: LiveRow[] = [];
	let nextSeen = false;
	steps.forEach((s, i) => {
		if (s.kind !== 'measure') return;
		const reading = readings[i] ?? null;
		let status: LiveStatus;
		if (i < (run?.step ?? 0) || reading) status = 'measured';
		else if (!nextSeen && run?.state === 'measuring') status = 'measuring';
		else if (!nextSeen) status = 'next';
		else status = 'to_come';
		if (status === 'measuring' || status === 'next') nextSeen = true;
		const ref = reading ? referenceAt(reference, reading.hz) : null;
		const point: MeasurePoint = { role: s.role, hz: s.hz, level_g: s.level_g, connection: s.connection, mount: s.mount };
		rows.push({
			step: i,
			point,
			what: `${ROLE_WORDS[s.role]}${s.connection === 'swapped' ? ', swapped' : ''}${s.mount > 0 ? `, mount ${s.mount + 1}` : ''}`,
			status,
			reading,
			asRead: reading && ref !== null ? ref * reading.ratio.magnitude : null
		});
	});
	return rows;
}

/** How many of the plan's points are measured, in words. */
export function liveTally(rows: LiveRow[]): string {
	const done = rows.filter((r) => r.status === 'measured').length;
	return `${done} of ${rows.length} points measured`;
}

// ---------------------------------------------------------------------------------------------
// The results

export interface ResultRow {
	key: string;
	what: string;
	hz: string;
	sensitivity: string;
	deviation: string;
	phase: string;
	expanded: string;
	tur: string;
	tolerance: string;
	words: string;
	mark: string;
}

function resultRow(key: string, what: string, p: FrequencyPoint, deviation: boolean): ResultRow {
	const v = VERDICT_WORDS[p.result.verdict];
	const t = p.result.tolerance;
	return {
		key,
		what,
		hz: hzWords(p.hz),
		sensitivity: fixed(p.sensitivity_mv_per_g, 4),
		deviation: deviation ? signed(p.deviation_pct, 2) : `${signed(p.result.error_pct, 2)} of nominal`,
		phase: signed(p.phase_deg ?? p.ratio_phase_deg, 2),
		expanded: `±${fixed(p.result.expanded_pct, 2)}`,
		tur: p.result.tur === undefined || p.result.tur === null ? '-' : `${fixed(p.result.tur, 1)}:1`,
		tolerance: t ? `${signed(t.lower, 1)} to ${signed(t.upper, 1)}` : 'none',
		words: v.words,
		mark: v.mark
	};
}

/** The results as rows: the reference point first, then each response point by frequency. */
export function resultRows(r: SensorResults | null | undefined): ResultRow[] {
	if (!r) return [];
	const rows = [resultRow('ref', 'Reference point', r.reference_point, false)];
	[...r.response].sort((a, b) => a.hz - b.hz).forEach((p, i) => rows.push(resultRow(`r${i}`, 'Response', p, true)));
	return rows;
}

/** Whether the phase shown is the sensor's own (the reference stated its phase) or the ratio's. */
export function phaseIsSensors(r: SensorResults | null | undefined): boolean {
	return !!r && [r.reference_point, ...r.response].every((p) => p.phase_deg !== undefined && p.phase_deg !== null);
}

// ---------------------------------------------------------------------------------------------
// The response plot

const FREQ_AXIS = { label: 'Frequency', unit: 'Hz', scale: 'log' as const };

function f64(v: number[]): Float64Array {
	return Float64Array.from(v);
}

export interface ResponseViews {
	deviation: SpectrumView;
	phase: SpectrumView;
	/** `results`: the service's corrected figures; `as_read`: the readings as they came in. */
	from: 'results' | 'as_read';
}

/**
 * Deviation in percent and phase against frequency, with the tolerance band, from the results
 * once they are in; before that, from the readings as they come in (the first mount, cables as
 * first connected, relative to the reference point), with no band. Null with fewer than two
 * frequencies.
 */
export function responseViews(results: SensorResults | null | undefined, live: LiveRow[], reference: SensitivityPoint[]): ResponseViews | null {
	if (results && results.response.length > 0) {
		const pts = [results.reference_point, ...results.response].sort((a, b) => a.hz - b.hz);
		const tol = results.response.filter((p) => p.result.tolerance).sort((a, b) => a.hz - b.hz);
		const series: SpectrumView['series'] = [{ name: 'Deviation', role: 'measured', x: f64(pts.map((p) => p.hz)), y: f64(pts.map((p) => (p === results.reference_point ? 0 : p.deviation_pct))) }];
		if (tol.length > 0) {
			series.push({ name: 'Upper tolerance', role: 'tolerance', x: f64(tol.map((p) => p.hz)), y: f64(tol.map((p) => p.result.tolerance!.upper)) });
			series.push({ name: 'Lower tolerance', role: 'tolerance', x: f64(tol.map((p) => p.hz)), y: f64(tol.map((p) => p.result.tolerance!.lower)) });
		}
		const own = phaseIsSensors(results);
		return {
			from: 'results',
			deviation: { view: 'spectrum', title: 'Deviation', x: FREQ_AXIS, y: { label: 'Deviation', unit: '%', scale: 'linear' }, series },
			phase: {
				view: 'spectrum',
				title: own ? 'Phase' : 'Phase of the ratio',
				x: FREQ_AXIS,
				y: { label: own ? 'Phase' : 'Phase of the ratio', unit: 'deg', scale: 'linear' },
				series: [{ name: own ? 'Phase' : 'Phase of the ratio', role: 'measured', x: f64(pts.map((p) => p.hz)), y: f64(pts.map((p) => p.phase_deg ?? p.ratio_phase_deg)) }]
			}
		};
	}
	const first = live.filter((r) => r.reading && r.point.connection === 'direct' && r.point.mount === 0 && (r.point.role === 'reference' || r.point.role === 'response'));
	const ref = first.find((r) => r.point.role === 'reference');
	const refRead = ref?.reading ? referenceAt(reference, ref.reading.hz) : null;
	if (!ref?.reading || refRead === null) return null;
	const base = refRead * ref.reading.ratio.magnitude;
	const byHz = new Map<number, { dev: number; phase: number }>();
	for (const r of first) {
		const s = referenceAt(reference, r.reading!.hz);
		if (s === null) continue;
		byHz.set(r.reading!.hz, { dev: ((s * r.reading!.ratio.magnitude) / base - 1) * 100, phase: r.reading!.ratio.phase_deg });
	}
	if (byHz.size < 2) return null;
	const hz = [...byHz.keys()].sort((a, b) => a - b);
	return {
		from: 'as_read',
		deviation: { view: 'spectrum', title: 'Deviation, as read', x: FREQ_AXIS, y: { label: 'Deviation', unit: '%', scale: 'linear' }, series: [{ name: 'Deviation, as read', role: 'measured', x: f64(hz), y: f64(hz.map((h) => byHz.get(h)!.dev)) }] },
		phase: { view: 'spectrum', title: 'Phase of the ratio, as read', x: FREQ_AXIS, y: { label: 'Phase of the ratio', unit: 'deg', scale: 'linear' }, series: [{ name: 'Phase of the ratio, as read', role: 'measured', x: f64(hz), y: f64(hz.map((h) => byHz.get(h)!.phase)) }] }
	};
}

// ---------------------------------------------------------------------------------------------
// The run's end

/** The run's progress in words: `Step 4 of 12`. */
export function sensorProgressWords(r: SensorRun): string {
	if (r.steps === 0) return '';
	return `Step ${Math.min(r.step + 1, r.steps)} of ${r.steps}`;
}

/** The end of a run in one line. */
export function sensorEndWords(r: SensorRun): string {
	if (r.state === 'finished' && r.record) {
		const accepted = r.record.accepted ? 'the sensitivity found was accepted' : 'no new sensitivity was accepted';
		return `${kindWords(r.record.kind)} record ${r.record.record_id} written: ${fixed(r.record.sensitivity_mv_per_g, 4)} mV/g; it ${r.record.passed ? 'passed' : 'did not pass'}, and ${accepted}.`;
	}
	if (r.state === 'aborted') return r.message || 'The run was aborted. The station took its emergency stop.';
	return r.message;
}

/** The input a gauge is on, for a diagram's label. */
export function inputName(c: ChannelRef | null | undefined, fallback: string): string {
	return c ? channelName(c) : fallback;
}
