import { describe, expect, it } from 'vitest';
import type { Series, SpectrumView } from '$lib/protocol/types';
import { limitZones, overRunLook, RUN_REFERENCE, runLook } from './runLook';

const lines = Float64Array.from([10, 12, 14]);
const edges = Float64Array.from([9, 11, 13, 15]);
const stepped = (name: string, role: Series['role'], v: number): Series => ({ name, role, x: lines, y: lines.map(() => v), shape: 'steps', edges });

function control(extra: Series[] = []): SpectrumView {
	return {
		view: 'spectrum',
		title: 'Control',
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' },
		series: [
			stepped('Control', 'measured', 1),
			stepped('Reference', 'reference', 1),
			stepped('Alarm high', 'tolerance', 2),
			stepped('Alarm low', 'tolerance', 0.5),
			stepped('Abort high', 'abort', 4),
			stepped('Abort low', 'abort', 0.25),
			...extra
		]
	};
}

describe('a run plot in the report look', () => {
	it('draws the alarm and abort lines as the zones they bound, across each line’s bin', () => {
		const { zones, limits } = limitZones(control().series);
		expect(limits).toEqual([2, 3, 4, 5]);
		const byKind = (kind: string) => zones.filter((z) => z.kind === kind);
		expect(byKind('over')).toEqual([{ kind: 'over', x: [9, 11, 11, 13, 13, 15], lower: [4, 4, 4, 4, 4, 4], upper: null }]);
		expect(byKind('under')).toEqual([{ kind: 'under', x: [9, 11, 11, 13, 13, 15], lower: null, upper: [0.25, 0.25, 0.25, 0.25, 0.25, 0.25] }]);
		// between each alarm line and its abort line
		expect(byKind('warning').map((z) => [z.lower?.[0], z.upper?.[0]])).toEqual([
			[2, 4],
			[0.25, 0.5]
		]);
	});

	it('runs an alarm zone to the plot’s edge where there is no abort line', () => {
		const series = control().series.filter((s) => s.role !== 'abort');
		const { zones } = limitZones(series);
		expect(zones).toHaveLength(2);
		expect(zones[0]).toMatchObject({ kind: 'warning', upper: null });
		expect(zones[1]).toMatchObject({ kind: 'warning', lower: null });
	});

	it('takes a decimated limit’s outer edge: a high line’s largest value, a low line’s smallest', () => {
		const high: Series = { ...stepped('Abort high', 'abort', 4), y_min: Float64Array.from([3, 3, 3]) };
		const low: Series = { ...stepped('Abort low', 'abort', 0.25), y_min: Float64Array.from([0.2, 0.2, 0.2]) };
		const { zones } = limitZones([stepped('Control', 'measured', 1), high, low]);
		expect(zones.find((z) => z.kind === 'over')?.lower?.[0]).toBe(4);
		expect(zones.find((z) => z.kind === 'under')?.upper?.[0]).toBe(0.2);
	});

	it('leaves the limits as lines on a plot of several channels, whose names are told apart', () => {
		const series = control().series.map((s) => ({ ...s, name: `${s.name}, channel 3` }));
		expect(limitZones(series).zones).toEqual([]);
	});

	it('keeps the measured and reference lines, solid, the reference wide and gray, and moves a follower with its line', () => {
		const follower: Series = { ...stepped('Control (held)', 'measured', 1.1), follows: 0 };
		const { view, styles } = runLook(control([follower]));
		expect(view.series.map((s) => s.name)).toEqual(['Control', 'Reference', 'Control (held)']);
		expect(view.series[2].follows).toBe(0);
		expect(view.bands).toHaveLength(4);
		expect(styles[1]).toBe(RUN_REFERENCE);
		expect(styles.every((s) => s?.dash?.length === 0)).toBe(true);
	});

	it('keeps the zones a view brings, and its lines', () => {
		const own = { ...control(), bands: [{ kind: 'warning' as const, x: [9, 15], lower: [1, 1], upper: [2, 2] }] };
		const { view } = runLook(own);
		expect(view.bands).toBe(own.bands);
		expect(view.series).toHaveLength(6);
	});

	it('lets a person’s choice of look win over the run’s', () => {
		const looks = overRunLook([RUN_REFERENCE, undefined], [{ dash: [4, 2], dashName: 'dashed' }, { width: 3 }]);
		expect(looks[0]).toMatchObject({ dash: [4, 2], colorVar: '--series-specification' });
		expect(looks[1]).toEqual({ width: 3 });
	});
});
