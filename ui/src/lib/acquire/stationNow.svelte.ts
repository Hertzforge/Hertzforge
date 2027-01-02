/**
 * What the control service says of its station now, for every test type's screen: the rates to ask
 * it for, and what it waits on while it arms.
 */
import type { StationArming } from '$lib/protocol/types';
import type { LevelStatus } from './words';

let rates = $state.raw<readonly number[] | null>(null);
let waiting = $state.raw<StationArming | null>(null);

/** A test type's setup as its screen holds it, and as a new one is made. */
interface StartingSetup {
	isNew: () => boolean;
	renew: () => void;
}
const starting: StartingSetup[] = [];

/**
 * The rates the selected station is offered at, Hz; null from a service that does not say. A setup
 * still as a new one is made is made again at a rate of this station; one that was changed, opened
 * or run keeps its own.
 */
export function setRates(hz: readonly number[] | null | undefined): void {
	const now = hz?.length ? hz : null;
	if (now?.join() === rates?.join()) return;
	const fresh = starting.filter((s) => s.isNew());
	rates = now;
	for (const s of fresh) s.renew();
}
export const ratesNow = (): readonly number[] | null => rates;

/** The rate a new setup starts at: `usual`, or the nearest above it the station has, or its highest. */
export function startRate(usual: number): number {
	if (!rates) return usual;
	return rates.find((r) => r >= usual * (1 - 1e-9)) ?? rates[rates.length - 1];
}

/** Keep a screen's setup at a rate of the station for as long as it is as `fresh` makes one. */
export function startsOnStation<D>(of: { get: () => D; set: (d: D) => void; fresh: () => D; locked?: () => boolean }): void {
	starting.push({
		isNew: () => !of.locked?.() && JSON.stringify(of.get()) === JSON.stringify(of.fresh()),
		renew: () => of.set(of.fresh())
	});
}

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
