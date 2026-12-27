/** The MIMO run's state in plain words, for the level card and the run view. */

import type { MimoPhase, MimoStatus } from '$lib/protocol/mimo';
import { formatDb } from '$lib/viz/format';
import { bandClass, type BandClass, type RowBand } from '$lib/viz/scales';
import { endedEarly, noMoreBursts, onlyEarlierHold } from '../../model/model';

export const MIMO_PHASE_WORDS: Record<MimoPhase, string> = {
	idle: 'Setup not applied',
	starting: 'Building the station, nothing driving',
	armed: 'Armed, nothing driving',
	sysid_noise: 'Measuring the noise floor',
	sysid: 'Identifying: measuring the FRF',
	awaiting_review: 'Identification passed, holding for review',
	model_check: 'Held for the check of the stored model',
	check_burst: 'Checking the stored model at a low level',
	earlier_hold: 'Held: an earlier hold on this setup was not acknowledged',
	gate_failed: 'Held: identification did not pass its gates',
	prediction_exceeded: 'Held: a drive is predicted over its ceiling',
	engaged: 'Controlling',
	full_level: 'Controlling at full level',
	ramping_down: 'Stopping',
	stopped: 'Stopped',
	aborted: 'Aborted'
};

export interface MimoLevelStatus {
	mark: 'idle' | 'identify' | 'hold' | 'control' | 'ramp' | 'stop' | 'ended';
	text: string;
	tone: 'info' | 'pass' | 'warn' | 'fail';
}

/** What the run is doing, as a mark, a sentence and a tone. */
export function mimoLevelStatus(s: MimoStatus | null): MimoLevelStatus {
	if (!s) return { mark: 'idle', text: 'Waiting for the run', tone: 'info' };
	const words = MIMO_PHASE_WORDS[s.phase] ?? s.phase;
	// Idle is also the phase of an applied setup waiting for Start: say which (the card said
	// "Setup not applied" beside the service's "The service holds this setup"; HMI pass, 2026-12-14).
	if (s.phase === 'idle' && s.state === 'configured') return { mark: 'idle', text: 'Set up, not started', tone: 'info' };
	if (s.phase === 'idle' && s.state === 'finished') return { mark: 'ended', text: s.end?.message ?? 'Finished', tone: 'info' };
	switch (s.phase) {
		case 'sysid_noise':
		case 'sysid':
			return { mark: 'identify', text: words, tone: 'info' };
		case 'check_burst':
			return { mark: 'identify', text: words, tone: 'info' };
		case 'model_check':
			if (s.model?.waiting === 'identify') return { mark: 'hold', text: `Held: ${noMoreBursts(s.model).replace(/^./, (c) => c.toLowerCase())}`, tone: 'warn' };
			if (s.model?.waiting === 'acknowledge' && onlyEarlierHold(s.model)) return { mark: 'hold', text: s.model.hold?.because.includes('ledger_unusable') ? "Held: the record of the stored model's earlier checks cannot be used" : 'Held: an earlier check of the stored model was not acknowledged', tone: 'warn' };
			if (s.model?.waiting === 'acknowledge' && endedEarly(s.model)) return { mark: 'hold', text: endedEarly(s.model) === 'limit_reached' ? 'Held: a response reached a limit during the check' : 'Held: a response read far over what the stored model predicts', tone: 'warn' };
			if (s.model?.waiting === 'acknowledge' && s.model.mode === 'compare') return { mark: 'hold', text: 'Held: a gauge disagrees with the stored model', tone: 'warn' };
			return s.model?.waiting === 'acknowledge' ? { mark: 'hold', text: 'Held: the response has changed from the stored model', tone: 'warn' } : { mark: 'hold', text: words, tone: 'info' };
		case 'awaiting_review':
			return { mark: 'hold', text: words, tone: 'info' };
		case 'earlier_hold':
		case 'gate_failed':
		case 'prediction_exceeded':
			return { mark: 'hold', text: words, tone: 'warn' };
		case 'engaged':
			return { mark: 'ramp', text: s.level_db !== null ? `Controlling at ${formatDb(s.level_db)}` : words, tone: s.alarm ? 'warn' : 'pass' };
		case 'full_level':
			return { mark: 'control', text: s.level_db !== null ? `Controlling at ${formatDb(s.level_db)}` : words, tone: s.alarm ? 'warn' : 'pass' };
		case 'ramping_down':
			return { mark: 'stop', text: words, tone: 'info' };
		case 'stopped':
			return { mark: 'ended', text: s.end?.message ?? words, tone: 'info' };
		case 'aborted':
			return { mark: 'ended', text: s.end?.message ?? words, tone: 'fail' };
		default:
			return { mark: 'idle', text: words, tone: 'info' };
	}
}

/** The service's rms error of each row of the error map, by the row's name: every line in the band counts in it, where the map draws one line to a pixel column. */
export function errorOfRows(rows: readonly string[], status: Pick<MimoStatus, 'shape' | 'control_error_db'> | null): (number | null)[] {
	const labels = status?.shape?.labels ?? [];
	return rows.map((name) => status?.control_error_db?.[labels.indexOf(name)] ?? null);
}

/** An rms error, dB: how far the lines are from the reference, above or below, so it has no sign. */
export const sizeDb = (e: number | null | undefined): string => (e === null || e === undefined || !Number.isFinite(e) ? '-' : `${Math.abs(e).toFixed(2)} dB`);

/** Where an rms error stands against a control's bands. It does not say which side it is on, so the narrower one judges it. */
export const sizeClass = (e: number, band: RowBand | undefined): BandClass | null =>
	band ? bandClass(e, { alarm_db: [Math.min(...band.alarm_db), Math.min(...band.alarm_db)], abort_db: [Math.min(...band.abort_db), Math.min(...band.abort_db)] }) : null;
