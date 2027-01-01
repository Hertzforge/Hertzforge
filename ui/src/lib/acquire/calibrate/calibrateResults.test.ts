import { describe, expect, it } from 'vitest';
import type { Point, Verdict } from '$lib/protocol/calibrate';
import { PAPER, graphGroups, graphSvg, recordCsv, recordPage, referenceStanding, type CalibrationRecordAnswer } from './calibrateResults';

const m = (error: number, verdict: Verdict = 'pass') => ({ reference: 1, station: 1 + error, error, expanded: 0.0003, tur: 12, verdict });
const point = (channel: string, range_v: number, nominal: number, found: number, left: number | null): Point => ({
	channel: { device_id: 'dev', channel, direction: channel.startsWith('a') ? 'input' : 'output' } as Point['channel'],
	quantity: 'dc_voltage',
	range_v,
	nominal,
	tolerance: { lower: -0.004, upper: 0.004, source: 'Maker\'s sheet, dc_voltage, 10 V range' },
	as_found: m(found, Math.abs(found) > 0.004 ? 'fail' : 'pass'),
	as_left: left === null ? null : m(left)
});

const answer: CalibrationRecordAnswer = {
	record: {
		record_id: 'CAL-1',
		kind: 'calibration',
		date: '2026-12-31',
		written_at: '2026-12-31T19:30:42Z',
		operator: 'A <b>Person</b>, Lab',
		ambient_c: 22,
		warm_up_min: null,
		procedure: { name: 'station calibration', version: 1, software: 'sds-control 0' },
		station: { backend: 'sim', devices: [{ device_id: 'dev', product: 'DT9837A', serial: '1' }], rate_hz: 46875 },
		references: [{ identity: 'K,DMM', model: 'DMM', serial: '2', calibrated_on: '2025-01-20', due_on: '2026-01-20' }],
		decision_rule: { coverage_k: 2, guard_band_below_tur: 4 },
		points: [
			point('ai0', 10, 9, 0.05, 0.001),
			point('ai0', 10, -9, -0.002, -0.001),
			point('ai0', 1, 0.9, 0.0001, null),
			{ ...point('ao0', 10, 2.12, 0.0006, null), quantity: 'ac_voltage', hz: 1000, tolerance: null, as_found: m(0.0006, 'indication') }
		],
		corrections: [{ channel: { device_id: 'dev', channel: 'ai0', direction: 'input' } as Point['channel'], range_v: 10, correction: { gain: 1.0005, offset_v: -0.001 }, replaces: null }],
		due_on: '2027-12-31',
		statements: ['Traceable through the reference instrument named.', 'Not an accredited certificate.']
	},
	sha256: 'abc',
	passed: true,
	simulated: false
};

describe('the graphs', () => {
	it('groups the points that have limits by channel and range, in level order, in millivolts', () => {
		const g = graphGroups(answer.record.points);
		expect(g.map((x) => x.title)).toEqual(['AI0, ±10 V Range', 'AI0, ±1 V Range']);
		expect(g[0].points.map((p) => p.x)).toEqual([-9, 9]);
		expect(g[0].points[1]).toMatchObject({ upper: 4, lower: -4, found: 50, left: 1 });
		expect(g[1].points[0].left).toBeNull();
	});

	it('keeps every point on the plot, one far over its limit too', () => {
		const svg = graphSvg(graphGroups(answer.record.points)[0], PAPER);
		const ys = [...svg.matchAll(/<circle cx="[^"]+" cy="([^"]+)"/g)].map((x) => Number(x[1]));
		expect(ys).toHaveLength(4);
		for (const y of ys) expect(y > 26 && y < 184).toBe(true);
		expect(svg).not.toContain('NaN');
		// one point alone still draws
		expect(graphSvg(graphGroups(answer.record.points)[1], PAPER)).not.toMatch(/NaN|Infinity/);
	});
});

describe('the page and the values', () => {
	it('holds the record, says a reference past its due date, and escapes what a person typed', () => {
		const page = recordPage(answer);
		for (const s of ['CAL-1', 'Passed', 'Past due on 2026-12-31', '46875 Hz', '1.000500', 'Not an accredited certificate.', 'SHA-256 abc']) expect(page).toContain(s);
		expect(page).toContain('does not show traceability');
		expect(page).not.toContain('Traceable through');
		expect(page).not.toContain('<b>Person');
		expect(page).not.toContain('<script');
		expect(page.match(/<figure>/g)).toHaveLength(2);
		expect(recordPage(answer, true)).toContain('print()');
	});

	it('keeps the claim of traceability where the reference was in date', () => {
		const r = { ...answer.record, references: [{ ...answer.record.references[0], due_on: '2027-01-20' }] };
		expect(recordPage({ ...answer, record: r })).toContain('Traceable through the reference instrument named.');
	});

	it('says a simulated record is one', () => {
		expect(recordPage({ ...answer, simulated: true })).toContain('Made on the simulator');
	});

	it('writes every point at full precision, quoting what needs it', () => {
		const lines = recordCsv(answer).trimEnd().split('\r\n');
		expect(lines).toContain('Operator,"A <b>Person</b>, Lab"');
		const head = lines.findIndex((l) => l.startsWith('Channel,'));
		expect(lines.length - head - 1).toBe(4);
		expect(lines[head + 1].split(',').slice(0, 7)).toEqual(['dev/ai0', '10', 'DC', '', '9', '-0.004', '0.004']);
		expect(new Set(lines.slice(head).map((l) => l.split(',').length)).size).toBe(1);
	});

	it('judges a reference on the day of the calibration', () => {
		const r = answer.record.references[0];
		expect(referenceStanding(r, '2026-01-20')).toBe('In date');
		expect(referenceStanding({ ...r, due_on: null }, '2026-01-20')).toBe('No due date given');
	});
});
