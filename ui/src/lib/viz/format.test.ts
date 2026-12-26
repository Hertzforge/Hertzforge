import { describe, expect, it } from 'vitest';
import { refusalFacts } from '$lib/acquire/words';
import { counted } from './format';

describe('a count with its noun', () => {
	it('is singular for one alone, and groups the thousands', () => {
		expect(counted(1, 'record')).toBe('1 record');
		expect(counted(0, 'record')).toBe('0 records');
		expect(counted(4096, 'point')).toBe('4,096 points');
		expect(counted(1, 'axis', 'axes')).toBe('1 axis');
		expect(counted(3, 'axis', 'axes')).toBe('3 axes');
	});

	it("is used for a station short of channels, whatever it answers", () => {
		expect(refusalFacts('not_enough_channels', { want_inputs: 1, want_outputs: 2, have_inputs: 0, have_outputs: 1 })).toEqual(['Needed 1 input and 2 outputs; the devices have 0 and 1']);
		expect(refusalFacts('not_enough_channels', {})).toEqual(['Needed - inputs and - outputs; the devices have - and -']);
	});
});
