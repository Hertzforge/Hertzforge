import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { SpectrumView } from '$lib/protocol/types';
import { askMatrix } from './askMatrix';
import SpecMatrix from './SpecMatrix.svelte';
import { bandAverage, bandOf, cellValues, columnsSaid, columnsFrom, frequencyTicks, largeView, levelRange, levelScales, levelTicks, matrixLayout, quantityAt, readMatrix, shortName, step, stepOf, wrapped, type SpecMatrix as Matrix } from './specMatrix';

const X = [20, 100, 500, 2000];
/** Two flat plots of an n by n matrix as the service sends them: levels k + 1, coherence 0.25, and channel b ahead of channel a by 100 (b - a) degrees. */
function plots(n: number): [SpectrumView, SpectrumView] {
	const names = Array.from({ length: n }, (_, k) => `${101 + k}Z+`);
	const plot = (y: { label: string; unit: string; scale: string }, value: (a: number, b: number) => number) =>
		({ view: 'spectrum', title: 'M', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y, series: names.flatMap((row, a) => names.map((column, b) => ({ name: `${row}/${column}`, role: 'measured', x: X, y: X.map(() => value(a, b)) }))) }) as unknown as SpectrumView;
	const turn = (d: number) => ((((d + 180) % 360) + 360) % 360) - 180;
	return [plot({ label: 'PSD', unit: 'g²/Hz', scale: 'log' }, (a, b) => (a === b ? a + 1 : 0.5 * Math.sqrt((a + 1) * (b + 1)))), plot({ label: 'PSD phase', unit: 'deg', scale: 'linear' }, (a, b) => turn(100 * (b - a)))];
}
const matrix = (n: number): Matrix => readMatrix(...plots(n))!;
const page = (n: number, width: number) => render(SpecMatrix as never, { props: { matrix: matrix(n), width } as never }).body.replace(/<!--[^]*?-->/g, '');
const count = (html: string, testid: string) => html.split(`data-testid="${testid}"`).length - 1;

