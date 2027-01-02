/**
 * Plain words for a Sine run: what the run is doing ("Sweeping up at 4 oct/min at -6.0 dB",
 * "Holding at 251.3 Hz", "Limiting on channel 3"), which sweep it is on, the target against the
 * measured amplitude, how a run ended and what tripped it. Display only: every number is the
 * service's, and nothing here computes one beyond placing two of them side by side.
 */

import type { SineConfig, SineDirection, SineLawFaultReason, SineLiveHead, SineOutcome, SinePath, SinePhase, SineRungFor, SineState, SineTest, SineTracking, SineTrip } from '$lib/protocol/sine';
import type { LadderMode, Status } from '$lib/protocol/types';
import { formatNumber } from '$lib/viz/format';
import { db, type LevelStatus } from '../words';
import type { SineSavedEnd } from './sineSetup';

export const SINE_OUTCOME_WORDS: Record<SineOutcome, string> = {
	completed: 'Completed',
	operator_stop: 'Stopped on Command',
	operator_abort: 'Aborted on Command',
	safe_stop: 'Stopped: Nobody Held Control',
	aborted: 'Aborted by a Protection',
	held: 'Held at the Coherence Check',
	law_fault: 'Stopped: No Usable Drive From the Control Law',
	fault: 'Stopped on a Fault'
};

export function sineOutcomeTone(outcome: SineOutcome): Status {
	if (outcome === 'completed') return 'pass';
	if (outcome === 'operator_stop') return 'info';
	return 'fail';
}

export const SINE_PHASE_WORDS: Record<SinePhase, string> = {
	idle: 'Idle',
	feasibility_blocked: 'Exceeds the shaker ratings',
	armed: 'Station open, nothing driven',
	sysid: 'System identification',
	coherence_gate: 'Coherence check',
	engaged: 'Level schedule',
	full_level: 'Full level',
	awaiting_review: 'Identification done, waiting for you',
	ramping_down: 'Ramping down',
	stopped: 'Stopped',
	aborted: 'Aborted',
	coherence_hold: 'Held at the coherence check'
};

export const SINE_TEST_WORDS: Record<SineTest['kind'], string> = {
	sweep: 'Sweep',
	dwell: 'Dwell',
	step: 'Step',
	rstd: 'Resonance search, track and dwell'
};

export const SINE_TRIP_WORDS: Record<SineTrip['kind'], string> = {
	abort_band: 'Abort Band',
	kinematic: 'Kinematic Abort',
	limit_channel: 'Limit Channel Abort',
	drive_vpk: 'Drive Abort',
	servo_fault: 'Control Point Lost',
	watchdog: 'Input Watchdog',
	oscillator_range: 'Frequency Out of Range',
	divergence: 'Divergence Abort',
	law_fault: 'Control Law Stop'
};

export const SINE_LAW_FAULT_WORDS: Record<SineLawFaultReason, string> = {
	error: 'The control law reported an error, or could not be built',
	panicked: 'The control law failed while computing',
	over_budget: 'The control law took longer than its time budget',
	over_memory: 'The control law asked for more memory than its cap',
	non_finite: 'The drive or a value was not a number',
	negative: 'The drive was below zero',
	undeclared_value: 'The control law reported a value its manifest does not declare',
	too_many_values: 'The control law reported more values than allowed'
};

/** A frequency to a tenth of a hertz: "251.3 Hz". */
export function hz(v: number | null | undefined): string {
	return v === null || v === undefined || !Number.isFinite(v) ? '-' : `${v.toFixed(1)} Hz`;
}

const num = (v: number, sig = 4) => formatNumber(v, sig);

