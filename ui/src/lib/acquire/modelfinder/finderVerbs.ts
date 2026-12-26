/**
 * What a Model Finder run offers now, and why a verb waits. Pure functions, so the screen and the
 * tests agree. Every rule is the control service's: a verb offered here can still be refused there,
 * and the screen shows the refusal in the service's words. Stop and Abort need no control.
 */
import type { FinderCheck, FinderReleaseAction, FinderRun, FinderRunState } from '$lib/protocol/modelFinder';
import type { ActionId, ActionState, SetupStatus } from '../actions';

export const FINDER_LIVE_STATES: readonly (FinderRunState | 'none')[] = ['starting', 'armed', 'running', 'held', 'stopping'];

export function finderIsLive(run: { state: FinderRunState | 'none' } | null | undefined): boolean {
	return !!run && FINDER_LIVE_STATES.includes(run.state);
}

export interface FinderVerbContext {
	connected: boolean;
	controller: boolean;
	run: (Pick<FinderRun, 'state' | 'hold'> & Partial<Pick<FinderRun, 'ceiling'>>) | null;
	setup: SetupStatus;
	setupErrors: number;
	/** Why the setup cannot be judged yet, in words, or null. */
	pending: string | null;
	busy: string | null;
	/** Whether the selected station may run it, as the service last said. */
	runsHere: FinderCheck['runs_here'] | null;
}

const hidden: ActionState = { visible: false, enabled: false, reason: null };

function gateOf(ctx: FinderVerbContext) {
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

/** Why a station that needs a ceiling a person typed may not arm yet, or null. */
export const CEILING_FIRST = 'Type the ceiling for this article, with your name, under "Ceiling for This Article" on the Levels tab first.';
const untyped = (ctx: FinderVerbContext): string | null => (ctx.run?.ceiling?.needed && !ctx.run.ceiling.typed ? CEILING_FIRST : null);

/** The service's reason the station may not run it, or null. */
const refusedHere = (ctx: FinderVerbContext): string | null => (ctx.runsHere && !ctx.runsHere.allowed ? (ctx.runsHere.message ?? 'The selected station may not run the Model Finder.') : null);

export function finderActions(ctx: FinderVerbContext): Record<ActionId, ActionState> {
	const gate = gateOf(ctx);
	const state = ctx.run?.state ?? 'none';
	const live = FINDER_LIVE_STATES.includes(state);
	const errors = ctx.setupErrors > 0 ? `Fix the ${ctx.setupErrors === 1 ? 'error' : `${ctx.setupErrors} errors`} in the setup first.` : null;
	const changed = ctx.setup === 'changed' ? 'The setup changed since it was applied. Apply it first.' : null;
	const apply = gate(!live, 'apply the setup', errors ?? ctx.pending ?? (ctx.setup === 'applied' ? 'The service already holds this setup.' : null));
	const arm = gate(state === 'configured', 'arm', refusedHere(ctx) ?? changed ?? untyped(ctx));
	const start = gate(state === 'configured' || state === 'armed', 'start', refusedHere(ctx) ?? (state === 'configured' ? (changed ?? untyped(ctx)) : null));
	const stop = gate(live, 'stop', state === 'stopping' ? 'The run is already ramping down.' : null, false);
	const abort = gate(live, 'abort', null, false);
	const reset = gate(state === 'finished', 'start a new run', ctx.setup === 'changed' ? 'The setup changed; apply it to start a new run from it.' : null);
	return { apply, arm, override: hidden, start, proceed: hidden, level: hidden, mode: hidden, stop, abort, reset };
}

export function finderPrimary(ctx: FinderVerbContext): ActionId | null {
	switch (ctx.run?.state ?? 'none') {
		case 'none':
			return 'apply';
		case 'configured':
			return ctx.setup === 'changed' ? 'apply' : 'start';
		case 'armed':
			return 'start';
		case 'finished':
			return ctx.setup === 'changed' ? 'apply' : 'reset';
		default:
			return null;
	}
}

/** A seat may be shared, so its name does not say who gave their word. */
export const NAME_FIRST = 'Give your name.';

/** One of the two words a person may give at a hold: only what the hold lists, and never without the person's name and a reason. */
export function releaseAction(ctx: FinderVerbContext, action: FinderReleaseAction, reason: string, operator: string): ActionState {
	const offered = ctx.run?.state === 'held' && !!ctx.run.hold?.actions.includes(action);
	return gateOf(ctx)(offered, 'release the run', refusedHere(ctx) ?? (operator.trim() ? null : NAME_FIRST) ?? (reason.trim() ? null : 'Say why, for the record.'));
}

/** One more survey of a finished run's article: a person's act, and the drives come on at once. */
export function surveyAgainAction(ctx: FinderVerbContext & { run: (Pick<FinderRun, 'state' | 'hold'> & Partial<Pick<FinderRun, 'closing'>>) | null }): ActionState {
	return gateOf(ctx)(ctx.run?.state === 'finished' && !!ctx.run.closing?.may_survey_again, 'survey the article again', refusedHere(ctx));
}

/** Lowering the ceiling a person typed, once the run is armed. It is never raised in a run. */
export function lowerCeilingAction(ctx: FinderVerbContext): ActionState {
	const state = ctx.run?.state ?? 'none';
	return gateOf(ctx)(finderIsLive(ctx.run) && !!ctx.run?.ceiling?.typed, 'lower the ceiling', state === 'stopping' ? 'The run is already ramping down.' : null);
}

/** Changing the ceiling or a protection: a person's act on the applied setup, before it is armed. */
export function settingAction(ctx: FinderVerbContext): ActionState {
	const state = ctx.run?.state ?? 'none';
	const live = FINDER_LIVE_STATES.includes(state);
	return gateOf(ctx)(true, 'change this', live ? 'Set before the run is armed.' : state === 'configured' && ctx.setup === 'applied' ? null : 'Apply the setup first. A setup is applied with every protection on.');
}