describe('a matrix read from two flat plots', () => {
	it('has each level, the coherence of each pair, and the phase of the column relative to the row', () => {
		const m = matrix(3);
		expect(m.names).toEqual(['101Z+', '102Z+', '103Z+']);
		expect([...cellValues(m, 1, 1)]).toEqual([2, 2, 2, 2]);
		expect(cellValues(m, 0, 2)[0]).toBeCloseTo(0.25);
		// row 2, column 0: the column's channel is 200 degrees behind, which is 160 ahead
		expect(cellValues(m, 2, 0)[0]).toBeCloseTo(160);
		expect(cellValues(m, 1, 0)[0]).toBeCloseTo(-100);
		expect([quantityAt(0, 0), quantityAt(0, 1), quantityAt(1, 0)]).toEqual(['level', 'coherence', 'phase']);
	});

	it('is none where a pair is missing or the records are no pairs', () => {
		const [magnitude, phase] = plots(3);
		expect(readMatrix({ ...magnitude, series: magnitude.series.slice(1) }, phase)).toBeNull();
		expect(readMatrix({ ...magnitude, series: magnitude.series.map((s) => ({ ...s, name: s.name.split('/')[0] })) }, phase)).toBeNull();
	});

	it('reads a pair whose cross term is zero at some lines, which a log axis has left out, as incoherent there', () => {
		const [magnitude, phase] = plots(2);
		const without = (v: SpectrumView, k: number, line: number) => ({ ...v, series: v.series.map((each, i) => (i === k ? { ...each, x: [...each.x].filter((_, l) => l !== line), y: [...each.y].filter((_, l) => l !== line) } : each)) }) as unknown as SpectrumView;
		const m = readMatrix(without(magnitude, 1, 0), phase)!;
		expect([...cellValues(m, 0, 1)].map((v) => Number(v.toFixed(6)))).toEqual([0, 0.25, 0.25, 0.25]);
		// with no phase there either it is not known, and nothing is drawn there
		expect(cellValues(readMatrix(without(magnitude, 1, 2), without(phase, 1, 2))!, 0, 1)[2]).toBeNaN();
	});

	it('says how many columns are before those shown and how many after', () => {
		expect(columnsSaid(0, 12, 24)).toBe('Columns 1 to 12 of 24: 12 more.');
		expect(columnsSaid(4, 12, 24)).toBe('Columns 5 to 16 of 24: 4 before, 8 more.');
		expect(columnsSaid(12, 12, 24)).toBe('Columns 13 to 24 of 24: 12 before.');
	});

	it('leaves the line at zero frequency off a logarithmic axis, and draws the rest', () => {
		const [magnitude, phase] = plots(2);
		const from0 = (v: SpectrumView) => ({ ...v, series: v.series.map((each) => ({ ...each, x: [0, ...X], y: [9, ...each.y] })) }) as unknown as SpectrumView;
		const m = readMatrix(from0(magnitude), from0(phase))!;
		expect([...m.x]).toEqual(X);
		expect([...cellValues(m, 1, 1)]).toEqual([2, 2, 2, 2]);
		expect(render(SpecMatrix as never, { props: { matrix: m, width: 900 } as never }).body).not.toContain('NaN');
	});

	it('averages a coherence over the band by the width of each bin', () => {
		const m = matrix(2);
		m.magnitude[1] = Float64Array.of(0, 0, 0, Math.sqrt(2));
		// the last of four lines holds 1000 to 4000 Hz of the band
		expect(bandAverage(m, 0, 1)).toBeCloseTo(3000 / (4000 - 20 * Math.sqrt(20 / 100)), 2);
		expect([0, 0.19, 0.2, 0.6, 0.99, 1].map(stepOf)).toEqual([0, 0, 1, 3, 4, 4]);
	});

	it('takes a phase past 180 degrees to the edge and in again at the other', () => {
		const { runs, wraps } = wrapped([1, 2, 3], [170, -170, -160]);
		expect(runs).toEqual([[[1, 170], [1.5, 180]], [[1.5, -180], [2, -170], [3, -160]]]);
		expect(wraps).toEqual([{ x: 1.5, up: true }]);
		expect(wrapped([1, 2], [-170, 170]).wraps[0].up).toBe(false);
		expect(wrapped([1, 2, 3], [10, NaN, 20]).runs).toHaveLength(2);
	});

	it('draws no phase on a line where the pair is hardly coherent: there it is noise', () => {
		const m = matrix(2);
		const whole = cellValues(m, 1, 0);
		expect(Array.from(whole).every(Number.isFinite)).toBe(true);
		m.magnitude[2] = Float64Array.from(m.magnitude[2], (v, k) => (k === 1 ? 0.05 : v));
		const cut = cellValues(m, 1, 0);
		expect(cut[1]).toBeNaN();
		expect(cut[0]).toBe(whole[0]);
		// a pair coherent nowhere is still a plot when it is opened, with nothing drawn on it
		m.magnitude[2] = Float64Array.from(X, () => 0.01);
		expect(largeView(m, 1, 0).series.map((s) => [...s.y].some(Number.isFinite))).toEqual([false]);
	});

	it('breaks a phase opened large where it wraps', () => {
		const m = matrix(2);
		m.phase[2] = Float64Array.of(-100, -170, 170, 100);
		expect(largeView(m, 1, 0).series.map((s) => [...s.y])).toEqual([[-100, -170, -180], [180, 170, 100]]);
	});

	it('opens a cell large with what it is of what', () => {
		expect(largeView(matrix(2), 1, 0).title).toBe('Phase of 101Z+ relative to 102Z+');
		expect(largeView(matrix(2), 0, 1).y).toEqual({ label: 'Coherence', unit: null, scale: 'linear' });
		expect(largeView(matrix(2), 0, 0).y.unit).toBe('g²/Hz');
	});
});

/** Two accelerations at 0.01 and 0.04 g²/Hz beside two rotations at 100 and 400 (rad/s²)²/Hz, as a table's reference is sent. */
function twoUnits(): Matrix {
	const names = ['X+', 'Y+', 'RX+', 'RY+'];
	const level = [0.01, 0.04, 100, 400];
	const unit = (a: number, b: number) => (a < 2 && b < 2 ? 'g²/Hz' : a > 1 && b > 1 ? '(rad/s²)²/Hz' : 'g·(rad/s²)/Hz');
	const plot = (label: string, value: (a: number, b: number) => number, of: (a: number, b: number) => string) => ({ view: 'spectrum', title: 'M', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label, unit: null, scale: 'log' }, series: names.flatMap((row, a) => names.map((column, b) => ({ name: `${row}/${column}`, role: 'measured', unit: of(a, b), x: X, y: X.map(() => value(a, b)) }))) }) as unknown as SpectrumView;
	return readMatrix(plot('PSD', (a, b) => (a === b ? level[a] : 0.5 * Math.sqrt(level[a] * level[b])), unit), plot('PSD phase', () => 0, () => 'deg'))!;
}