/** The trip's facts as labeled values. */
export function sineTripFacts(trip: SineTrip): { label: string; value: string }[] {
	const at = [
		{ label: 'At', value: hz(trip.at_hz) },
		{ label: 'Level', value: db(trip.at_level_db) }
	];
	switch (trip.kind) {
		case 'abort_band':
			return [...at, { label: 'Measured', value: `${num(trip.measured_g)} g` }, { label: trip.side === 'high' ? 'Upper abort' : 'Lower abort', value: `${num(trip.limit_g)} g` }];
		case 'kinematic': {
			const unit = trip.axis === 'velocity' ? 'in/s' : 'in pk-pk';
			return [...at, { label: trip.axis === 'velocity' ? 'Velocity' : 'Displacement', value: `${num(trip.value, 3)} ${unit}` }, { label: 'Limit', value: `${num(trip.limit, 3)} ${unit}` }];
		}
		case 'limit_channel':
			return [...at, { label: 'Channel', value: String(trip.channel) }, { label: 'Measured', value: num(trip.measured) }, { label: 'Limit', value: num(trip.limit) }];
		case 'drive_vpk':
			return [...at, { label: 'Drive', value: `${num(trip.vpk)} V pk` }, { label: 'Drive abort', value: `${num(trip.abort_vpk)} V pk` }];
		case 'servo_fault':
			return [...at, { label: 'Ticks in a row', value: String(trip.consecutive_ticks) }];
		case 'watchdog':
			return [...at, { label: 'Channel', value: String(trip.channel) }, { label: 'Read', value: `${num(trip.value)} ${trip.axis}`.trim() }, { label: 'Limit', value: `${num(trip.limit)} ${trip.axis}`.trim() }, { label: 'Drive', value: `${num(trip.drive_vpk)} V pk` }];
		case 'oscillator_range':
			return [...at, { label: 'Asked for', value: hz(trip.requested_hz) }, { label: 'Rate', value: `${num(trip.fs_hz, 6)} Hz` }];
		case 'divergence':
			return [...at, { label: 'Capped for', value: `${num(trip.capped_s, 3)} s` }];
		case 'law_fault':
			return [...at, { label: 'Why', value: SINE_LAW_FAULT_WORDS[trip.reason] ?? trip.reason }, { label: 'In a row', value: String(trip.consecutive) }];
	}
}

/** The sweep's rate now, in words: the live frame's, else the setup's. Null outside a sweep. */
export function rateWords(live: Pick<SineLiveHead, 'sweep_rate_oct_per_min' | 'sweep_rate_hz_per_s'> | null, test: SineTest | null | undefined): string | null {
	const oct = live?.sweep_rate_oct_per_min;
	if (typeof oct === 'number' && oct !== 0) return `${num(Math.abs(oct), 3)} oct/min`;
	const lin = live?.sweep_rate_hz_per_s;
	if (typeof lin === 'number' && lin !== 0) return `${num(Math.abs(lin), 3)} Hz/s`;
	if (test?.kind !== 'sweep') return null;
	return test.rate.law === 'log' ? `${num(test.rate.oct_per_min, 3)} oct/min` : `${num(test.rate.hz_per_s, 3)} Hz/s`;
}

/** The limit channels the run has, by table index. */
export const limitChannelsOf = (c: SineConfig | null | undefined): number[] => (c?.limits.channels ?? []).map((ch) => ch.channel);

/** "Limiting on channel 3": the channel that holds the drive, or any of several where it is not said. */
export function limitingWords(channels: number[], holding?: number): string {
	if (holding !== undefined) return `Limiting on channel ${holding}`;
	if (channels.length === 1) return `Limiting on channel ${channels[0]}`;
	if (channels.length > 1) return `Limiting on a limit channel (${channels.join(', ')})`;
	return 'Limiting on a limit channel';
}

/** The inputs the station read at the top of their range in this run, in words; null when none was. */
export function rangeOverloadWords(live: Pick<SineLiveHead, 'channels'> | null): string | null {
	const over = (live?.channels ?? []).filter((c) => c.range_overload).map((c) => c.index);
	if (!over.length) return null;
	return `Overload: ${over.length === 1 ? `channel ${over[0]} reached the top of its range` : `channels ${over.join(', ')} reached the top of their ranges`} in this run. What a clipped input reads is not the response.`;
}

/** The level card's status line for a Sine run. */
/**
 * How far the level a frame gives may stand from the one commanded and the tone still be on it. The
 * frame's level is the measured one, which moves about the commanded one all through a steady sweep.
 */
const ON_LEVEL_DB = 1;
export const onLevel = (level: number, commanded: number): boolean => Math.abs(level - commanded) <= ON_LEVEL_DB;

