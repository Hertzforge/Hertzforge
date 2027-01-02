/** Alarms and aborts off by level: the draft's switches, the lists the service takes, and the words on a run. */
import { describe, expect, it } from 'vitest';
import { fitOff, offAsTyped, offFromWire, offNow, offToWire, offWords } from './levelsOff';

const LEVELS = [-12, -9, -6, -3, 0];

describe('the two lists', () => {
	it('name the levels that are switched off, and are left out when none is', () => {
		const rows = [{ alarms_off: true, aborts_off: true }, { aborts_off: true }, {}, {}, {}];
		expect(offToWire(LEVELS, rows)).toEqual({ alarms_off_db: [-12], aborts_off_db: [-12, -9] });
		expect(offToWire(LEVELS, [])).toEqual({});
		expect(offToWire(LEVELS, [{ aborts_off: false }])).toEqual({});
	});

	it('come back as the same switches', () => {
		const wire = { alarms_off_db: [-9], aborts_off_db: [-12, -9] };
		expect(offToWire(LEVELS, offFromWire(LEVELS, wire))).toEqual(wire);
		expect(offFromWire(LEVELS, undefined)).toEqual([{}, {}, {}, {}, {}]);
	});
});

describe('a list of levels being typed', () => {
	it('keeps the switches of the levels that stay, and turns both on for one that is new', () => {
		const began = { levels: [-12, -9, 0], rows: [{ aborts_off: true }, {}, {}] };
		expect(offAsTyped([-12, -10, 0], began)).toEqual([{ aborts_off: true }, {}, {}]);
		// -12 typed over: on its way through -1 nothing else is switched off
		expect(offAsTyped([-1, -9, 0], began)).toEqual([{}, {}, {}]);
		expect(offAsTyped([-12, -9, 0], began)).toEqual([{ aborts_off: true }, {}, {}]);
	});
});

describe('kept rows', () => {
	it('fit the levels, whatever was kept', () => {
		expect(fitOff([{ aborts_off: true }, {}, {}], 2)).toEqual([{ aborts_off: true }, {}]);
		expect(fitOff(undefined, 2)).toEqual([{}, {}]);
	});
});

describe('what a run judges now', () => {
	const run = { levels_db: LEVELS, aborts_off_db: [-12, -9], alarms_off_db: [-12] };
	it('takes the upper of two levels between them, and both on over the highest', () => {
		expect(offWords(offNow(run, -12))).toBe('Alarms and aborts off');
		expect(offWords(offNow(run, -20))).toBe('Alarms and aborts off');
		expect(offWords(offNow(run, -10))).toBe('Aborts off');
		expect(offNow(run, -8.5)).toEqual({});
		expect(offNow(run, 0)).toEqual({});
		expect(offNow({ ...run, aborts_off_db: [0] }, 1)).toEqual({});
		expect(offNow(run, null)).toEqual({});
	});
});
