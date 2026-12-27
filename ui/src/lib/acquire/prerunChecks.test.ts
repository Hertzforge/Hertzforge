/** The pre-run checks as the review hold lists them. */
import { describe, expect, it } from 'vitest';
import type { PreRunCheck } from '$lib/protocol/types';
import { checksLogText, mockChecks, withChecks } from '$lib/protocol/mock/prerun';
import { checksHeading, checksOf, inShort, ordered } from './prerunChecks';

const check = (code: PreRunCheck['code'], severity: PreRunCheck['severity']): PreRunCheck => ({ code, severity, message: code, values: {} });

describe('the pre-run checks list', () => {
	it('draws nothing before the identification is done', () => {
		expect(checksOf(null)).toEqual([]);
		expect(checksOf({ verdict: 'pass', message: 'fine' })).toEqual([]);
		expect(checksOf({ verdict: 'pass', message: 'fine', checks: null })).toEqual([]);
	});

	it('lists warnings first and keeps the controller order otherwise', () => {
		const list = [check('drive_headroom', 'info'), check('uncorrected_lines', 'warning'), check('target_jump', 'info'), check('tone_products', 'warning')];
		expect(ordered(list).map((c) => c.code)).toEqual(['uncorrected_lines', 'tone_products', 'drive_headroom', 'target_jump']);
	});

	it('counts the warnings in its heading', () => {
		expect(checksHeading([check('none_apply', 'info')])).toBe('Pre-Run Checks: No Warnings');
		expect(checksHeading([check('uncorrected_lines', 'warning')])).toBe('Pre-Run Checks: 1 Warning');
		expect(checksHeading([check('uncorrected_lines', 'warning'), check('drive_headroom', 'warning')])).toBe('Pre-Run Checks: 2 Warnings');
	});
});

describe('the mock services pre-run checks', () => {
	it('give every module at least one check, and TWR reads its error floor', () => {
		for (const m of ['random', 'sine', 'shock', 'srs', 'mixed', 'twr'] as const) expect(mockChecks(m).length).toBeGreaterThan(0);
		expect(mockChecks('twr')).toEqual([expect.objectContaining({ code: 'error_floor', severity: 'info' }), expect.objectContaining({ code: 'reference_highpass' })]);
	});

	it('sit beside the verdict from arm, and only once the run is armed', () => {
		const checks = mockChecks('shock');
		expect(withChecks(null, checks)).toBeNull();
		expect(withChecks({ verdict: 'pass', message: 'fine' }, checks)).toEqual({ verdict: 'pass', message: 'fine', checks });
	});

	it('word the log line as the controller does', () => {
		expect(checksLogText(mockChecks('random'))).toBe('pre-run checks: no warnings');
		expect(checksLogText(mockChecks('mixed'))).toMatch(/^pre-run checks: 1 warning\. Tone distortion could set off the floor's alarm/);
	});
});

describe('a long check', () => {
	const long = "Tone distortion could set off the floor's alarm. If the shaker distorts 20 dB under each tone (30 dB for a third-order product), 4 products would pass the floor's alarm band of +3.0 dB, and the floor law cannot remove distortion: 194.00 Hz (2 x 97.00 Hz), 16.9 dB over the reference. 2 more products land on the floor's lines.";
	it('says its first sentence, and folds the rest whole', () => {
		const { first, rest } = inShort(long);
		expect(first).toBe("Tone distortion could set off the floor's alarm.");
		expect(`${first} ${rest}`).toBe(long);
	});
	it('is said whole when it is short, or one sentence', () => {
		expect(inShort('Drive peak 5.96 V pk. The ceiling is 8 V pk.')).toEqual({ first: 'Drive peak 5.96 V pk. The ceiling is 8 V pk.', rest: '' });
		const one = `The drive ${'is predicted '.repeat(20)}at 3.0 dB under.`;
		expect(inShort(one)).toEqual({ first: one, rest: '' });
	});
});
