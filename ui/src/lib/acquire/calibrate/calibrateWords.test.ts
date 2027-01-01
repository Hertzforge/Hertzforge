/** Station calibration in words: each result has words and a shape, never a colour alone. */
import { describe, expect, it } from 'vitest';
import type { CalibrateRun, Point } from '$lib/protocol/calibrate';
import { reviewWords, tallyWords, meterLabel, meterNote, VERDICT_WORDS, acknowledged, endWords, millivolts, pointRows, progressWords, proposalWords, tally, volts, waitingTitle } from './calibrateWords';

const out0 = { device_id: 'SimCalOut', channel: 'ao0', direction: 'output' as const };

function point(over: Partial<Point> = {}): Point {
	return {
		channel: out0,
		quantity: 'dc_voltage',
		range_v: 10,
		nominal: 9,
		tolerance: { lower: -0.0035, upper: 0.0035, source: 'spec' },
		as_found: { station: 9.031, error: 0.031, expanded: 0.0002, verdict: 'fail' },
		as_left: { station: 9.0001, error: 0.0001, expanded: 0.0002, verdict: 'pass' },
		...over
	};
}

function run(over: Partial<CalibrateRun> = {}): CalibrateRun {
	return {
		run_id: 'calibrate-0001',
		mode: 'calibrate',
		state: 'running',
		waiting: null,
		meter_waiting: false,
		acknowledged: true,
		step: 4,
		steps: 50,
		plan: null,
		points: null,
		proposals: null,
		record: null,
		station: { kind: 'sim', devices: [], outputs: [], inputs: [], rate_hz: 20000 },
		message: '',
		log_last: 0,
		...over
	};
}

