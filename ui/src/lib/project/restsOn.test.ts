import { describe, expect, it } from 'vitest';
import { deletionQuestion, restsInSummary, saidToRest } from './restsOn';

const summary = {
	objects: [
		{ name: 'Flight 1', kind: 'time_history', groups: [] },
		{ name: 'Life', kind: 'environment', groups: [], events: [{ name: 'Ascent', kind: 'random', duration_s: 60, sources: [{ object: 'Flight 1', class: 'field', label: null }] }] },
		{ name: 'Pairs', kind: 'matched_modes', groups: [], between: ['Set A', 'Set B'] }
	]
} as never;

describe('what rests on an object', () => {
	it('names the event that reads it', () => {
		expect(restsInSummary(summary, ['Flight 1'])).toEqual([{ of: 'Flight 1', words: 'the event Ascent of Life' }]);
		expect(restsInSummary(summary, ['Set B'])).toEqual([{ of: 'Set B', words: 'Pairs' }]);
	});

	it('says nothing of what goes with it', () => {
		expect(restsInSummary(summary, ['Flight 1', 'Life'])).toEqual([]);
	});

	it('asks with what the service says rests on it, and with the parts that go', () => {
		const rests = saidToRest({ rests: [{ name: 'A', on: ['read by step 3 of Ascent', 'B was made from it'] }] });
		expect(deletionQuestion(['A'], rests, false, '2 of A')).toBe('Delete 2 of A? 2 things rest on it:\n\nread by step 3 of Ascent\nB was made from it');
	});

	it('asks with the names, and does not ask where nothing rests on it', () => {
		expect(deletionQuestion(['Flight 1'], restsInSummary(summary, ['Flight 1']), true)).toBe('Delete Flight 1? This rests on it:\n\nthe event Ascent of Life');
		expect(deletionQuestion(['A', 'B'], [{ of: 'A', words: 'x' }, { of: 'B', words: 'y' }], false)).toBe('Delete these 2 objects? 2 things rest on them:\n\nA: x\nB: y');
		expect(deletionQuestion(['A'], [], false)).toBeNull();
		expect(deletionQuestion(['A'], [], true)).toContain('its steps may read it');
	});
});
