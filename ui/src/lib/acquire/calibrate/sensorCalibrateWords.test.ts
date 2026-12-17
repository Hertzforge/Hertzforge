/** Sensor calibration in words: each result has words and a shape, never a colour alone. */
import { describe, expect, it } from 'vitest';
import {
	CLASS_WORDS,
	LIVE_STATUS_WORDS,
	kindWords,
	liveRows,
	liveTally,
	parseSensitivityTable,
	personOnly,
	referenceAt,
	refusalWords,
	responseViews,
	resultRows,
	sensorEndWords,
	sensorWaitingTitle,
	signed,
	stepWords
} from './sensorCalibrateWords';

import { measure, results, sensorRun } from './sensorCalibrateFixtures';

describe('the reference class', () => {
	it('names the result a calibration only against a reference standard', () => {
		expect(CLASS_WORDS.reference_standard.kind).toBe('calibration');
		expect(CLASS_WORDS.calibrated_gauge.kind).toBe('check');
		expect(CLASS_WORDS.working.kind).toBe('check');
		expect(CLASS_WORDS.reference_standard.result).toMatch(/calibration/);
		expect(CLASS_WORDS.calibrated_gauge.result).toMatch(/check, not a calibration/);
		expect(kindWords('calibration')).toBe('Calibration');
		expect(kindWords('check')).toBe('Check');
	});
});

describe('the reference sensitivity', () => {
	it('reads a typed table in order of frequency, and says what is wrong with one it cannot', () => {
		expect(parseSensitivityTable('1000, 10.2, -1.5\n100 10.1\n\n159.2;10.12').points).toEqual([
			{ hz: 100, mv_per_g: 10.1 },
			{ hz: 159.2, mv_per_g: 10.12 },
			{ hz: 1000, mv_per_g: 10.2, phase_deg: -1.5 }
		]);
		expect(parseSensitivityTable('100, ten').problem).toMatch(/Line 1/);
		expect(parseSensitivityTable('100, 10\n100, 11').problem).toMatch(/100 Hz twice/);
		expect(parseSensitivityTable('-5, 10').problem).toMatch(/positive/);
		expect(parseSensitivityTable('  ').problem).toMatch(/no points/);
	});

	it('takes one value across the band, reads a table on log frequency, and never extrapolates', () => {
		expect(referenceAt([{ hz: 100, mv_per_g: 10.13 }], 2000)).toBe(10.13);
		const t = [
			{ hz: 10, mv_per_g: 10 },
			{ hz: 1000, mv_per_g: 12 }
		];
		expect(referenceAt(t, 100)).toBeCloseTo(11, 12);
		expect(referenceAt(t, 10)).toBe(10);
		expect(referenceAt(t, 1000)).toBe(12);
		expect(referenceAt(t, 9.9)).toBeNull();
		expect(referenceAt(t, 1001)).toBeNull();
		expect(referenceAt([], 100)).toBeNull();
	});
});

describe('the steps and the person', () => {
	it('marks the acknowledgment and the review as a person’s, and titles each step', () => {
		expect(personOnly({ kind: 'acknowledgment', statements: ['a'] })).toBe(true);
		expect(personOnly({ kind: 'review', sensitivity_mv_per_g: 10, as_found_mv_per_g: null, expanded_pct: 1, verdict: 'pass' })).toBe(true);
		for (const kind of ['connection', 'swap', 'remount', 'nothing', 'finished'] as const) expect(personOnly({ kind } as never)).toBe(false);
		expect(sensorWaitingTitle({ kind: 'swap', text: '' })).toBe('Swap the Two Cables');
		expect(sensorWaitingTitle({ kind: 'nothing' }, 'measuring')).toBe('Measuring');
		expect(stepWords(measure(159.2, 'reference', 'swapped', 1))).toBe('Reference point at 159.2 Hz, 1.00 g, cables swapped, mount 2.');
		expect(stepWords(measure(2000))).toBe('Response at 2 kHz, 1.00 g.');
	});

	it('puts a plan the service refused in plain words', () => {
		const r = { verb: 'Plan the Run', reason: 'plan_refused', code: 'refused', title: '', message: 'no station calibration is in force and the channel swap is not used', facts: [], detail: undefined };
		expect(refusalWords(r)).toBe('The service will not plan this calibration. No station calibration is in force and the channel swap is not used.');
		expect(refusalWords({ ...r, reason: 'person_only', message: 'The acknowledgment is a person’s.' })).toMatch(/A person at the station gives this step; an agent cannot\.$/);
		expect(refusalWords({ ...r, reason: 'run_active', message: 'A simulation is running; stop it first.' })).toBe('Plan the Run was refused. A simulation is running; stop it first.');
	});
});

