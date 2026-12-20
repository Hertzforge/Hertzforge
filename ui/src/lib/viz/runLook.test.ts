import { describe, expect, it } from 'vitest';
import type { Series, SpectrumView } from '$lib/protocol/types';
import { limitLook, limitZones, overRunLook, RUN_MEASURED, RUN_REFERENCE, runLook, stackedAlpha, ZONE_ALPHA, zoneCount } from './runLook';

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

	it('keeps the measured and reference lines, solid, the reference thin and gray, the measurement bold in teal with a gap around it, and moves a follower with its line', () => {
		const follower: Series = { ...stepped('Control (held)', 'measured', 1.1), follows: 0 };
		const { view, styles } = runLook(control([follower]));
		expect(view.series.map((s) => s.name)).toEqual(['Control', 'Reference', 'Control (held)']);
		expect(view.series[2].follows).toBe(0);
		expect(view.bands).toHaveLength(4);
		expect(styles[1]).toBe(RUN_REFERENCE);
		expect(styles[0]).toBe(RUN_MEASURED);
		expect(styles.every((s) => s?.dash?.length === 0)).toBe(true);
		expect(RUN_REFERENCE).toMatchObject({ width: 1.25, colorVar: '--series-run-reference' });
		expect(RUN_MEASURED).toMatchObject({ width: 2, colorVar: '--series-run-measured', halo: true });
		expect(RUN_MEASURED.width!).toBeGreaterThan(RUN_REFERENCE.width!);
	});

	it('keeps the zones a view brings, and its lines', () => {
		const own = { ...control(), bands: [{ kind: 'warning' as const, x: [9, 15], lower: [1, 1], upper: [2, 2] }] };
		const { view } = runLook(own);
		expect(view.bands).toBe(own.bands);
		expect(view.series).toHaveLength(6);
	});

	it('lets a person’s choice of look win over the run’s', () => {
		const looks = overRunLook([RUN_REFERENCE, undefined], [{ dash: [4, 2], dashName: 'dashed' }, { width: 3 }]);
		expect(looks[0]).toMatchObject({ dash: [4, 2], colorVar: '--series-run-reference' });
		expect(looks[1]).toEqual({ width: 3 });
	});
});

describe('a plot drawn in the run look only where it has limits', () => {
	// the names the analysis service sends a specification's limits under (service/spec_lines.py)
	const spec = (names: [string, string, string, string]): SpectrumView => ({
		view: 'spectrum',
		title: 'BARC Response Specification',
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		y: { label: 'Specification', unit: 'g²/Hz', scale: 'log' },
		series: [
			stepped('101X+/101X+', 'measured', 1),
			stepped(names[0], 'tolerance', 0.7),
			stepped(names[1], 'tolerance', 1.4),
			stepped(names[2], 'abort', 0.5),
			stepped(names[3], 'abort', 2)
		]
	});

	it('shades a specification’s alarm and abort limits, sent as lower and upper', () => {
		const { view, styles } = limitLook(spec(['Alarm, lower', 'Alarm, upper', 'Abort, lower', 'Abort, upper']));
		expect(view.series.map((s) => s.name)).toEqual(['101X+/101X+']);
		expect(view.bands?.map((z) => z.kind).sort()).toEqual(['over', 'under', 'warning', 'warning']);
		expect(styles).toEqual([RUN_MEASURED]);
	});

	it('leaves a plot with no limits as it was sent', () => {
		const plain: SpectrumView = { ...spec(['a', 'b', 'c', 'd']), series: [stepped('101X+/101X+', 'measured', 1)] };
		expect(limitLook(plain)).toEqual({ view: plain, styles: [] });
	});

	it('shades each record’s own limits on a plot of several records', () => {
		const one = spec(['101X+: Alarm, lower', '101X+: Alarm, upper', '101X+: Abort, lower', '101X+: Abort, upper']);
		const other = one.series.map((s) => ({ ...s, name: s.name.replace('101X+', '102X+'), y: s.y.map((y) => y * 10) }));
		const { view, styles } = limitLook({ ...one, series: [...one.series, ...other] });
		expect(view.series.map((s) => s.name)).toEqual(['101X+/101X+', '102X+/101X+']);
		// two records are not both the run's teal: each keeps its own color, drawn solid
		expect(styles.every((s) => s !== RUN_MEASURED && s?.colorVar === undefined && s?.dash?.length === 0)).toBe(true);
		expect(view.bands?.length).toBe(8);
		// each record's abort zone starts at its own abort line, not the other's
		const over = (view.bands ?? []).filter((z) => z.kind === 'over').map((z) => z.lower?.[0]);
		expect(over).toEqual([2, 20]);
	});

	it('shades many records’ zones so all of them laid over one another add up to one record’s shade', () => {
		const one = spec(['101X+: Alarm, lower', '101X+: Alarm, upper', '101X+: Abort, lower', '101X+: Abort, upper']);
		const many = Array.from({ length: 48 }, (_, k) => one.series.slice(1).map((s) => ({ ...s, name: s.name.replace('101X+', `${k}X+`) }))).flat();
		const { zones } = limitZones(many);
		expect(zoneCount(zones)).toBe(48);
		expect(zoneCount(limitZones(one.series).zones)).toBe(1);
		for (const kind of ['warning', 'over', 'under'] as const) {
			expect(stackedAlpha(kind, 1)).toBeCloseTo(ZONE_ALPHA[kind], 12);
			const laid = 1 - (1 - stackedAlpha(kind, 48)) ** 48;
			expect(laid).toBeCloseTo(ZONE_ALPHA[kind], 12);
			expect(stackedAlpha(kind, 48)).toBeLessThan(ZONE_ALPHA[kind] / 10);
		}
	});
});