export function sineLevelStatus(s: SineState | null, live: SineLiveHead | null, config?: SineConfig | null): LevelStatus {
	const state = s?.state ?? 'unconfigured';
	const f = live && s && live.run_id === s.run_id ? live : null;
	switch (state) {
		case 'unconfigured':
			return { mark: 'idle', text: 'Setup not applied', tone: 'info' };
		case 'configured':
			return { mark: 'idle', text: 'Set up, not started', tone: 'info' };
		case 'blocked':
			return { mark: 'hold', text: "Blocked: the profile exceeds the shaker's ratings", tone: 'warn' };
		case 'armed':
			return { mark: 'armed', text: 'Armed, nothing driven', tone: 'info' };
		case 'review':
			return { mark: 'hold', text: 'Holding for review', tone: 'info' };
		case 'stopping': {
			const from = f?.level_db ?? s?.level_db ?? null;
			return { mark: 'stop', text: from !== null ? `Stopping, ramping down from ${db(from)}` : 'Stopping, ramping down', tone: 'info' };
		}
		case 'finished': {
			const outcome = s?.end?.outcome;
			if (!outcome) return { mark: 'ended', text: 'Finished', tone: 'info' };
			const tone = sineOutcomeTone(outcome);
			return { mark: tone === 'pass' ? 'done' : 'ended', text: SINE_OUTCOME_WORDS[outcome], tone };
		}
		case 'running':
			break;
	}
	// The state and the frame have been laid over each other by recency; the frame adds the level
	// the drive is at now and the sweep's rate, which the state does not carry.
	const phase = s?.phase ?? f?.phase;
	if (phase === 'sysid') return { mark: 'identify', text: 'Identifying the system with a noise burst', tone: 'info' };
	if (phase === 'coherence_gate') return { mark: 'identify', text: 'Checking the coherence', tone: 'info' };
	const freq = s?.frequency_hz ?? f?.frequency_hz ?? null;
	if (s?.held ?? f?.held) return { mark: 'hold', text: `Holding at ${hz(freq)}`, tone: 'info' };
	if (s?.returning) return { mark: 'ramp', text: 'Between sweeps: going back to the start, undriven', tone: 'info' };
	if (s?.notch ?? f?.notch) return { mark: 'control', text: limitingWords(limitChannelsOf(config), s?.notch_channel ?? f?.notch_channel), tone: 'warn' };
	const level = f?.level_db ?? s?.level_db ?? null;
	const commanded = s?.level_db ?? f?.commanded_db ?? null;
	if (f && level !== null && commanded !== null && !onLevel(level, commanded)) return { mark: 'ramp', text: `Ramping to ${db(commanded)} at ${hz(freq)}`, tone: 'info' };
	// on its level it is named by the level asked for, as the header names it: the error beside it says how near
	const named = commanded ?? level;
	const atLevel = phase === 'full_level' ? `at full level, ${db(named)}` : `at ${db(named)}`;
	const test = s?.test ?? f?.test ?? null;
	if (test === 'sweep') {
		const dir = s?.direction ?? f?.direction;
		const rate = rateWords(f, config?.test);
		return { mark: 'control', text: `Sweeping ${dir === 'down' ? 'down' : 'up'}${rate ? ` at ${rate}` : ''} ${atLevel}`, tone: 'pass' };
	}
	if (test === 'dwell') return { mark: 'control', text: `Dwelling at ${hz(freq)} ${atLevel}`, tone: 'pass' };
	if (test === 'step') return { mark: 'control', text: `Stepping, at ${hz(freq)} ${atLevel}`, tone: 'pass' };
	return { mark: 'control', text: `Controlling at ${hz(freq)} ${atLevel}`, tone: 'pass' };
}

/** The ways a level's sweeps go, in words: "Up, down, up, down". `before` sweeps of the run came first. */
export function pathWords(path: SinePath, sweeps: number, first: SineDirection, before = 0): string {
	if (!(Number.isInteger(sweeps) && sweeps >= 1 && Number.isInteger(before))) return '-';
	if (path !== 'up_down') {
		const way = path === 'every_up' ? 'Up' : 'Down';
		return sweeps === 1 ? way : `${way}, ${sweeps} times`;
	}
	const up = (k: number) => ((before + k) % 2 === 0) === (first === 'up');
	const way = (k: number) => (up(k) ? 'up' : 'down');
	const words = sweeps <= 4 ? Array.from({ length: sweeps }, (_, k) => way(k)).join(', ') : `${way(0)} and ${way(1)}, ${Math.floor(sweeps / 2)} times${sweeps % 2 ? `, then ${way(0)}` : ''}`;
	return words[0].toUpperCase() + words.slice(1);
}

/** The schedule's test time, or what ends the run where it has none. */
export function testTimeWords(test_s: number | null, mode: LadderMode): string {
	if (test_s !== null) return `${num(test_s)} s`;
	return mode === 'manual' ? 'Until you stop it' : 'Not known in advance';
}

