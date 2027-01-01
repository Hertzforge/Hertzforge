/**
 * The levels a new setup's schedule starts with: the Default Levels of the Configure screen, kept
 * on this computer for every test type. A setup keeps its own levels once it is made, and one
 * opened from a file, a project or a run has the levels it was saved with.
 */

/** What the setting is until someone changes it, and what the control service takes for a setup that names no levels. */
export const STANDARD_LEVELS: readonly number[] = [-12, -9, -6, -3, 0];

const KEY = 'hertzforge.defaultLevels';
const LOWEST_DB = -60;
const MOST = 20;

/** Why `levels` cannot be the default, or null when they can. */
export function levelsProblem(levels: readonly number[]): string | null {
	if (!levels.length) return 'Give at least one level.';
	if (levels.some((v) => !Number.isFinite(v))) return 'Every level is a number, in dB.';
	if (levels.length > MOST) return `Give ${MOST} levels at most.`;
	if (levels.some((v, i) => i > 0 && v <= levels[i - 1])) return 'The levels rise from one to the next.';
	if (levels[levels.length - 1] > 0) return 'A default level is not above 0 dB, the test spec. Set a higher level in the test itself.';
	if (levels[0] < LOWEST_DB) return `A level is at least ${LOWEST_DB} dB.`;
	return null;
}

function read(): readonly number[] {
	try {
		const kept: unknown = JSON.parse(localStorage.getItem(KEY) ?? 'null');
		if (Array.isArray(kept) && kept.every((v): v is number => typeof v === 'number') && !levelsProblem(kept)) return kept;
	} catch {
		// no storage, or not a list: the standard levels
	}
	return STANDARD_LEVELS;
}

let kept = $state.raw<readonly number[]>(read());

/** The levels a new setup starts with, lowest first, in dB from full level. */
export function defaultLevels(): number[] {
	return [...kept];
}

/** Keep `levels` as the default. Returns what is wrong with them, and then keeps nothing. */
export function keepDefaultLevels(levels: readonly number[]): string | null {
	const wrong = levelsProblem(levels);
	if (wrong) return wrong;
	kept = [...levels];
	try {
		localStorage.setItem(KEY, JSON.stringify(kept));
	} catch {
		// no storage: they last as long as the window
	}
	return null;
}

/** Levels as they are typed, "-12, -9, -6", into numbers (NaN where not one). */
export function parseLevels(text: string): number[] {
	return text
		.split(/[,\s;]+/)
		.filter((x) => x !== '')
		.map((x) => Number(x));
}

/** Levels as they are written: "-12, -9, -6". */
export const levelsText = (levels: readonly number[]): string => levels.join(', ');

/** A new schedule's levels, each holding for `dwell_s`; the last is held for the full level's own time. */
export function defaultLevelRows(dwell_s: number): { db: number; dwell_s: number }[] {
	return kept.map((db, i) => ({ db, dwell_s: i === kept.length - 1 ? 0 : dwell_s }));
}

/** A new pulse schedule's levels: `pulses` at each, and `full` at the last. */
export function defaultPulseRows(pulses: number, full: number): { db: number; pulses: number }[] {
	return kept.map((db, i) => ({ db, pulses: i === kept.length - 1 ? full : pulses }));
}

/** The Default Levels in place of `levels`. A level that was there keeps its dwell; a new one takes the first level's. */
export function replacedByDefault(levels: readonly { db: number; dwell_s: number }[]): { db: number; dwell_s: number }[] {
	const held = levels.slice(0, -1);
	return defaultLevelRows(held[0]?.dwell_s ?? 30).map((row, i, all) => (i === all.length - 1 ? row : { ...row, dwell_s: held.find((l) => l.db === row.db)?.dwell_s ?? row.dwell_s }));
}