describe('a matrix whose channels are in several units', () => {
	it('has a scale for each unit, of the levels in it alone', () => {
		expect(levelScales(twoUnits())).toEqual([
			{ unit: 'g²/Hz', range: [0.01, 0.1], names: ['X+', 'Y+'] },
			{ unit: '(rad/s²)²/Hz', range: [100, 1000], names: ['RX+', 'RY+'] }
		]);
		expect(levelScales(matrix(3))).toEqual([{ unit: 'g²/Hz', range: [1, 10], names: ['101Z+', '102Z+', '103Z+'] }]);
		expect(largeView(twoUnits(), 2, 2).y.unit).toBe('(rad/s²)²/Hz');
		expect(cellValues(twoUnits(), 0, 3)[0]).toBeCloseTo(0.25);
	});

	it.each([860, 300])('says each scale in words, and never that all are on one, %i px wide', (width) => {
		const html = render(SpecMatrix as never, { props: { matrix: twoUnits(), width } as never }).body.replace(/<!--[^]*?-->/g, '');
		const said = html.replace(/<[^>]+>/g, '');
		expect(said).toContain('g²/Hz, 0.01 to 0.1: X+, Y+');
		expect(said).toContain('(rad/s²)²/Hz, 100 to 1000: RX+, RY+');
		expect(said).not.toContain('all on one scale');
		expect(html).toContain('aria-label="Level of RX+, in (rad/s²)²/Hz. Open large"');
		// 100 of 100 to 1000 is at the foot of its cell, as 0.01 of 0.01 to 0.1 is
		const curves = [...html.matchAll(/class="curve[^"]*" d="M[\d.]+ ([\d.]+)/g)].map((m) => m[1]);
		expect(curves).toHaveLength(width > 800 ? 16 : 10);
		expect(curves[0]).toBe(curves[width > 800 ? 10 : 5]);
	});

	it('asks for every pair, so that no unit is left out', async () => {
		const asked: unknown[] = [];
		await askMatrix(async (_method, params) => (asked.push(params.prefs), { views: [] }) as never, 'M');
		expect(asked).toEqual(['magnitude', 'phase'].map((component) => ({ flat: true, every_pair: true, component, limits: false })));
	});
});

describe('the grid of a matrix', () => {
	const names = (n: number) => matrix(n).names;
	it('draws curves for 2 and 6 channels and numbers for 12, never wider than the pane', () => {
		expect([2, 6, 12].map((n) => matrixLayout(names(n), 860).curves)).toEqual([true, true, false]);
		for (const n of [2, 6, 12]) for (const width of [620, 860, 1400]) expect(matrixLayout(names(n), width).width).toBeLessThanOrEqual(width);
	});

	it('puts no frequency label over another or past the cell', () => {
		for (const width of [84, 120, 300]) {
			const ticks = frequencyTicks([20, 2000], true, width).map((t) => {
				const size = t.text.length * 7;
				const from = t.anchor === 'start' ? t.at : t.anchor === 'end' ? t.at - size : t.at - size / 2;
				return [from, from + size];
			});
			expect(ticks.length).toBeGreaterThan(0);
			ticks.forEach(([from, to], i) => {
				expect(from).toBeGreaterThanOrEqual(0);
				expect(to).toBeLessThanOrEqual(width);
				if (i) expect(from).toBeGreaterThan(ticks[i - 1][1]);
			});
		}
	});

	it('keeps both ends of a long name', () => {
		expect(shortName('Bracket Upper 101X+', 11)).toBe('Brack…101X+');
		expect(shortName('101X+', 11)).toBe('101X+');
	});

	it('has whole decades on the level axis, as many as fit', () => {
		expect(levelRange(matrix(3))).toEqual([1, 10]);
		expect(levelTicks([1e-6, 1], 62).length).toBeLessThanOrEqual(4);
	});

	it('goes from cell to cell by the arrow keys, and stops at the sides', () => {
		expect(step('ArrowRight', 0, 0, 2)).toEqual({ r: 0, c: 1 });
		expect(step('ArrowRight', 0, 1, 2)).toEqual({ r: 0, c: 1 });
		expect(step('Enter', 0, 0, 2)).toBeNull();
	});
});

