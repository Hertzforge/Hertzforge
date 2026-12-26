/**
 * Every plot's toolbar has the same controls in the same order: the scale of each axis as Lin and
 * Log, View All, and Copy Image last. The three-dimensional panes draw nothing here (no page, no
 * WebGL), but their toolbars are page elements and are rendered as the others are.
 */
import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';
import BarsPane from './BarsPane.svelte';
import CoherenceMapPane from './CoherenceMapPane.svelte';
import MacBarsPane from './MacBarsPane.svelte';
import MatrixGrid from './MatrixGrid.svelte';
import MatrixPane from './MatrixPane.svelte';
import ScatterPane from './ScatterPane.svelte';
import SpectrumPane from './SpectrumPane.svelte';
import WaterfallPane from './WaterfallPane.svelte';

// the three-dimensional panes stop their drawing loop as they close, which needs its name to exist
vi.stubGlobal('cancelAnimationFrame', () => {});

/** The controls a plot draws, in order, each by its place in the shared order. */
const ORDER = ['x-linear', 'x-log', 'y-linear', 'z-linear', 'view-all', 'copy-image'];
function controls(component: unknown, props: Record<string, unknown>): string[] {
	const body = render(component as never, { props } as never).body;
	return [...body.matchAll(/data-testid="([a-z0-9-]+)"/g)].flatMap(([, id]) => ORDER.filter((o) => id.endsWith(o)));
}
const x = { label: 'Frequency', unit: 'Hz', scale: 'log' };
const y = { label: 'ASD', unit: 'g²/Hz', scale: 'log' };
const matrix = { title: 'MAC', rows: { label: 'Mode', ticks: ['1'] }, columns: { label: 'Mode', ticks: ['1'] }, values: new Float32Array([1]), value_label: 'MAC', value_range: [0, 1] };
const scatter = { view: 'scatter', title: 'Test Against Field', x: { label: 'Field', unit: 'Pa', scale: 'log' }, y: { label: 'Test', unit: 'Pa', scale: 'log' }, x_values: new Float64Array([1, 2]), y_values: new Float64Array([2, 1]), ids: new Uint32Array([1, 2]), point: 'Element', reads: { label: 'Test over field', unit: 'dB', values: new Float32Array(2) }, lines: [] };
// the matrix has not been measured here, so it reads as zoomed and offers View All
const PLOTS: [string, unknown, Record<string, unknown>, string[]][] = [
	['spectrum', SpectrumPane, { scaleToggle: true, view: { view: 'spectrum', title: 'PSD', x, y, x_values: new Float32Array([1, 2]), series: [{ label: '1X+', role: 'measured', y: new Float32Array([1, 2]) }] } }, ['x-linear', 'x-log', 'y-linear', 'copy-image']],
	['waterfall', WaterfallPane, { view: { view: 'waterfall', title: 'PSDs', x, z: y, records: ['1X+'], offsets: new Uint32Array([0, 2]), x_values: new Float32Array([1, 2]), z_values: new Float32Array([1, 2]), x_range: [1, 2] } }, ['x-linear', 'x-log', 'z-linear', 'view-all', 'copy-image']],
	['matrix', MatrixPane, { view: { view: 'matrix', ...matrix } }, ['view-all', 'copy-image']],
	['MAC bars', MacBarsPane, { view: { view: 'matrix', ...matrix } }, ['view-all', 'copy-image']],
	['bars', BarsPane, { view: { view: 'bars', title: 'RMS Error', value: { label: 'Error', unit: 'dB' }, labels: ['1X+'], values: [1], states: [null] } }, ['copy-image']],
	['scatter', ScatterPane, { view: scatter }, ['x-linear', 'x-log', 'copy-image']],
	['matrix grid', MatrixGrid, { labels: ['1X+'], sdm: null, spectra: null }, ['copy-image']]
];

describe.each(PLOTS)('the %s toolbar', (_name, component, props, expected) => {
	it('has the shared controls in the shared order', () => {
		expect(controls(component, props)).toEqual(expected);
	});
});

it('a coherence map scales its frequency with the same words', () => {
	const map = { view: 'coherence_map', title: 'Coherence', x, value: { label: 'Coherence', unit: null }, rows: { label: 'Channel', ticks: ['1X+'] }, x_values: new Float32Array([1, 2]), edges: new Float32Array([0.5, 1.5, 2.5]), values: new Float32Array([1, 1]) };
	expect(controls(CoherenceMapPane, { view: map })).toEqual(['x-linear', 'x-log', 'copy-image']);
});

it('a scatter names its one choice for both axes, and a picture of it has no toolbar', () => {
	const drawn = render(ScatterPane as never, { props: { view: scatter } } as never).body;
	expect(drawn).toContain('aria-label="Both axes scale"');
	expect(drawn).toContain('title="Linear axes"');
	expect(drawn).toMatch(/class="plot-tools"/);
	expect(controls(ScatterPane, { view: scatter, controls: false })).toEqual([]);
});
