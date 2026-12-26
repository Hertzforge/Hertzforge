/**
 * The station a test screen's next run would drive, given to every screen header by the Acquire
 * workspace. While no run is live the header names this station, not the last run's, so a screen
 * whose last run was on the simulator does not say Simulator once NI is chosen (2026-12-12).
 */
import type { SimPlantHeld, StationClass } from '$lib/protocol/types';
import { getContext, setContext } from 'svelte';

export type StationSource = { source: 'SIM' | 'HARDWARE'; cls: StationClass };

/** The station a next run would drive, with how its plant softens when the simulator holds one that does. */
export type NextStation = StationSource & { softening?: SimPlantHeld['softening'] };

const KEY = Symbol('hertzforge-next-station');

/** Give the screens below the station a next run would drive (read when they draw). */
export function provideNextStation(read: () => NextStation | null): void {
	setContext(KEY, read);
}

/** The station a next run would drive, or undefined where no workspace provides it. */
export function nextStation(): (() => NextStation | null) | undefined {
	return getContext<(() => NextStation | null) | undefined>(KEY);
}

/** What a screen header names: the live run's station while one is live, else the next run's. */
export function headerStation(live: boolean, runSource: StationSource | null, next: StationSource | null | undefined): StationSource | null {
	if (live || next === undefined) return runSource;
	return next ?? runSource;
}

/**
 * What a screen header says of a plant that softens, or null for any other station. A live run
 * is on the plant the station holds, which is not changed while one is live.
 */
export function softeningWords(next: NextStation | null | undefined): { text: string; title: string } | null {
	const soft = next?.cls === 'sim' ? next.softening : undefined;
	if (!soft) return null;
	return {
		text: 'Softening Structure',
		title: `The simulated structure softens: ${soft.modes === 1 ? 'one mode falls' : `${soft.modes} modes fall`} in frequency with level, by up to ${Number((100 * soft.fraction).toPrecision(3))} %.`
	};
}

/** The last hardware station, offered back to the person while the service is on the simulator. */
export type StationRestore = { label: string; use: () => Promise<boolean>; why: string | null };

const RESTORE = Symbol('hertzforge-station-restore');

/** Give the screens below an offer to choose the last hardware station again (or null). */
export function provideStationRestore(read: () => StationRestore | null): void {
	setContext(RESTORE, read);
}

/** The offer, or undefined where no workspace provides one. */
export function stationRestore(): (() => StationRestore | null) | undefined {
	return getContext<(() => StationRestore | null) | undefined>(RESTORE);
}
