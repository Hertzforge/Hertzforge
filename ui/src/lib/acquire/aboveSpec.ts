/**
 * Levels above the test spec, as the screens word them. A level is above it when it is over 0 dB;
 * what that comes to in g is the service's to say.
 */
import type { AboveSpec } from '$lib/protocol/types';

export const aboveSpec = (level_db: number): boolean => Number.isFinite(level_db) && level_db > 0;

/** Whether a level of a spec scaled by `scale_db` is over it: by its own sign, or with the scale. */
export const levelAboveSpec = (level_db: number, scale_db = 0): boolean => aboveSpec(level_db) || aboveSpec(Number((level_db + scale_db).toFixed(3)));

const level = (v: number): string => `${v > 0 ? '+' : '-'}${Number(Math.abs(v).toFixed(2))} dB`;

/** The question for a level that may have lost its minus sign. */
export const didYouMean = (above: Pick<AboveSpec, 'db'>): string => `Did you mean ${level(-above.db)}?`;

/** What a level over the spec says until the service has said what it comes to. */
export const levelAboveWords = (level_db: number): string => `${level(level_db)} is above the test spec. ${didYouMean({ db: level_db })}`;
