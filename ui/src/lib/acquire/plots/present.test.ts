import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { Series, SpectrumView, View } from '$lib/protocol/types';
import { DASH_STYLES } from '$lib/viz/roles';
import { RUN_REFERENCE } from '$lib/viz/runLook';
import { axisRange, bandOf, cropWindow, envelopeOf, isShown, overlay, present, traceList, traceOverrides, withoutFamilies, withScales } from './present';
import { readDisplay, saveDisplay } from './display';
import { defaultAxis, newPlotSpec, type PlotType } from './types';

const RESPONSE: PlotType = { id: 'response', words: 'Response Spectra', help: '', group: 'frequency', channels: true, time: false };
const TIME: PlotType = { id: 'time', words: 'Time History', help: '', group: 'time', channels: true, time: true };

const s = (name: string, x: number[], y: number[], role: Series['role'] = 'measured'): Series => ({ name, role, x: Float64Array.from(x), y: Float64Array.from(y) });
const psd = (title: string, series: Series[]): SpectrumView => ({ view: 'spectrum', title, x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' }, series, link: 'frequency' });
const wave = (title: string, series: Series[]): SpectrumView => ({ view: 'spectrum', title, x: { label: 'Time', unit: 's', scale: 'linear' }, y: { label: 'Amplitude', unit: 'g', scale: 'linear' }, series });

describe('scales and families', () => {
	it('keeps the service scale on auto and replaces it otherwise', () => {
		const v = psd('C', [s('Control', [1], [1])]);
		expect(withScales(v, { x: defaultAxis(), y: defaultAxis() })).toBe(v);
		const lin = withScales(v, { x: defaultAxis(), y: { ...defaultAxis(), scale: 'linear' } });
		expect(lin.y.scale).toBe('linear');
		expect(lin.x.scale).toBe('log');
	});

	it('leaves out the families switched off', () => {
		const v = psd('C', [s('Control', [1], [1]), s('Abort high', [1], [2], 'abort'), s('Alarm high', [1], [2], 'tolerance')]);
		expect(withoutFamilies(v, ['abort']).series.map((x) => x.name)).toEqual(['Control', 'Alarm high']);
		expect(withoutFamilies(v, [])).toBe(v);
	});
});

describe('time plots', () => {
	it('crops to the last seconds of the newest sample', () => {
		const v = wave('Ch', [s('Channel 1', [0, 0.25, 0.5, 0.75, 1], [1, 2, 3, 4, 5])]);
		const cropped = cropWindow(v, 0.5);
		expect(Array.from(cropped.series[0].x)).toEqual([0.5, 0.75, 1]);
		expect(Array.from(cropped.series[0].y)).toEqual([3, 4, 5]);
		expect(cropWindow(v, null)).toBe(v);
	});

	it('draws an envelope as each interval\'s smallest and largest sample', () => {
		const x = Array.from({ length: 8 }, (_, i) => i);
		const env = envelopeOf(s('Ch', x, [1, -1, 2, -2, 3, -3, 4, -4]), 2);
		expect(Array.from(env.y)).toEqual([2, 4]);
		expect(Array.from(env.y_min!)).toEqual([-2, -4]);
		expect(Array.from(env.x)).toEqual([1.75, 5.25]);
	});

	it('keeps a short series as it is, each sample its own minimum', () => {
		const env = envelopeOf(s('Ch', [0, 1], [3, 4]), 10);
		expect(Array.from(env.y)).toEqual([3, 4]);
		expect(Array.from(env.y_min!)).toEqual([3, 4]);
	});

	it('uses a decimated series\' own minimum', () => {
		const series = { ...s('Ch', [0, 1, 2, 3], [1, 1, 1, 1]), y_min: Float64Array.from([-1, -5, -1, -1]) };
		expect(Array.from(envelopeOf(series, 2).y_min!)).toEqual([-5, -1]);
	});
});

describe('several channels on one pane', () => {
	it('tells apart a name two views use by the view\'s title', () => {
		const a = psd('Channel 1', [s('Response', [1], [1]), s('Limit', [1], [2], 'limit')]);
		const b = psd('Channel 2', [s('Channel 2', [1], [3]), s('Limit', [1], [4], 'limit')]);
		const v = overlay([a, b], 'Responses');
		expect(v.title).toBe('Responses');
		expect(v.series.map((x) => x.name)).toEqual(['Response', 'Limit, Channel 1', 'Channel 2', 'Limit, Channel 2']);
	});

	it('tells them apart by channel when the channels are known', () => {
		const a = psd('Channel 1: Accel', [s('Response', [1], [1]), s('Limit', [1], [2], 'limit')]);
		const b = psd('Channel 4: Monitor', [s('Response', [1], [3])]);
		expect(overlay([a, b], 'Responses', [1, 4]).series.map((x) => x.name)).toEqual(['Response, channel 1', 'Limit', 'Response, channel 4']);
	});

	it('keeps a follower on its own measurement', () => {
		const a = psd('A', [s('M', [1], [1])]);
		const b = psd('B', [s('N', [1], [1]), { ...s('Fit', [1], [1]), follows: 0 }]);
		expect(overlay([a, b], 'T').series[2].follows).toBe(1);
	});
});

describe('the band and axis ranges', () => {
	it('reads the band from the reference, or the specification lines', () => {
		expect(bandOf([psd('C', [s('Control', [5, 3000], [1, 1]), s('Reference', [20, 2000], [1, 1], 'reference')])])).toEqual([20, 2000]);
		expect(bandOf([psd('C', [s('Limit', [50, 500], [1, 1], 'limit')])])).toEqual([50, 500]);
		expect(bandOf([psd('C', [s('Control', [5, 3000], [1, 1])])])).toBeNull();
	});

	it('reads a stepped reference to its outer bin edges', () => {
		const ref: Series = { ...s('Reference', [25, 35], [1, 1], 'reference'), shape: 'steps', edges: Float64Array.from([20, 30, 40]) };
		expect(bandOf([psd('C', [ref])])).toEqual([20, 40]);
	});

	it('holds a range only when it is whole and fits the scale', () => {
		const fixed = { ...defaultAxis(), range: 'fixed' as const, min: 0, max: 10 };
		expect(axisRange(fixed, false)).toEqual([0, 10]);
		expect(axisRange(fixed, true)).toBeNull();
		expect(axisRange({ ...fixed, max: null }, false)).toBeNull();
		expect(axisRange({ ...fixed, range: 'held' }, false)).toEqual([0, 10]);
		expect(axisRange({ ...fixed, range: 'auto' }, false)).toBeNull();
		expect(axisRange({ ...fixed, range: 'band' }, true, [20, 2000])).toEqual([20, 2000]);
	});
});

describe('trace looks', () => {
	it('applies the person\'s choices by name', () => {
		const v = psd('C', [s('Control', [1], [1]), s('Reference', [1], [1], 'reference')]);
		const o = traceOverrides(v, { Reference: { visible: false, width: 2.5, dash: 'dotted', color: '#e69f00' } });
		expect(o[0]).toBeUndefined();
		expect(o[1]).toEqual({ visible: false, width: 2.5, dash: DASH_STYLES.dotted.dash, dashName: 'dotted', color: '#e69f00', marker: null });
		expect(o[1]?.dash?.length).toBeGreaterThan(0);
		expect(isShown(o, 0)).toBe(true);
		expect(isShown(o, 1)).toBe(false);
	});

	it('gives the second and later measurements on a pane a marker each, unless one is chosen', () => {
		const v = psd('C', [s('A', [1], [1]), s('B', [1], [1]), s('Ref', [1], [1], 'reference'), s('C', [1], [1])]);
		expect(traceOverrides(v, {}).map((o) => o?.marker ?? null)).toEqual([null, 'circle', null, 'square']);
		expect(traceOverrides(v, { B: { visible: true, width: null, dash: null, color: null, marker: 'none' } })[1]?.marker).toBeNull();
		expect(traceOverrides(psd('C', [s('A', [1], [1])]), {})).toEqual([undefined]);
	});

	it('marks each target after the first as its measurement is marked, and names each line by its channel', () => {
		const at = (channel: number) => ({ ...wave(`Pulse ${channel}`, [s('Target', [0], [1], 'reference'), s('Measured', [0], [1])]), channel });
		const v = overlay([at(1), at(2), at(10)], 'Pulse: all inputs');
		expect(v.series.map((x) => x.name)).toEqual(['Target, channel 1', 'Measured, channel 1', 'Target, channel 2', 'Measured, channel 2', 'Target, channel 10', 'Measured, channel 10']);
		expect(traceOverrides(v, {}).map((o) => o?.marker ?? null)).toEqual([null, null, 'circle', 'circle', 'square', 'square']);
	});
});

describe('a panel presented', () => {
	const channels: View[] = [
		psd('Channel 1', [s('Channel 1', [10, 100], [1, 2]), s('Limit', [10, 100], [3, 3], 'limit')]),
		psd('Channel 2', [s('Channel 2', [10, 100], [2, 1])]),
		{ view: 'reading', title: 'Run', rows: [] }
	];

	it('draws one pane per channel, or all on one', () => {
		const spec = newPlotSpec(RESPONSE, [1, 2]);
		const split = present(channels, spec, RESPONSE);
		expect(split.panes.map((p) => p.view.title)).toEqual(['Channel 1', 'Channel 2']);
		expect(split.layout).toBe('grid');
		expect(split.overlaid).toBe(false);
		expect(split.readings.length).toBe(1);
		const one = present(channels, { ...spec, arrange: 'overlay' }, RESPONSE);
		expect(one.panes.length).toBe(1);
		expect(one.panes[0].view.title).toBe('Response Spectra');
		expect(traceList(one).map((t) => t.name)).toEqual(['Channel 1', 'Limit', 'Channel 2']);
	});

	it('keys and names split panes by channel, when there is a channel for every view', () => {
		const spec = newPlotSpec(RESPONSE, [3, 7]);
		const untitled = [psd('', [s('A', [1], [1])]), psd('Channel 7', [s('B', [1], [1])])];
		const p = present(untitled, spec, RESPONSE, { channels: [3, 7] });
		expect(p.panes.map((x) => [x.key, x.view.title])).toEqual([
			['channel 3', 'Channel 3'],
			['channel 7', 'Channel 7']
		]);
		expect(present(untitled, spec, RESPONSE, { channels: [3] }).panes.map((x) => x.key)).toEqual(['0:', '1:Channel 7']);
	});

	it('ranges a pane drawn against run time anew as the run grows, and keeps the range of one against frequency', () => {
		const dwell = [wave('Control 1', [s('Measured', [0, 0.4], [1, 2])])];
		expect(present(dwell, newPlotSpec(RESPONSE, 'all'), RESPONSE).panes[0].growsX).toBe(true);
		expect(present([psd('Control 1', [s('Measured', [20, 40], [1, 2])])], newPlotSpec(RESPONSE, 'all'), RESPONSE).panes[0].growsX).toBe(false);
		const body = readFileSync(resolve(process.cwd(), 'src/lib/acquire/plots/PlotBody.svelte'), 'utf8');
		expect(body).toContain('followX={p.growsX}');
	});

	it('stacks a time plot\'s channels as lanes when asked, and overlays them by default', () => {
		const views = [wave('Ch 1', [s('Channel 1', [0, 1], [0, 1])]), wave('Ch 2', [s('Channel 2', [0, 1], [1, 0])])];
		const spec = newPlotSpec(TIME, 'all');
		expect(present(views, spec, TIME).panes.length).toBe(1);
		const lanes = present(views, { ...spec, display: { ...spec.display, lanes: 'split' } }, TIME);
		expect(lanes.panes.length).toBe(2);
		expect(lanes.layout).toBe('lanes');
	});

	it('draws the parts of a plot that takes no channels one pane each, never overlaid', () => {
		const PULSE: PlotType = { id: 'pulse', words: 'Pulse', help: '', group: 'time', channels: false, time: true };
		const views = [wave('Pulse', [s('Measured', [0, 1], [0, 1])]), { ...wave('Drive', [s('Drive', [0, 1], [1, 0], 'drive')]), y: { label: 'Drive', unit: 'V', scale: 'linear' as const } }];
		const spec = newPlotSpec(PULSE);
		expect(spec.display.lanes).toBe('overlay');
		const p = present(views, spec, PULSE);
		expect([p.overlaid, p.panes.map((x) => x.view.title)]).toEqual([false, ['Pulse', 'Drive']]);
		// the same views on a plot that takes channels are overlaid, as before
		expect(present(views, newPlotSpec(TIME, 'all'), TIME).overlaid).toBe(true);
	});

	it('holds x to the band on a frequency plot', () => {
		const spec = newPlotSpec(RESPONSE, [1]);
		spec.display.x = { ...spec.display.x, range: 'band' };
		const p = present([psd('C', [s('Control', [5, 3000], [1, 1])])], spec, RESPONSE, { band: [20, 2000] });
		expect(p.panes[0].xFixed).toEqual([20, 2000]);
	});
});

describe('a run plot in the report look', () => {
	const limits = (lo: number, hi: number, role: Series['role'], name: string) => [s(`${name} high`, [10, 100], [hi, hi], role), s(`${name} low`, [10, 100], [lo, lo], role)];
	const control = psd('Channel 1', [s('Channel 1', [10, 100], [1, 1.2]), s('Reference', [10, 100], [1, 1], 'reference'), ...limits(0.5, 2, 'tolerance', 'Alarm'), ...limits(0.25, 4, 'abort', 'Abort')]);

	it('shades the limits as zones and names them as lines, and draws the reference thin and gray', () => {
		const p = present([control], newPlotSpec(RESPONSE, [1]), RESPONSE);
		const pane = p.panes[0];
		expect(pane.view.series.map((x) => x.name)).toEqual(['Channel 1', 'Reference', 'Alarm high', 'Alarm low', 'Abort high', 'Abort low']);
		expect(pane.view.bands?.map((b) => b.kind).sort()).toEqual(['over', 'under', 'warning', 'warning']);
		expect(pane.styles[1]).toMatchObject({ colorVar: RUN_REFERENCE.colorVar, width: RUN_REFERENCE.width });
		expect(pane.styles.map((st) => st?.dashName)).toEqual(['solid', 'thin solid', 'dashed', 'dashed', 'dotted', 'dotted']);
	});

	it('leaves out the zones of the limits a person hid', () => {
		const spec = newPlotSpec(RESPONSE, [1]);
		const p = present([control], { ...spec, display: { ...spec.display, hidden: ['abort'] } }, RESPONSE);
		expect(p.panes[0].view.bands?.map((b) => b.kind)).toEqual(['warning', 'warning']);
	});
});

describe('a run plot on octave bands', () => {
	const lines = Float64Array.from([10, 12, 14, 16]);
	const edges = Float64Array.from([9, 11, 13, 15, 17]);
	const sixth = { per_octave: 6, x: Float64Array.from([10.6, 14.2]), edges: Float64Array.from([8.9, 12.6, 17.8]) };
	const third = { per_octave: 3, x: Float64Array.from([12.6]), edges: Float64Array.from([8.9, 17.8]) };
	const octave = { default: 6, widths: [third, sixth] };
	const stepped = (name: string, role: Series['role'], v: number): Series => ({ name, role, x: lines, y: lines.map(() => v), shape: 'steps', edges, octave: [Float64Array.from([v]), Float64Array.from([v, v])] });
	const view = (): SpectrumView => ({ ...psd('Control', [stepped('Control', 'measured', 1), stepped('Reference', 'reference', 1), stepped('Abort high', 'abort', 4), stepped('Abort low', 'abort', 0.25)]), octave });

	it('draws the lines until Bands is picked, and offers the choice only where the service sent bands', () => {
		const spec = newPlotSpec(RESPONSE);
		const p = present([view()], spec, RESPONSE).panes[0];
		expect(p.bandable).toBe(true);
		expect(p.view.series[0].x).toBe(lines);
		expect(p.styles.some((st) => st?.alpha !== undefined)).toBe(false);
		const plain = { ...view(), octave: undefined };
		expect(present([plain], spec, RESPONSE).panes[0].bandable).toBe(false);
	});

	it('on Bands, draws the densities on the bands, the zones from the banded limits and the lines translucent behind', () => {
		const spec = newPlotSpec(RESPONSE);
		spec.display.spacing = 'bands';
		const p = present([view()], spec, RESPONSE).panes[0];
		expect(p.view.series.map((s) => s.name)).toEqual(['Control', 'Reference', 'Abort high', 'Abort low', 'Control (lines)']);
		expect(p.view.series[0].edges).toBe(sixth.edges);
		expect(p.view.bands?.find((z) => z.kind === 'over')?.x).toEqual([8.9, 12.6, 12.6, 17.8]);
		expect(p.styles[4]).toMatchObject({ alpha: 0.35, dash: [] });
		expect(p.styles[0]?.alpha).toBeUndefined();
	});

	it('offers the widths the service sent, opens on its default, and draws the width chosen', () => {
		const spec = newPlotSpec(RESPONSE);
		spec.display.spacing = 'bands';
		const opened = present([view()], spec, RESPONSE).panes[0];
		expect([opened.bandWidths, opened.bandWidth]).toEqual([[3, 6], 6]);
		spec.display.perOctave = 3;
		const chosen = present([view()], spec, RESPONSE).panes[0];
		expect(chosen.bandWidth).toBe(3);
		expect(chosen.view.series[0].edges).toBe(third.edges);
		// a width this view was not sent on draws the view's own
		spec.display.perOctave = 24;
		expect(present([view()], spec, RESPONSE).panes[0].view.series[0].edges).toBe(sixth.edges);
	});

	it('keeps the width chosen with the plot, and drops one that is not a width', () => {
		const spec = newPlotSpec(RESPONSE);
		expect(spec.display.perOctave).toBeNull();
		const kept = (perOctave: unknown) => readDisplay({ ...saveDisplay(spec.display), perOctave }).perOctave;
		expect(kept(12)).toBe(12);
		expect(readDisplay(saveDisplay({ ...spec.display, perOctave: 3 })).perOctave).toBe(3);
		for (const bad of [0, 49, 2.5, '6', null]) expect(kept(bad)).toBeNull();
	});
});
