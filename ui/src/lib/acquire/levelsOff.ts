/**
 * Alarms and aborts on the control, switched off level by level. A setup's draft keeps the two
 * switches with the level's row, so they stay with the level while its dB is edited; the control
 * service takes two lists of levels (PROTOCOL.md, "Alarms and Aborts by Level").
 */
import type { LevelsOff } from '$lib/protocol/levelsOff';

export type { LevelsOff };

/** What is switched off at one level; absent, both are on. */
export interface LevelOff {
	alarms_off?: boolean;
	aborts_off?: boolean;
}

/** What stays on when a level's alarms or aborts are off, said wherever one is. */
export const STILL_ON = "The drive limits, each channel's own abort, the limit channels and overload stay on at every level.";

/** The two lists of `levels` whose `rows` switch something off; a list with no level is left out. */
export function offToWire(levels: readonly number[], rows: readonly (LevelOff | undefined)[] | undefined): LevelsOff {
	const of = (k: keyof LevelOff) => [...new Set(levels.filter((_, i) => rows?.[i]?.[k]))];
	const [alarms_off_db, aborts_off_db] = [of('alarms_off'), of('aborts_off')];
	return { ...(alarms_off_db.length ? { alarms_off_db } : {}), ...(aborts_off_db.length ? { aborts_off_db } : {}) };
}

const has = (list: readonly number[] | undefined | null, db: number) => !!list?.some((x) => Math.abs(x - db) < 1e-6);

/** What a setup's or a run's lists switch off at `db`. */
export function offAt(s: LevelsOff | null | undefined, db: number): LevelOff {
	return { ...(has(s?.alarms_off_db, db) ? { alarms_off: true } : {}), ...(has(s?.aborts_off_db, db) ? { aborts_off: true } : {}) };
}

/** A row for each of `levels`, from a setup's lists. */
export const offFromWire = (levels: readonly number[], s: LevelsOff | null | undefined): LevelOff[] => levels.map((db) => offAt(s, db));

/** A row for each of `n` levels, from whatever was kept. */
export const fitOff = (rows: unknown, n: number): LevelOff[] => Array.from({ length: n }, (_, i) => ({ ...((Array.isArray(rows) ? rows[i] : null) as LevelOff | null) }));

/** "Aborts off", "Alarms and aborts off", or null when both are on. */
export function offWords(o: LevelOff | null | undefined): string | null {
	if (o?.alarms_off && o.aborts_off) return 'Alarms and aborts off';
	return o?.aborts_off ? 'Aborts off' : o?.alarms_off ? 'Alarms off' : null;
}

/**
 * What a run judges at `db`: a level between two of the schedule takes the upper one's switches,
 * one under the lowest takes the lowest's, and one over the highest has both on.
 */
export function offNow(s: (LevelsOff & { levels_db: readonly number[] | null }) | null | undefined, db: number | null | undefined): LevelOff {
	if (!s?.levels_db || db === null || db === undefined) return {};
	const up = [...s.levels_db].sort((a, b) => a - b).find((l) => l >= db - 1e-6);
	return up === undefined ? {} : offAt(s, up);
}

/** Rows for a list of levels being typed: a level that was there as it began keeps its switches. */
export function offAsTyped(levels: readonly number[], began: { levels: readonly number[]; rows: readonly LevelOff[] }): LevelOff[] {
	return levels.map((db) => ({ ...began.rows[began.levels.indexOf(db)] }));
}
