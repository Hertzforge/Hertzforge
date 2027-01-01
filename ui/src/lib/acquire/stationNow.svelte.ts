/**
 * What the control service says of its station now, for every test type's screen: the rates to ask
 * it for, and what it waits on while it arms.
 */
import type { StationArming } from '$lib/protocol/types';
import type { LevelStatus } from './words';

let rates = $state.raw<readonly number[] | null>(null);
let waiting = $state.raw<StationArming | null>(null);

/** The rates the selected station is offered at, Hz; null from a service that does not say. */
export const setRates = (hz: readonly number[] | null | undefined): void => void (rates = hz?.length ? hz : null);
export const ratesNow = (): readonly number[] | null => rates;

/** `station.arming`, or null when nothing is known of it: a connection that was lost or read anew. */
export const setArming = (d: StationArming | null): void => void (waiting = d?.active ? d : null);

const STEP_WORDS = { checking: 'Checking the sensors', settling: 'Settling the sensors' } as const;

/** States in which a run is not the one that is arming, or says something that matters more. */
const KEEPS = new Set(['unconfigured', 'blocked', 'stopping', 'finished']);

/**
 * What the station of a run in `state` is waiting on, in words; null when it waits on nothing or
 * the run has no part in it. Nothing drives while a station waits, so a run that is set up or
 * under way when it does is the one that is arming.
 */
export function armingWords(state: string | null | undefined): string | null {
	if (!waiting || !state || KEEPS.has(state)) return null;
	const doing = waiting.step ? STEP_WORDS[waiting.step] : 'Checking and settling the sensors';
	return `${doing}: ${Math.floor(waiting.elapsed_s)} s so far, nothing driving`;
}

/** A level card's status line, or what the station of its run is waiting on. */
export function withArming(status: LevelStatus, state: string | null | undefined): LevelStatus {
	const text = armingWords(state);
	return text ? { mark: 'armed', text, tone: 'info' } : status;
}
