/** Names and values as rows, and back as the text the service takes. */
import { describe, expect, it } from 'vitest';
import { readPairs, writePairs } from './pairs';

describe('names and values', () => {
	it('are parted at the last colon of a line, or for an object at the first', () => {
		expect(readPairs('Bay: 2: 1.5', 'name_value')).toEqual([{ name: 'Bay: 2', value: '1.5' }]);
		expect(readPairs('Ratio: 1:4', 'json_object')).toEqual([{ name: 'Ratio', value: '1:4' }]);
		expect(readPairs('{"A": 1, "B": "x"}', 'json_object')).toEqual([{ name: 'A', value: '1' }, { name: 'B', value: 'x' }]);
	});

	it('come back as they were written, an empty row left out', () => {
		const rows = [{ name: ' A ', value: '1' }, { name: '', value: '' }, { name: 'B', value: '1:4' }];
		expect(writePairs(rows, 'json_object')).toBe('A: 1\nB: 1:4');
		const odd = [{ name: 'A: b', value: '3' }];
		expect(readPairs(writePairs(odd, 'json_object'), 'json_object')).toEqual(odd);
		expect(readPairs(writePairs(odd, 'name_value'), 'name_value')).toEqual(odd);
	});
});