describe('the band a coherence is averaged over', () => {
	it('is the whole matrix unless one is typed, and only the lines inside it count', () => {
		const m = matrix(2);
		// coherent at the two low lines alone: every magnitude squared over the levels' product
		m.magnitude[1] = Float64Array.from(m.magnitude[1], (v, k) => (k < 2 ? 2 * v : 0));
		expect(bandAverage(m, 0, 1, [20, 40])).toBeCloseTo(1);
		expect(bandAverage(m, 0, 1, [1500, 2000])).toBeCloseTo(0);
		expect(bandAverage(m, 0, 1, [90000, 100000])).toBeNull();
		expect(bandOf(m, '', '')).toEqual({ band: [20, 2000] });
		expect(bandOf(m, '100', '')).toEqual({ band: [100, 2000] });
		expect(bandOf(m, '500', '100')).toEqual({ why: 'The band starts below where it ends.' });
		expect(bandOf(m, '3000', '4000')).toEqual({ why: 'The matrix runs from 20 to 2000 Hz.' });
	});
	it('is asked for beside the key, both above the cells, whose headings stay as they scroll', () => {
		const html = page(24, 900);
		const at = (id: string) => html.indexOf(`data-testid="${id}"`);
		expect(at('matrix-band-from')).toBeGreaterThan(0);
		expect(at('matrix-band-from')).toBeLessThan(at('matrix-key'));
		expect(at('matrix-key')).toBeLessThan(at('matrix-cell'));
		expect(html).toMatch(/<svg class="heads[^]*data-testid="matrix-column"[^]*<\/svg>[^]*data-testid="matrix-row"/);
	});
});

describe('the ticks of a band inside one decade', () => {
	it('are at least two on a log axis', () => {
		const ticks = frequencyTicks([100, 180], true, 200);
		expect(ticks.length).toBeGreaterThan(1);
		expect(ticks.map((t) => t.at)).toEqual([...ticks.map((t) => t.at)].sort((a, b) => a - b));
	});
});

describe('the matrix on the page', () => {
	it.each([2, 6])('has %i channels as curves, named on each row and column, with the axes on the outer cells', (n) => {
		const html = page(n, 860);
		expect([count(html, 'matrix-row'), count(html, 'matrix-column'), count(html, 'matrix-cell')]).toEqual([n, n, n * n]);
		expect(html.split('Phase [°]').length - 1).toBe(n - 1);
		expect(html.split('>Coherence<').length - 1).toBe(n - 1);
		expect(html.split('Frequency [Hz]').length - 1).toBe(1);
		expect(html).toContain('[g²/Hz]');
		expect(count(html, 'matrix-average')).toBe(0);
	});

	it('has 12 channels as averaged coherences in numbers over a key of patterns', () => {
		const html = page(12, 860);
		expect(count(html, 'matrix-average')).toBe(66);
		expect(html).toContain('>0.25<');
		expect(count(html, 'matrix-key')).toBe(1);
		expect(count(html, 'matrix-cell')).toBe(144);
	});

	const drawnWidth = (html: string) => Number(html.match(/class="grid[^"]*"[^>]*style="[^"]*width: ?([\d.]+)px/)![1]);
	it('fits 12 channels whole in a narrow pane, each column under its whole name', () => {
		const html = page(12, 422);
		expect(drawnWidth(html)).toBeLessThanOrEqual(422);
		expect(count(html, 'matrix-column')).toBe(12);
		expect(count(html, 'matrix-cell')).toBe(144);
		expect(html).not.toContain('…');
		expect(count(html, 'matrix-more')).toBe(0);
	});

	it('says in words which columns are shown where all of them cannot be, with a control for the rest', () => {
		const html = page(24, 422);
		expect(drawnWidth(html)).toBeLessThanOrEqual(422);
		const shown = count(html, 'matrix-column');
		expect(shown).toBeLessThan(24);
		expect(count(html, 'matrix-row')).toBe(24);
		expect(html.replace(/<[^>]+>/g, '')).toContain(`Columns 1 to ${shown} of 24: ${24 - shown} more.`);
		expect(html).toMatch(/data-testid="matrix-later"[^>]*>\s*Later columns/);
	});

	it('turns to the columns that hold the cell gone to', () => {
		expect(columnsFrom(0, 12, 24, 11)).toBe(0);
		expect(columnsFrom(0, 12, 24, 12)).toBe(1);
		expect(columnsFrom(9, 12, 24, 3)).toBe(3);
		expect(columnsFrom(20, 12, 24, 23)).toBe(12);
	});

	it('says which channel leads where the phase is positive', () => {
		const words = page(6, 860).replace(/<[^>]+>/g, '');
		expect(words).toContain("The matrix holds conj(Xrow) Xcolumn, so where the phase is positive the column's channel leads the row's.");
	});

	it('is one stop of the Tab key, each cell with its own words', () => {
		const html = page(2, 860);
		expect(html.match(/tabindex="0"/g)).toHaveLength(1);
		expect(html).toContain('aria-label="Phase of 101Z+ relative to 102Z+. Open large"');
	});
});
