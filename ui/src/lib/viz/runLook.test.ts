import { describe, expect, it } from 'vitest';
import type { Series, SpectrumView } from '$lib/protocol/types';
import { decodeFrame } from '$lib/protocol/codec';
import type { SeriesOverride } from './paneOptions';
import { seriesLooks } from './roles';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { growsWithRun, limitKey, limitLook, limitZones, levelLook, SPEC_LEVEL, LIMIT_LOOKS, marksApart, overRunLook, RUN_MEASURED, RUN_REFERENCE, runLook, SHARE_LOOKS, shareRange, stackedAlpha, ZONE_ALPHA, zoneCount } from './runLook';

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

	it('shades the side the service says a limit is on, whatever its name, and nothing by a band that is no limit', () => {
		// the frame the analysis service's kurtosis by frame and sweep rate are pinned by
		const { result } = decodeFrame(readFileSync(resolve('../schema/golden/response_spectrum_limits.bin'))) as unknown as { result: { views: SpectrumView[] } };
		const [kurtosis, sweep] = result.views;
		expect(limitZones(kurtosis.series).zones).toEqual([
			{ kind: 'warning', x: [0.5, 3.5], lower: [3.5, 3.5], upper: null },
			{ kind: 'warning', x: [0.5, 3.5], lower: null, upper: [2.5, 2.5] }
		]);
		expect(sweep.series.map((s) => s.name).filter((n) => n.endsWith('upper') || n.endsWith('lower'))).toHaveLength(2);
		expect(limitZones(sweep.series)).toEqual({ zones: [], limits: [] });
		// with nothing shaded the plot keeps its own lines, the band's among them
		expect(limitLook(sweep).view).toBe(sweep);
	});

	it('colors an abort line by the side it is said to be on', () => {
		const line = (limit_side?: Series['limit_side']) => seriesLooks([{ ...stepped('stop, below', 'abort', 1), limit_side }])[0].colorVar;
		expect([line('lower'), line('upper'), line('none'), line()]).toEqual(['--series-abort-low', '--series-abort', '--series-abort', '--series-abort-low']);
	});

	it('leaves the limits as lines on a plot of several channels, whose names are told apart', () => {
		const series = control().series.map((s) => ({ ...s, name: `${s.name}, channel 3` }));
		expect(limitZones(series).zones).toEqual([]);
	});

	it('keeps every line, the alarm dashed and the abort dotted, the measured and reference solid, the reference thin and gray, the measurement bold in teal with a gap around it, and moves a follower with its line', () => {
		const follower: Series = { ...stepped('Control (held)', 'measured', 1.1), follows: 0 };
		const { view, styles } = runLook(control([follower]));
		expect(view.series.map((s) => s.name)).toEqual(['Control', 'Reference', 'Alarm high', 'Alarm low', 'Abort high', 'Abort low', 'Control (held)']);
		expect(view.series[6].follows).toBe(0);
		expect(view.bands).toHaveLength(4);
		expect(styles[1]).toBe(RUN_REFERENCE);
		expect(styles[0]).toBe(RUN_MEASURED);
		expect([0, 1, 6].every((i) => styles[i]?.dash?.length === 0)).toBe(true);
		expect(styles.slice(2, 6).map((s) => s?.dashName)).toEqual(['dashed', 'dashed', 'dotted', 'dotted']);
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
		expect(view.series.map((s) => s.name)).toEqual(['101X+/101X+', 'Alarm, lower', 'Alarm, upper', 'Abort, lower', 'Abort, upper']);
		expect(view.bands?.map((z) => z.kind).sort()).toEqual(['over', 'under', 'warning', 'warning']);
		expect(styles).toEqual([RUN_MEASURED, LIMIT_LOOKS.tolerance, LIMIT_LOOKS.tolerance, LIMIT_LOOKS.abort, LIMIT_LOOKS.abort]);
	});

	it('draws and names the alarm limits of a specification that has no abort', () => {
		const all = spec(['Alarm, lower', 'Alarm, upper', 'Abort, lower', 'Abort, upper']);
		const { view, styles } = limitLook({ ...all, series: all.series.slice(0, 3) });
		expect(view.series.map((s) => s.name)).toEqual(['101X+/101X+', 'Alarm, lower', 'Alarm, upper']);
		expect(styles.map((s) => s?.dashName)).toEqual(['solid', 'dashed', 'dashed']);
	});

	it('marks each of several measured curves after the first, so none is told by its color alone', () => {
		const line = (name: string): Series => ({ name, role: 'measured', x: lines, y: lines });
		const looked = marksApart({ view: { ...control(), series: ['A', 'B', 'C'].map(line) }, styles: [] as (SeriesOverride | undefined)[] });
		expect(looked.styles.map((s) => s?.marker)).toEqual([undefined, 'circle', 'square']);
		// a level drawn as steps is a curve like another; one sent with a pattern has its own cue
		const steps = marksApart({ view: { ...control(), series: [stepped('A', 'measured', 1), stepped('B', 'measured', 2), { ...stepped('C', 'measured', 3), dash: [2, 3], dash_name: 'dotted' }] }, styles: [] as (SeriesOverride | undefined)[] });
		expect(steps.styles.map((s) => s?.marker)).toEqual([undefined, 'circle', undefined]);
	});

	it('leaves a limit sent with its own pattern beside the zones the view brings', () => {
		const bands: SpectrumView['bands'] = [{ kind: 'over', x: [10, 14], lower: [4, 4], upper: null }];
		const line: Series = { ...stepped('Abort, upper', 'abort', 4), dash: [2, 3], dash_name: 'dotted' };
		const sent: SpectrumView = { ...control(), series: [stepped('Level', 'reference', 1), line], bands };
		const { view, styles } = limitLook(sent);
		expect(view.series).toEqual(sent.series);
		expect(styles).toEqual([RUN_REFERENCE, undefined]);
	});

	it('leaves a plot with no limits as it was sent', () => {
		const plain: SpectrumView = { ...spec(['a', 'b', 'c', 'd']), series: [stepped('101X+/101X+', 'measured', 1)] };
		expect(limitLook(plain)).toEqual({ view: plain, styles: [] });
	});

	it('shades each record’s own limits on a plot of several records', () => {
		const one = spec(['101X+: Alarm, lower', '101X+: Alarm, upper', '101X+: Abort, lower', '101X+: Abort, upper']);
		const other = one.series.map((s) => ({ ...s, name: s.name.replace('101X+', '102X+'), y: s.y.map((y) => y * 10) }));
		const { view, styles } = limitLook({ ...one, series: [...one.series, ...other] });
		expect(view.series.filter((s) => s.role === 'measured').map((s) => s.name)).toEqual(['101X+/101X+', '102X+/101X+']);
		// the limits of the two are named together, one line of the legend a kind
		expect([...new Set(styles.map((s) => s?.crowd))]).toEqual([undefined, 'Alarm limits', 'Abort limits']);
		const own = styles.filter((_, i) => view.series[i].role === 'measured');
		// two records are not both the run's teal: each keeps its own color, drawn solid
		expect(own.every((s) => s !== RUN_MEASURED && s?.colorVar === undefined && s?.dash?.length === 0)).toBe(true);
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

describe('the error spread in the run look', () => {
	// the names and roles the control service sends the spread under (display.rs, spread_view)
	const spread: SpectrumView = {
		view: 'spectrum',
		title: 'Error Spread, on the Bands Judged',
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		y: { label: 'Control error', unit: 'dB', scale: 'linear' },
		series: [
			stepped('Lowest control', 'other', -2),
			stepped('Median', 'measured', 0),
			stepped('Highest control', 'other', 3),
			stepped('Alarm high', 'tolerance', 1),
			stepped('Alarm low', 'tolerance', -1),
			stepped('Abort high', 'abort', 2),
			stepped('Abort low', 'abort', -2)
		],
		regions: [{ x0: 9, x1: 15, kind: 'over' }]
	};

	it('shades its alarm and abort lines as the matrix grid does, keeps every line, and keeps its past-abort marks', () => {
		const { view } = runLook(spread);
		expect(view.series.map((s) => s.name)).toEqual(spread.series.map((s) => s.name));
		expect(view.bands?.map((z) => z.kind).sort()).toEqual(['over', 'under', 'warning', 'warning']);
		const warm = view.bands!.filter((z) => z.kind === 'warning');
		expect(warm.map((z) => [z.lower?.[0], z.upper?.[0]]).sort()).toEqual([
			[-2, -1],
			[1, 2]
		]);
		expect(view.bands!.find((z) => z.kind === 'over')!.x).toEqual([9, 11, 11, 13, 13, 15]);
		expect(view.regions).toEqual(spread.regions);
	});
});

describe('the outside-tolerance history in the run look', () => {
	// the names and roles the control service sends the history under (adapter.rs, OutOfTolerance)
	const times = Float64Array.from([1, 2, 3]);
	const at = (name: string, role: Series['role'], v: number): Series => ({ name, role, x: times, y: times.map(() => v) });
	const history: SpectrumView = {
		view: 'spectrum',
		title: 'Outside Tolerance',
		x: { label: 'Run time', unit: 's', scale: 'linear' },
		y: { label: 'Share outside', unit: '%', scale: 'linear' },
		series: [
			at('Outside alarm, all controls', 'measured', 5),
			at('Outside abort, all controls', 'reference', 1),
			at('Outside abort, worst control', 'other', 3),
			at('Abort trips, upper', 'abort', 10)
		]
	};

	it('shades above the level the abort trips at, as above a high abort line, and keeps the three shares and that level as lines', () => {
		const { view } = runLook(history);
		expect(view.series.map((s) => s.name)).toEqual(history.series.map((s) => s.name));
		expect(view.bands).toHaveLength(1);
		const [zone] = view.bands!;
		expect(zone.kind).toBe('over');
		expect(zone.x).toEqual([1, 2, 3]);
		expect(zone.lower).toEqual([10, 10, 10]);
		expect(zone.upper).toBeNull();
	});

	it('tells the share outside alarm, which stops nothing, from the two outside abort', () => {
		const [alarm, all, worst] = runLook(history).view.series.map((s) => SHARE_LOOKS[s.role as keyof typeof SHARE_LOOKS]);
		expect(alarm.colorVar).not.toBe(worst.colorVar);
		expect(all.colorVar).toBe(worst.colorVar);
		expect(all.dash).not.toEqual(worst.dash);
	});

	it('keeps the level the abort trips at in view, from zero, however small the shares are', () => {
		const [low, high] = shareRange(history);
		expect(low).toBe(0);
		expect(high).toBeGreaterThan(10);
		expect(high).toBeLessThan(20);
		// shares past the trip level are in view too, and nothing past 100 %
		expect(shareRange({ series: [at('Outside alarm, all controls', 'measured', 42), history.series[3]] })[1]).toBeGreaterThan(42);
		expect(shareRange({ series: [at('Abort trips, upper', 'abort', 100)] })).toEqual([0, 100]);
		expect(shareRange({ series: [at('Outside alarm, all controls', 'measured', NaN)] })).toEqual([0, 1]);
	});

	it('has an axis that grows with the run, where a spectrum keeps its own', () => {
		expect(growsWithRun(runLook(history).view)).toBe(true);
		expect(growsWithRun(control())).toBe(false);
	});
});

describe('the key of the limits on a run plot', () => {
	const entry = (role: string, styleWords: string, shown = true) => ({ series: { role }, styleWords, shown });
	it('names each limit once, in words, with its line, and only those drawn', () => {
		const lines = [entry('measured', 'solid'), entry('tolerance', 'dashed'), entry('tolerance', 'dashed'), entry('abort', 'dotted'), entry('abort', 'dotted'), entry('limit', 'dash-dot-dot')];
		expect(limitKey(lines as never).map((k) => `${k.words}, ${k.entry.styleWords}`)).toEqual(['Alarm limits, dashed', 'Abort limits, dotted']);
		expect(limitKey([entry('abort', 'dotted', false)] as never)).toEqual([]);
	});
	it('stands on a run plot whose legend is folded or switched off', () => {
		const pane = readFileSync(resolve('src/lib/viz/SpectrumPane.svelte'), 'utf8');
		expect(pane).toMatch(/legendFolds && !legendOpen\}\s*\{@render limitsNamed/);
		expect(pane).toMatch(/legend === 'off' && keyLimits/);
		expect(readFileSync(resolve('src/lib/acquire/plots/PlotBody.svelte'), 'utf8')).toMatch(/<SpectrumPane[\s\S]*?\bkeyLimits\b/);
	});
});

it('draws the level of a specification alone as the dark line of its plot, and under a measurement as the reference it is', () => {
	const line = (role: string) => ({ role, name: role, x: [1, 2], y: [1, 1] }) as never;
	const of = (...roles: string[]) => ({ view: { series: roles.map(line) } as never, styles: roles.map((r) => (r === 'reference' ? RUN_REFERENCE : undefined)) });
	expect(levelLook(of('reference', 'tolerance', 'abort')).styles[0]).toBe(SPEC_LEVEL);
	expect(levelLook(of('reference', 'measured')).styles[0]).toBe(RUN_REFERENCE);
});