/** The end a setup was saved with: "This setup was saved with an end of its own: after 900 s of test time." */
export function savedEndWords(saved: SineSavedEnd): string {
	const e = (saved.end ?? {}) as { sweeps?: number | null; duration_s?: number | null; seconds?: number; cycles?: number };
	const ends = [
		e.sweeps != null ? `${e.sweeps} ${e.sweeps === 1 ? 'sweep' : 'sweeps'}` : null,
		e.duration_s != null ? `${num(e.duration_s)} s of test time` : null,
		e.seconds != null ? `${num(e.seconds)} s` : null,
		e.cycles != null ? `${num(e.cycles, 6)} cycles` : null
	].filter((x) => x !== null);
	const hold = (r: SineRungFor | undefined) => (r && 'seconds' in r ? `${num(r.seconds)} s` : `${r?.sweeps ?? 1} ${(r?.sweeps ?? 1) === 1 ? 'sweep' : 'sweeps'}`);
	const { holds, per_level } = saved.rungs;
	const levels = holds ? `Its levels hold ${holds.map(hold).join(', ')}.` : `Each level but the last holds ${hold(per_level)}.`;
	return `This setup was saved with ${ends.length ? `an end of its own: after ${ends.join(' or ')}${ends.length > 1 ? ', whichever comes first' : ''}` : 'levels this screen does not count'}. ${levels}`;
}

/** "Sweep 2 of 4, up": the one-way sweep under way at this level; null outside a sweep. */
export function sweepWords(s: Pick<SineState, 'sweeps' | 'direction' | 'state' | 'returning'> | null): string | null {
	const sw = s?.sweeps;
	if (!sw) return null;
	const of = sw.of !== null ? ` of ${sw.of}` : '';
	// at the end of a sweep the direction is already the next one's
	if (s?.state === 'finished' || (sw.of !== null && sw.done >= sw.of)) return `${sw.done}${of} ${(sw.of ?? sw.done) === 1 ? 'sweep' : 'sweeps'} done at this level`;
	if (s?.returning) return `${sw.done}${of} ${(sw.of ?? sw.done) === 1 ? 'sweep' : 'sweeps'} done at this level; the next starts when the tone is back`;
	const dir = s?.direction ? `, ${s.direction}` : '';
	return `Sweep ${sw.done + 1}${of} at this level${dir}`;
}

/** The target against the measured amplitude: "0.502 g against 0.500 g, +0.03 dB". */
export function errorWords(live: Pick<SineLiveHead, 'measured' | 'target' | 'error_db'> | null, unit = 'g'): string | null {
	if (!live || live.measured === null || live.target === null) return null;
	const e = live.error_db;
	return `${num(live.measured)} ${unit} against ${num(live.target)} ${unit}${e === null || e === undefined ? '' : `, ${e >= 0 ? '+' : '-'}${Math.abs(e).toFixed(2)} dB`}`;
}

/** The share of the schedule's test time done, from the service's two numbers; null when not known. */
export function progressOf(s: Pick<SineState, 'elapsed_s' | 'remaining_s'> | null): number | null {
	if (!s || s.elapsed_s === null || s.remaining_s === null) return null;
	const total = s.elapsed_s + s.remaining_s;
	return total > 0 ? Math.min(1, Math.max(0, s.elapsed_s / total)) : null;
}

/** A test's band in words: a dwell at one frequency is one tone, not a band from it to itself. */
export function bandWords(lo: number, hi: number, digits = 5): string {
	return lo === hi ? `One tone, ${formatNumber(lo, digits)} Hz` : `${formatNumber(lo, digits)} to ${formatNumber(hi, digits)} Hz`;
}

/** The share of the band the identification trusts, or null where it says nothing: a tone between its lines has no line judged, and a share that reads as none is not said beside a pass. */
export const trustedShare = (id: { trusted_frac: number | null; passed: boolean }): number | null => (id.trusted_frac === null || (id.passed && id.trusted_frac < 0.005) ? null : id.trusted_frac * 100);

/** The identification's facts in a line: "Coherence 0.98 against 0.50; 97% of the band trusted; lag 0 samples". */
export function identificationWords(id: SineState['identification']): string | null {
	if (!id) return null;
	const share = trustedShare(id);
	return `Coherence ${id.band_coherence.toFixed(2)} against ${id.gate_coherence.toFixed(2)}; ${share === null ? '' : `${Math.round(share)}% of the band trusted; `}lag ${id.lag_frames} ${id.lag_frames === 1 ? 'sample' : 'samples'}`;
}

/** A tracking filter's setting, in the service's words. */
export const trackingWords = (t: SineTracking): string => (t.kind === 'fixed' ? `${formatNumber(t.hz, 4)} Hz` : `${formatNumber(t.pct, 4)}% of the frequency, at most ${formatNumber(t.max_hz, 4)} Hz`);
