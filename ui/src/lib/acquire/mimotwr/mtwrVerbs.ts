/**
 * What a MIMO TWR run offers now, and why a verb waits, from the run's state, this screen's role,
 * the setup and the operator's answers to a prediction hold. One pure function, so the run bar, the
 * run card's own verbs and the tests agree.
 *
 * The run bar's verbs (Apply Setup, Arm, Start, Proceed, New Run, Stop, Abort) follow the other
 * tests' rules; New Run is also offered while the run is held, as `mimo_twr.reset` takes a held run.
 * In the manual mode Iterate, Play Again and the level moves are the run card's: down to any lower
 * level between plays, up one once the level in force has passed (the service's ladder), and Go to
 * level for either. Resolve waits for
 * an answer on every held control. The unseen drive's hold offers its own choices, each one verb. Stop and Abort need no control; everything else does.
 */

import type { MimoTwrState } from '$lib/protocol/mimoTwr';
import { TABLE_RESTORED_WAIT, type ActionId, type ActionState, type SetupStatus } from '../actions';
import { heldWords } from '../setupFlow';
import { isPredictionHold, isUnseenDriveHold } from './mtwrWords';

export interface MtwrVerbContext {
	connected: boolean;
	controller: boolean;
	run: Pick<MimoTwrState, 'state' | 'phase' | 'mode' | 'rung' | 'levels_db' | 'last_play' | 'plays'> | null;
	setup: SetupStatus;
	setupErrors: number;
	busy: string | null;
	pending: string | null;
	/** Why the operator's answers to the hold cannot be sent yet, or null. */
	holdProblem: string | null;
	/** The service holds a channel table it restored; Arm and Start wait on it. */
	tableRestored?: boolean;
	/** What the station lacks for this run, each a sentence. */
	stationWaits?: string[];
	/** Why a control a seed made waits for its abort level, or null. */
	limitsWait?: string | null;
}

/** All that holds Start beside the setup itself, each a sentence with what to do: the channel table, a control with no abort level, the station. */
export const mtwrStartNeeds = (ctx: Pick<MtwrVerbContext, 'tableRestored' | 'limitsWait' | 'stationWaits'>): string[] => [...(ctx.tableRestored ? [TABLE_RESTORED_WAIT] : []), ...(ctx.limitsWait ? [ctx.limitsWait] : []), ...(ctx.stationWaits ?? [])];

/** All that holds Start of the run the service has: a setup changed since it was applied too. */
export function mtwrStartWaits(ctx: MtwrVerbContext): string[] {
	if (ctx.run?.state !== 'configured' && ctx.run?.state !== 'armed') return [];
	const needs = mtwrStartNeeds(ctx);
	if (ctx.setup === 'changed') needs.splice(ctx.tableRestored ? 1 : 0, 0, SETUP_CHANGED);
	return needs;
}

const SETUP_CHANGED = 'The setup changed since it was applied. Apply it first.';

export const MTWR_LIVE_STATES: MimoTwrState['state'][] = ['armed', 'running', 'held', 'review', 'stopping'];

export function mtwrIsLive(run: { state: MimoTwrState['state'] } | null | undefined): boolean {
	return !!run && MTWR_LIVE_STATES.includes(run.state);
}

const hidden: ActionState = { visible: false, enabled: false, reason: null };

function gateWith(ctx: MtwrVerbContext) {
	return (visible: boolean, verb: string, own: string | null, needsControl = true): ActionState => {
		if (!visible) return hidden;
		let reason: string | null = null;
		if (!ctx.connected) reason = 'The control service is not connected.';
		else if (needsControl && !ctx.controller) reason = `Take control to ${verb}.`;
		else if (ctx.busy && needsControl) reason = `Waiting for ${ctx.busy}.`;
		else reason = own;
		return { visible, enabled: reason === null, reason };
	};
}

