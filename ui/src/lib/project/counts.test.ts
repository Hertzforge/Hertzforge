import { describe, expect, it } from 'vitest';
import { counted } from './counts';

describe('a count in the words of what an object holds', () => {
	it('has its thousands set apart, and nothing else is touched', () => {
		expect(counted('4 records, 750000 samples')).toBe('4 records, 750,000 samples');
		expect(counted('4 records, 750,000 samples')).toBe('4 records, 750,000 samples');
		expect(counted('1200 points at 2048.5 Hz, SN 48213')).toBe('1,200 points at 2048.5 Hz, SN 48213');
	});
});
