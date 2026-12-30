import { describe, expect, it } from 'vitest';
import { addressOf, isMove, placeAt, type Place } from './places';

describe('the address of a screen', () => {
	it('is read back as the place it was written for', () => {
		for (const place of [{ workspace: 'signals' }, { workspace: 'report' }, { workspace: 'acquire', screen: 'chooser' }, { workspace: 'acquire', screen: 'mimo_random' }, { workspace: 'specify', stage: 0 }, { workspace: 'specify', stage: 6 }] as Place[]) {
			expect(placeAt(`#${addressOf(place)}`)).toEqual(place);
		}
		expect(placeAt('#analyze')).toEqual({ workspace: 'signals' });
		expect(placeAt('#elsewhere')).toBeNull();
		expect(placeAt('')).toBeNull();
	});

	it('is a step of the history for a move, and not for the first address or the same place said in full', () => {
		expect(isMove('#signals', 'specify/1')).toBe(true);
		expect(isMove('#acquire/chooser', 'acquire/random')).toBe(true);
		expect(isMove('', 'signals')).toBe(false);
		expect(isMove('#acquire', 'acquire/chooser')).toBe(false);
	});
});