/** The run bar's verbs, by its names. The bar's level and mode verbs are not offered. */
export function mtwrBarActions(ctx: MtwrVerbContext): Record<ActionId, ActionState> {
	const gate = gateWith(ctx);
	const state = ctx.run?.state ?? 'unconfigured';
	const live = MTWR_LIVE_STATES.includes(state);
	const waits = mtwrStartWaits(ctx);
	const armBlocks = (verb: string) => ctx.pending ?? (waits.length > 1 ? heldWords(waits.length, verb) : (waits[0] ?? null));
	const errors = ctx.setupErrors > 0 ? `Fix the ${ctx.setupErrors === 1 ? 'error' : `${ctx.setupErrors} errors`} in the setup first.` : null;
	return {
		apply: gate(!live, 'apply the setup', ctx.pending ?? errors ?? (ctx.setup === 'applied' ? 'The service already holds this setup.' : null)),
		arm: gate(state === 'configured', 'arm', armBlocks('Arm')),
		override: hidden,
		start: gate(state === 'configured' || state === 'armed', 'start', armBlocks('Start')),
		proceed: gate(state === 'review', 'proceed', null),
		level: hidden,
		mode: hidden,
		stop: gate(live, 'stop', state === 'stopping' ? 'The run is already stopping after the play in flight.' : null, false),
		abort: gate(live, 'abort', null, false),
		reset: gate(state === 'finished' || state === 'held', 'start a new run', ctx.setup === 'changed' ? 'The setup changed; apply it to start a new run from it.' : null)
	};
}

export function mtwrPrimary(ctx: MtwrVerbContext): ActionId | null {
	switch (ctx.run?.state ?? 'unconfigured') {
		case 'unconfigured':
			return 'apply';
		case 'configured':
			return ctx.setup === 'changed' ? 'apply' : 'start';
		case 'armed':
			return 'start';
		case 'review':
			return 'proceed';
		case 'finished':
			return ctx.setup === 'changed' ? 'apply' : 'reset';
		default:
			return null;
	}
}

export type MtwrOwnVerb = 'resolve' | 'unseen' | 'iterate' | 'play' | 'rung_down' | 'rung_up' | 'rung_to';

/** The run card's own verbs: Resolve the hold, answer the unseen drive's hold (one of the choices it offers), and in the manual mode Iterate, Play Again and the rungs. */
export function mtwrOwnActions(ctx: MtwrVerbContext): Record<MtwrOwnVerb, ActionState> {
	const gate = gateWith(ctx);
	const run = ctx.run;
	const manual = run?.mode === 'manual';
	const between = run?.state === 'running' && (run.phase === 'waiting' || run.phase === 'holding');
	const inFlight = run?.phase === 'iterating' || run?.phase === 'playing' ? 'A play is in flight.' : null;
	const rung = run?.rung ?? 0;
	const top = (run?.levels_db.length ?? 1) - 1;
	const levelOk = manual && run?.state === 'running';
	const notBetween = inFlight ?? (between ? null : 'Wait until the play in flight has been judged.');
	// The rung in force has passed when a play there passed: none has after a move to it.
	const passedHere = (run?.plays.at_rung ?? 0) > 0 && !!run?.last_play?.verdict.passed;
	return {
		resolve: gate(isPredictionHold(run), 'answer the hold', ctx.holdProblem),
		unseen: gate(isUnseenDriveHold(run), 'answer the hold', null),
		iterate: gate(manual && run?.state === 'running', 'play a correction', inFlight ?? (between ? null : 'Wait until the play in flight has been judged.')),
		play: gate(manual && run?.state === 'running', 'play the passed drive again', inFlight ?? (run?.last_play?.verdict.passed ? null : 'This level has not passed: play a correction first.')),
		rung_down: gate(levelOk, 'change the level', notBetween ?? (rung <= 0 ? 'Already at the first level.' : null)),
		rung_up: gate(levelOk, 'change the level', notBetween ?? (rung >= top ? 'Already at full level.' : passedHere ? null : 'This level has not passed: the ladder goes up after a pass.')),
		rung_to: gate(levelOk, 'change the level', notBetween)
	};
}