describe('the points as they come in', () => {
	it('lists every measuring step, with its reading and its sensitivity as read, and a shape for each status', () => {
		const run = sensorRun({ state: 'measuring', step: 3 });
		const readings = { 2: { step: 3, of: 7, hz: 159.2, ratio: { magnitude: 0.99, phase_deg: -0.3 }, coherence: 0.9999 } };
		const rows = liveRows(run, readings, [{ hz: 100, mv_per_g: 10 }]);
		expect(rows.map((r) => [r.step, r.status])).toEqual([
			[2, 'measured'],
			[3, 'measuring'],
			[4, 'to_come']
		]);
		expect(rows[0].asRead).toBeCloseTo(9.9, 12);
		expect(rows[1].asRead).toBeNull();
		expect(liveTally(rows)).toBe('1 of 3 points measured');
		const marks = Object.values(LIVE_STATUS_WORDS).map((w) => w.mark);
		expect(new Set(marks).size).toBe(marks.length);
		expect(liveRows(sensorRun({ state: 'running', step: 3 }), readings, [])[1].status).toBe('next');
	});
});

describe('the results', () => {
	it('gives each point its sensitivity, deviation, phase, uncertainty, TUR and result in words with a shape', () => {
		const rows = resultRows(results());
		expect(rows.map((r) => r.hz)).toEqual(['159.2 Hz', '100 Hz', '1 kHz']);
		expect(rows[0]).toMatchObject({ what: 'Reference point', deviation: '+0.39 of nominal', expanded: '±2.47', tur: '4.0:1', words: 'Pass', mark: '✓' });
		expect(rows[2]).toMatchObject({ deviation: '+1.20', phase: '-0.50', tolerance: '-5.0 to +5.0', words: 'Pass (in guard band)', mark: '◐' });
		expect(resultRows(null)).toEqual([]);
	});

	it('plots deviation and phase on log frequency with the tolerance band dotted, from the results', () => {
		const v = responseViews(results(), [], [])!;
		expect(v.from).toBe('results');
		expect(v.deviation.x.scale).toBe('log');
		expect(v.deviation.y.unit).toBe('%');
		expect(v.deviation.series.map((s) => [s.name, s.role])).toEqual([
			['Deviation', 'measured'],
			['Upper tolerance', 'tolerance'],
			['Lower tolerance', 'tolerance']
		]);
		expect(Array.from(v.deviation.series[0].x)).toEqual([100, 159.2, 1000]);
		expect(Array.from(v.deviation.series[0].y)).toEqual([-0.4, 0, 1.2]);
		expect(Array.from(v.deviation.series[1].y)).toEqual([5, 5]);
		expect(v.phase.title).toBe('Phase of the ratio');
	});

	it('plots the readings as read before the results, relative to the reference point, and nothing with one frequency', () => {
		const run = sensorRun({ state: 'measuring', step: 4 });
		const at = (step: number, hz: number, m: number) => ({ step, of: 7, hz, ratio: { magnitude: m, phase_deg: 1 }, coherence: 1 });
		const ref = [{ hz: 100, mv_per_g: 10 }];
		expect(responseViews(null, liveRows(run, { 2: at(3, 159.2, 1) }, ref), ref)).toBeNull();
		const v = responseViews(null, liveRows(run, { 2: at(3, 159.2, 1), 3: at(4, 100, 1.02) }, ref), ref)!;
		expect(v.from).toBe('as_read');
		expect(v.deviation.series).toHaveLength(1);
		expect(v.deviation.series[0].y[0]).toBeCloseTo(2, 9);
	});

	it('ends a finished run with its record in words', () => {
		const r = sensorRun({ state: 'finished', waiting: null, record: { record_id: '2026-12-15_sensor_T-1', path: 'p', sha256: 's', kind: 'check', passed: true, sensitivity_mv_per_g: 10.0388, accepted: true } });
		expect(sensorEndWords(r)).toBe('Check record 2026-12-15_sensor_T-1 written: 10.0388 mV/g; it passed, and the sensitivity found was accepted.');
	});
});

describe('signed figures', () => {
	it('reads a deviation that rounds to zero as +0.00, never -0.00', () => {
		expect(signed(-0.0004, 2)).toBe('+0.00');
		expect(signed(0, 2)).toBe('+0.00');
		expect(signed(-0.012, 2)).toBe('-0.01');
		expect(signed(0.11, 2)).toBe('+0.11');
		expect(signed(null, 2)).toBe('-');
	});
});
