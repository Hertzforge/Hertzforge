import { describe, expect, it } from 'vitest';
import { noteTyped, sameRate, shownNumber } from './shownNumber';

describe('a number in a setup box', () => {
	it('is written to the digits it supports where arithmetic left it long', () => {
		expect(shownNumber(52.199999999999946)).toBe('52.2');
		expect(shownNumber(5120.00000000007)).toBe('5120');
		expect(shownNumber(2047.99999992807)).toBe('2048');
		expect(shownNumber(0.0123456789012)).toBe('0.0123457');
		expect(shownNumber(1234567.123456789)).toBe('1234567');
		// a level is read to four digits, its whole part kept
		expect([shownNumber(0.017260212345, 4), shownNumber(12345.678901, 4), shownNumber(0.0172602, 4)]).toEqual(['0.01726', '12346', '0.0172602']);
	});
	it('is written whole where a person typed it', () => {
		for (const v of [0, -3, 0.00012345, 12345.678, 51200, 123456789012]) expect(shownNumber(v)).toBe(String(v));
		expect(shownNumber(Number.NaN)).toBe('');
		// however many digits: only what the program made is shortened
		expect(shownNumber(0.1234567891234)).toBe('0.123457');
		noteTyped(0.1234567891234);
		expect(shownNumber(0.1234567891234)).toBe('0.1234567891234');
		// typed in a display unit, the number held comes back a hair off what was typed
		noteTyped(0.30000000000000004, 0.3123456789);
		expect(shownNumber(0.30000000000000004)).toBe('0.3123456789');
	});
});

describe('two rates', () => {
	it('are the same to a part in a million, and not beyond', () => {
		expect(sameRate(2047.99999992807, 2048)).toBe(true);
		expect(sameRate(2048, 2048.01)).toBe(false);
	});
});