describe('calibration words', () => {
	it('gives every result its own words and its own shape', () => {
		const marks = Object.values(VERDICT_WORDS).map((v) => v.mark);
		const words = Object.values(VERDICT_WORDS).map((v) => v.words);
		expect(new Set(marks).size).toBe(marks.length);
		expect(new Set(words).size).toBe(words.length);
	});

	it('shows each point as found and as left, and the result that stands', () => {
		const rows = pointRows([point(), point({ quantity: 'ac_voltage', hz: 1000, nominal: 3, as_left: null, as_found: { station: 3.0, error: 0.0001, expanded: 0.001, verdict: 'pass' } })]);
		expect(rows[0]).toMatchObject({ channel: 'SimCalOut/ao0', quantity: 'DC', nominal: '9.000000 V', tolerance: '±3.500 mV', standing: 'pass' });
		expect(rows[0].asFound).toMatchObject({ error: '+31.000 mV', words: 'Fail', mark: '✗' });
		expect(rows[0].asLeft).toMatchObject({ words: 'Pass', mark: '✓' });
		expect(rows[1]).toMatchObject({ quantity: 'AC 1000 Hz', nominal: '3.000000 V rms', asLeft: null, standing: 'pass' });
		expect(tally(rows)).toEqual({ pass: 2, toCorrect: 0, fail: 0, other: 0 });
		expect(tally(pointRows([point({ as_left: null })]))).toEqual({ pass: 0, toCorrect: 0, fail: 1, other: 0 });
	});

	it('does not call an as-found reading a failure while a calibration can correct it', () => {
		const cal = (over: Partial<Point>) => pointRows([point(over)], 'calibrate')[0];
		const off = cal({ as_left: null });
		expect(off.asFound).toMatchObject({ words: 'Needs correction', mark: '△' });
		expect(tallyWords(tally([off]))).toBe('0 pass, 1 to correct');
		expect(tallyWords(tally([cal({})]))).toBe('1 pass, 0 fail');
		// No signal: no correction takes that out.
		const dead = cal({ as_left: null, as_found: { station: 0, error: -9, expanded: 0.0002, verdict: 'fail' } });
		expect(dead.asFound).toMatchObject({ words: 'Check the connection', mark: '✗' });
		expect(tallyWords(tally([dead, off]))).toBe('0 pass, 1 to correct, 1 fail');
		// As left out of tolerance is a failure.
		const left = cal({ as_left: { station: 9.031, error: 0.031, expanded: 0.0002, verdict: 'fail' } });
		expect(left.asLeft?.words).toBe('Fail');
		expect(tally([left]).fail).toBe(1);
		// The signal lost between the two.
		expect(cal({ as_left: { station: 0, error: -9, expanded: 0.0002, verdict: 'fail' } }).asLeft?.words).toBe('Check the connection');
	});

	it('says what a review asks, and offers a choice only where there is one', () => {
		const p = (correction: { gain: number; offset_v: number } | null) => ({ channel: out0, range_v: 10, coupling: null, correction, replaces: null, reason: '' });
		const fix = { gain: 0.997, offset_v: 0 };
		expect(reviewWords([p(fix)], [point()])).toEqual({ text: expect.stringMatching(/is normal. Accept/), choice: true });
		const good = point({ as_found: { station: 9, error: 0, expanded: 0.0002, verdict: 'pass' } });
		expect(reviewWords([p(null)], [good])).toEqual({ text: expect.stringMatching(/nothing to correct/), choice: false });
		expect(reviewWords([p(null)], [point()])).toEqual({ text: expect.stringMatching(/SimCalOut\/ao0: too far out/), choice: false });
	});

	it('needs every statement ticked before the acknowledgment', () => {
		const s = ['Calibration is about to start.', 'The drive outputs are disconnected from the amplifier.'];
		expect(acknowledged(s, [true, false])).toBe(false);
		expect(acknowledged(s, [true, true])).toBe(true);
		expect(acknowledged([], [])).toBe(false);
	});

	it('names the step the run waits on', () => {
		expect(waitingTitle({ kind: 'acknowledgment', statements: [] })).toBe('Acknowledge Before Anything Is Driven');
		expect(waitingTitle({ kind: 'review', proposals: [] })).toBe('Review the Corrections');
		expect(waitingTitle({ kind: 'nothing' }, true)).toBe('Enter the Meter Reading');
		expect(waitingTitle(null)).toBe('Not Started');
	});

	it('says the progress, a proposal and the end in words', () => {
		expect(progressWords(run())).toBe('Step 5 of 50');
		expect(proposalWords({ channel: out0, range_v: 10, coupling: null, correction: { gain: 0.997, offset_v: -0.004 }, replaces: null, reason: 'error past a quarter of tolerance' })).toBe(
			'gain 0.997000, offset -4.000 mV: error past a quarter of tolerance'
		);
		expect(endWords(run({ state: 'finished', record: { record_id: 'CAL-20261215-120000', path: '', sha256: '', passed: true, due_on: '2027-12-15' } }))).toBe(
			'Record CAL-20261215-120000 written; it passed, next due 2027-12-15.'
		);
		expect(endWords(run({ state: 'stopped', message: 'Stopped; the drive is at zero.' }))).toBe('Stopped; the drive is at zero.');
		expect(volts(null)).toBe('-');
		expect(millivolts(0.0012)).toBe('+1.200 mV');
	});
});

describe('the meters to choose from', () => {
	const none = { meters: [], not_listed: [], outputs: [], bench_meter: false };
	it('says which is not connected, and what is on USB but not listed', () => {
		expect(meterLabel({ name: 'dmm', title: 'Bench Meter', connected: false })).toBe('Bench Meter (not connected)');
		expect(meterLabel({ name: 'dmm', title: null, connected: null })).toBe('dmm');
		expect(meterNote({ ...none, not_listed: [{ title: 'Maker M1', usb: '1:2' }] })).toMatch(/Maker M1/);
		expect(meterNote(none)).toMatch(/no reference meter/);
		expect(meterNote({ ...none, bench_meter: true })).toBeNull();
	});
});
