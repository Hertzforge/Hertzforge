import { describe, expect, it } from 'vitest';
import type { Region } from '$lib/protocol/types';
import { namesApart, segmentWords } from './segments';

const of = (x0: number, x1: number, label: string, status: 'warn' | 'info', level = 0): Region => ({ x0, x1, kind: 'segment', label, status, level });

describe('the spans screening marked on a record', () => {
	it('are said in words, a line to a finding, with what waits for an answer', () => {
		const regions = [of(1.2, 1.4, 'Spikes, 101X+', 'warn'), of(3, 3, 'Spikes, 101X+', 'warn'), of(5, 6, 'Lost samples, 102X+', 'info', 1), { x0: 0, x1: 9, kind: 'span' } as Region];
		expect(segmentWords(regions)).toEqual(['Spikes, 101X+: 1.2 to 1.4 s, 3 s (waits for an answer)', 'Lost samples, 102X+: 5 to 6 s']);
		expect(segmentWords(Array.from({ length: 5 }, (_, k) => of(k, k + 0.5, 'Spikes', 'info')))).toEqual(['Spikes: 0 to 0.5 s, 1 to 1.5 s, 2 to 2.5 s and 2 more']);
	});
	it('are none where a view has none', () => expect(segmentWords([])).toEqual([]));
});

describe('the names written in marked spans', () => {
	it('are left out where one would be written over another on its row, and come back where there is room', () => {
		const at = (...lefts: number[]) => lefts.map((left, k) => ({ row: k === 3 ? 1 : 0, left, text: 'Spikes, 101X+' }));
		expect(namesApart(at(0, 20, 200, 20))).toEqual([true, false, true, true]);
		expect(namesApart(at(200, 100, 0))).toEqual([true, true, true]);
	});
});
