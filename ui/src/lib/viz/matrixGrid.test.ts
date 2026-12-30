import { describe, expect, it } from 'vitest';
import { packedCoherence } from '$lib/protocol/mimo';
import type { SdmView, SpectrumView } from '$lib/protocol/types';
import { counted } from './counted';
import {
	cellAtPoint,
	cellKind,
	cellRect,
	contentHeight,
	curvePoints,
	curveValueAt,
	edgesFromCenters,
	gridCells,
	gridGeometry,
	maxOffset,
	prepareGrid,
	revealControl,
	scrollWindow,
	shownWindow,
	steppedCellView,
	TILE_MAX,
	TILE_COLS,
	TILE_MIN,
	TILE_TITLE,
	tileGeometry,
	togglePin,
	windowControls,
	type GridWindowSpec
} from './matrixGrid';

const F = (a: number[]) => Float64Array.from(a);
const labels = Array.from({ length: 72 }, (_, i) => `A${i + 1}`);
const w0: GridWindowSpec = { pinned: [], offset: 0, size: 8 };

/** A packed n by n block on `lines` lines with known elements: G_rr = r + 1, G_rc = 0.5 sqrt(G_rr G_cc) at 90 degrees (r < c). */
function block(n: number, lines: number): SdmView {
	const per = (n * (n + 1)) / 2;
	const re = new Float64Array(lines * per);
	const im = new Float64Array(lines * per);
	for (let l = 0; l < lines; l++) {
		let k = l * per;
		for (let r = 0; r < n; r++) {
			for (let c = r; c < n; c++, k++) {
				if (r === c) re[k] = (r + 1) * (l + 1);
				else im[k] = 0.5 * Math.sqrt((r + 1) * (c + 1)) * (l + 1);
			}
		}
	}
	return {
		view: 'sdm',
		title: 'Spectral Matrix',
		channels: Array.from({ length: n }, (_, i) => labels[i]),
		packing: 'upper',
		unit: 'g²/Hz',
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		x_values: Float64Array.from({ length: lines }, (_, i) => 20 * 10 ** (i / (lines - 1 || 1) * 2)),
		measured: { re, im },
		reference: { re: re.map((v) => v * 1.1), im: im.map((v) => v * 1.1) }
	};
}

describe('the grid window', () => {
	it('shows 8 controls from the scroll offset, and scrolls within the run', () => {
		expect(windowControls(labels, w0)).toEqual([0, 1, 2, 3, 4, 5, 6, 7]);
		expect(maxOffset(labels, w0)).toBe(64);
		const w = scrollWindow(labels, w0, 100);
		expect(w.offset).toBe(64);
		expect(windowControls(labels, w)).toEqual([64, 65, 66, 67, 68, 69, 70, 71]);
		expect(scrollWindow(labels, w, -200).offset).toBe(0);
	});

	it('keeps pinned controls by name, first, while the rest scroll', () => {
		let w = togglePin(w0, 'A40');
		w = togglePin(w, 'A3');
		expect(windowControls(labels, w)).toEqual([39, 2, 0, 1, 3, 4, 5, 6]);
		w = scrollWindow(labels, w, 10);
		expect(windowControls(labels, w).slice(0, 2)).toEqual([39, 2]);
		expect(windowControls(labels, w)).toEqual([39, 2, 11, 12, 13, 14, 15, 16]);
		expect(maxOffset(labels, w)).toBe(70 - 6);
		w = togglePin(w, 'A40');
		expect(w.pinned).toEqual(['A3']);
	});

	it('a full window of pins takes no more, and a name the run does not have is skipped', () => {
		let w: GridWindowSpec = { pinned: [], offset: 0, size: 2 };
		w = togglePin(togglePin(w, 'A9'), 'A10');
		expect(togglePin(w, 'A11')).toBe(w);
		expect(windowControls(labels, w)).toEqual([8, 9]);
		expect(windowControls(labels, { pinned: ['Z1', 'A2'], offset: 0, size: 3 })).toEqual([1, 0, 2]);
	});

	it('fewer controls than the window shows them all', () => {
		expect(windowControls(['X', 'Y', 'Z'], w0)).toEqual([0, 1, 2]);
		expect(maxOffset(['X', 'Y', 'Z'], w0)).toBe(0);
	});

	it('reveals a control chosen elsewhere (the heatmap) by scrolling to it', () => {
		const w = revealControl(labels, w0, 50);
		expect(windowControls(labels, w)[0]).toBe(50);
		expect(revealControl(labels, w0, 3)).toBe(w0);
		const end = revealControl(labels, w0, 71);
		expect(windowControls(labels, end)).toContain(71);
	});
});

describe('what each cell draws', () => {
	it('diagonal spectrum, coherence above, phase below, or cross spectrum both sides', () => {
		expect(cellKind(2, 2, 'coh_phase')).toBe('psd');
		expect(cellKind(1, 3, 'coh_phase')).toBe('coh');
		expect(cellKind(3, 1, 'coh_phase')).toBe('phase');
		expect(cellKind(3, 1, 'csd')).toBe('csd');
		expect(cellKind(1, 3, 'csd')).toBe('csd');
	});

	it('reads coherence, phase and magnitude from the packed block element by element', () => {
		const sdm = block(3, 4);
		const cells = gridCells(3, 'coh_phase', sdm, [null, null, null]);
		const at = (r: number, c: number) => cells.find((x) => x.r === r && x.c === c)!;
		const meas = (r: number, c: number) => at(r, c).curves.find((cv) => cv.role === 'measured')!;
		// coherence 0.25 everywhere above the diagonal
		for (const v of meas(0, 2).y) expect(v).toBeCloseTo(0.25, 12);
		// phase of G_10 = conj(G_01) = -90 degrees below the diagonal
		for (const v of meas(1, 0).y) expect(v).toBeCloseTo(-90, 9);
		// diagonal: G_rr on each line, stepped
		expect([...meas(2, 2).y]).toEqual([3, 6, 9, 12]);
		expect(meas(2, 2).edges!.length).toBe(5);
		const csd = gridCells(3, 'csd', sdm, [null, null, null]);
		const m01 = csd.find((x) => x.r === 0 && x.c === 1)!.curves.find((cv) => cv.role === 'measured')!;
		expect(m01.y[1]).toBeCloseTo(0.5 * Math.sqrt(2) * 2, 12);
		// the reference is drawn too
		expect(at(0, 1).curves.map((c) => c.role)).toEqual(['reference', 'measured']);
	});

	it("a diagonal cell draws the control's own spectrum, with its bands, once it has come", () => {
		const own: SpectrumView = {
			view: 'spectrum',
			title: 'PSD',
			x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
			y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' },
			series: ['measured', 'reference', 'tolerance', 'tolerance', 'abort', 'abort'].map((role, i) => ({
				name: `s${i}`,
				role: role as 'measured',
				x: Float64Array.from([20, 40]),
				y: Float64Array.from([1, 1]),
				shape: 'steps' as const,
				edges: Float64Array.from([15, 30, 50])
			}))
		};
		const cells = gridCells(2, 'coh_phase', block(2, 2), [own, null]);
		expect(cells[0].curves.map((c) => c.role)).toEqual(['measured', 'reference', 'tolerance', 'tolerance', 'abort', 'abort']);
		expect(cells[3].curves.map((c) => c.role)).toEqual(['reference', 'measured']);
	});

	it('on octave bands, a control’s spectrum is drawn on its bands with its lines translucent behind', () => {
		const roles = ['measured', 'reference', 'abort'];
		const own: SpectrumView = {
			view: 'spectrum',
			title: 'A1',
			x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
			y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' },
			series: roles.map((role, k) => ({
				name: ['Control', 'Reference', 'Abort high'][k],
				role: role as 'measured',
				x: F([20, 40]),
				y: F([1, 1]),
				shape: 'steps' as const,
				edges: F([15, 30, 50]),
				octave: [F([1]), F([1, 1])]
			})),
			octave: { default: 6, widths: [{ per_octave: 6, x: F([28]), edges: F([14, 56]) }, { per_octave: 12, x: F([20, 40]), edges: F([14, 28, 56]) }] }
		};
		const lines = gridCells(2, 'none', null, [own, null])[0];
		expect(lines.curves.every((c) => c.alpha === undefined && c.x.length === 2)).toBe(true);
		const bands = gridCells(2, 'none', null, [own, null], 'bands')[0];
		expect(bands.curves.map((c) => [c.name, c.x.length, c.alpha])).toEqual([
			['Control', 1, undefined],
			['Reference', 1, undefined],
			['Abort high', 1, undefined],
			['Control (lines)', 2, 0.35]
		]);
		expect(bands.zones?.find((z) => z.kind === 'over')?.x).toEqual([14, 56]);
		// the translucent lines reach the drawing
		const g = tileGeometry(400, 300, 2, { left: 4, top: 0, bottom: 30 });
		expect(prepareGrid([bands], g)[0].paths.map((q) => q.alpha)).toEqual([undefined, undefined, 0.35]);
		// a twelfth chosen: each control on its two twelfth-octave bands
		const twelfth = gridCells(2, 'none', null, [own, null], 'bands', 12)[0];
		expect(twelfth.curves.map((c) => c.x.length)).toEqual([2, 2, 2, 2]);
		expect(Array.from(twelfth.curves[0].edges ?? [])).toEqual([14, 28, 56]);
	});

	it('a cross term is drawn stepped like the diagonal: flat across each bin, risers at the shared edges', () => {
		const sdm = block(3, 6);
		const rect = { x: 0, y: 0, w: 600, h: 100 };
		const xr = { lo: 5, hi: 200, log: true };
		const xsOf = (pts: Float32Array) => Array.from(pts.filter((_, i) => i % 2 === 0));
		const path = (off: 'coh_phase' | 'csd', r: number, c: number, yr: { lo: number; hi: number; log: boolean }) => {
			const cell = gridCells(3, off, sdm, [null, null, null]).find((x) => x.r === r && x.c === c)!;
			return curvePoints(cell.curves.find((cv) => cv.role === 'measured')!, rect, xr, yr);
		};
		const lin = { lo: -180, hi: 180, log: false };
		const diag = path('coh_phase', 1, 1, { lo: 0.1, hi: 100, log: true });
		const cross = { coh: path('coh_phase', 0, 2, { lo: 0, hi: 1.05, log: false }), phase: path('coh_phase', 2, 0, lin), csd: path('csd', 0, 1, { lo: 0.1, hi: 100, log: true }) };
		// two points per line, as the diagonal draws: left edge, right edge
		expect(diag.length).toBe(4 * 6);
		for (const [kind, pts] of Object.entries(cross)) {
			expect(pts.length, kind).toBe(diag.length);
			expect(xsOf(pts), kind).toEqual(xsOf(diag));
			for (let i = 0; i < 6; i++) {
				// horizontal across the bin
				expect(pts[4 * i + 1], kind).toBe(pts[4 * i + 3]);
				// the next bin starts where this one ends: the riser is vertical
				if (i < 5) expect(pts[4 * i + 4], kind).toBe(pts[4 * i + 2]);
			}
		}
	});

	it('a coherence or phase cell opened full size is given the bins of its points; a density keeps its own', () => {
		const view = (edges?: Float64Array): SpectrumView => ({
			view: 'spectrum',
			title: 'Coherence',
			x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
			y: { label: 'Coherence', unit: '', scale: 'linear' },
			series: [{ name: 'Measured', role: 'measured', x: F([10, 20, 40]), y: F([0.9, 0.8, 0.7]), ...(edges ? { shape: 'steps' as const, edges } : {}) }]
		});
		for (const kind of ['coh', 'phase'] as const) {
			const s = steppedCellView(view(), kind).series[0];
			expect(s.shape, kind).toBe('steps');
			expect([...s.edges!], kind).toEqual([...edgesFromCenters(F([10, 20, 40]), true)]);
		}
		const own = F([5, 15, 30, 50]);
		expect(steppedCellView(view(own), 'coh').series[0].edges).toBe(own);
		const psd = view();
		expect(steppedCellView(psd, 'psd')).toBe(psd);
	});

	it("a coherence cell reads the core's rule: undefined where an autospectrum is zero, held at one", () => {
		const sdm = block(2, 3);
		const re = sdm.measured!.re.slice();
		const im = sdm.measured!.im.slice();
		// packed per line: G00, G01, G11. Line 1: G11 zero (an undriven channel); line 2: |G01|^2 a hair over G00 G11.
		re[3 * 1 + 2] = 0;
		im[3 * 2 + 1] = Math.sqrt(re[3 * 2] * re[3 * 2 + 2]) * (1 + 1e-12);
		const cell = gridCells(2, 'coh_phase', { ...sdm, measured: { re, im } }, [null, null]).find((c) => c.r === 0 && c.c === 1)!;
		const y = cell.curves.find((cv) => cv.role === 'measured')!.y;
		expect(y[0]).toBeCloseTo(0.25, 12);
		expect(y[1], 'not a coherence of zero').toBeNaN();
		expect(y[2]).toBe(1);
		expect(packedCoherence(re, im, 2, 1, 0, 1)).toBeNaN();
		expect(packedCoherence(re, im, 2, 0, 0, 1)).toBe(y[0]);
		expect(packedCoherence(F([NaN, 0, 1]), F([0, 0, 0]), 2, 0, 0, 1), 'a sample that is not a number').toBeNaN();
	});

	it('edges sit between the centers, geometrically on a log axis', () => {
		const e = edgesFromCenters(Float64Array.from([10, 100, 1000]), true);
		expect(e[1]).toBeCloseTo(Math.sqrt(1000), 9);
		expect(e[0]).toBeCloseTo(10 / Math.sqrt(10), 9);
		expect(e[3]).toBeCloseTo(1000 * Math.sqrt(10), 6);
	});
});

describe('layout and cursor', () => {
	it('square cells fill the space after the gutters; a point maps to its cell', () => {
		const g = gridGeometry(900, 700, 8, { left: 90, top: 24, bottom: 30 });
		expect(g.cell).toBeGreaterThan(70);
		const r = cellRect(g, 2, 5);
		expect(cellAtPoint(g, r.x + 1, r.y + 1)).toEqual({ r: 2, c: 5, fx: 1 / g.cell });
		expect(cellAtPoint(g, r.x + r.w + g.gap / 2, r.y + 2)).toBeNull();
		expect(cellAtPoint(g, 10, 10)).toBeNull();
	});

	it('the cursor reads a stepped curve by bin and a line by nearest point', () => {
		const steps = { role: 'measured' as const, name: 'm', x: F([20, 40]), y: F([1, 2]), edges: F([15, 30, 50]) };
		expect(curveValueAt(steps, 29)).toBe(1);
		expect(curveValueAt(steps, 31)).toBe(2);
		expect(curveValueAt(steps, 60)).toBeNull();
		const line = { role: 'measured' as const, name: 'c', x: F([10, 100, 1000]), y: F([0.1, 0.5, 0.9]) };
		expect(curveValueAt(line, 40)).toBe(0.5);
		expect(curveValueAt(line, 25)).toBe(0.1);
	});

	it('a missing value breaks the polyline', () => {
		const pts = curvePoints({ role: 'measured', name: 'c', x: F([10, 100, 1000]), y: F([0.5, NaN, 0.5]) }, { x: 0, y: 0, w: 100, h: 100 }, { lo: 10, hi: 1000, log: true }, { lo: 0, hi: 1, log: false });
		expect(pts[0]).toBeCloseTo(0, 9);
		expect(Number.isNaN(pts[2])).toBe(true);
		expect(pts[4]).toBeCloseTo(100, 9);
		expect(pts[5]).toBeCloseTo(50, 9);
	});

	it('reads each value of a frame as often, however many points and channels it has', () => {
		for (const kind of ['coh_phase', 'csd'] as const) {
			const perValue = [[4, 32], [8, 256]].map(([n, lines]) => {
				const sdm = block(n, lines);
				const parts = [sdm.measured!, sdm.reference!].flatMap((of) => (['re', 'im'] as const).map((part) => {
					const { array, reads } = counted(of[part]);
					of[part] = array;
					return reads;
				}));
				const g = gridGeometry(1100, 760, n, { left: 90, top: 24, bottom: 30 });
				const prepared = prepareGrid(gridCells(n, kind, sdm, Array(n).fill(null)), g);
				expect(prepared.reduce((sum, p) => sum + p.paths.length, 0)).toBe(2 * n * n);
				return parts.reduce((sum, reads) => sum + reads(), 0) / (n * n * lines);
			});
			expect(perValue[0]).toBeGreaterThan(0);
			// the diagonal is a smaller share of the larger matrix, and is read differently
			expect(perValue[1]).toBeLessThan(1.5 * perValue[0]);
		}
	});
});

describe('ASDs only: every control a tile of its own', () => {
	const fortyEight = labels.slice(0, 48);

	it('shows every control of a 48-control test at once, and scrolls a larger one 64 at a time', () => {
		const tiles = shownWindow(w0, 'none');
		expect(windowControls(fortyEight, tiles)).toEqual(fortyEight.map((_, i) => i));
		expect(maxOffset(fortyEight, tiles)).toBe(0);
		expect(windowControls(labels, tiles)).toHaveLength(TILE_MAX);
		expect(windowControls(labels, scrollWindow(labels, tiles, 100))).toEqual(labels.slice(8).map((_, i) => i + 8));
		// the matrix keeps its own 8 whatever the tiles showed
		expect(windowControls(fortyEight, shownWindow(tiles, 'coh_phase'))).toHaveLength(8);
		// pins stay first among the tiles
		expect(windowControls(fortyEight, { ...tiles, pinned: ['A30'] }).slice(0, 2)).toEqual([29, 0]);
	});

	it('draws only the autospectra, each its own spectrum with its bands', () => {
		const own = (k: number): SpectrumView => ({
			view: 'spectrum',
			title: labels[k],
			x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
			y: { label: 'ASD', unit: 'g²/Hz', scale: 'log' },
			series: [
				{ name: 'Measured', role: 'measured', x: F([20, 40]), y: F([k + 1, k + 2]) },
				{ name: 'Abort', role: 'abort', x: F([20, 40]), y: F([10, 10]) }
			]
		});
		const cells = gridCells(3, 'none', null, [own(0), own(1), null]);
		expect(cells.map((c) => [c.r, c.c, c.kind])).toEqual([
			[0, 0, 'psd'],
			[1, 1, 'psd'],
			[2, 2, 'psd']
		]);
		expect(cells[1].curves.map((c) => c.role)).toEqual(['measured', 'abort']);
		expect(Array.from(cells[1].curves[0].y)).toEqual([2, 3]);
		expect(cells[2].curves).toEqual([]);
	});

	it('48 tiles are four across, the page scrolling down to the rest; each named above, and a point maps to its tile', () => {
		const g = tileGeometry(1500, 800, 48, { left: 4, top: 0, bottom: 30 });
		expect(g.cols).toBe(TILE_COLS);
		expect(TILE_COLS).toBe(4);
		expect(g.cell).toBe(Math.floor((1500 - 8 + 6) / 4) - 6);
		expect(g.cols * (g.cell + g.gap) - g.gap).toBeLessThanOrEqual(1500 - 4 - 4);
		expect(g.cellH).toBe(Math.ceil(g.cell / 2.2));
		expect(contentHeight(g, 30)).toBe(12 * (g.cellH + TILE_TITLE + g.gap) - g.gap + 30);
		// tile 13: its row and column, its name strip above it
		const r = cellRect(g, 13, 13);
		expect(r.x).toBe(4 + 1 * (g.cell + g.gap));
		expect(r.y).toBe(3 * (g.cellH + TILE_TITLE + g.gap) + TILE_TITLE);
		expect(cellAtPoint(g, r.x + 1, r.y + 1)).toEqual({ r: 13, c: 13, fx: 1 / g.cell });
		expect(cellAtPoint(g, r.x + 1, r.y - 4)).toBeNull();
		expect(cellAtPoint(g, 4 + 1 * (g.cell + g.gap) + 1, r.y + 1 + 99 * g.cellH)).toBeNull();
		// every tile has its place, the last one too
		const last = cellRect(g, 47, 47);
		expect(cellAtPoint(g, last.x + 2, last.y + 2)?.r).toBe(47);
	});

	it('48 tiles on a smaller page are still four across, not one column of the smallest tiles', () => {
		const g = tileGeometry(1100, 600, 48, { left: 4, top: 0, bottom: 30 });
		expect(g.cols).toBe(4);
		expect(g.cell).toBeGreaterThan(2 * TILE_MIN.w);
		expect(contentHeight(g, 30)).toBeGreaterThan(600);
	});

	it('two controls are two columns across the page, three are three; fewer rows fill the height without scrolling', () => {
		const page = { left: 4, top: 0, bottom: 30 };
		const two = tileGeometry(1400, 800, 2, page);
		expect(two.cols).toBe(2);
		expect(two.cell).toBe(Math.floor((1400 - 8 + 6) / 2) - 6);
		expect(two.cellH).toBe(two.cell);
		expect(tileGeometry(1400, 500, 2, page).cellH).toBe(500 - 30 - TILE_TITLE);
		expect(contentHeight(two, 30)).toBeLessThanOrEqual(800);
		expect(tileGeometry(1400, 800, 3, page).cols).toBe(3);
		expect(tileGeometry(1400, 800, 5, page).cols).toBe(4);
		const one = tileGeometry(1600, 400, 1, page);
		expect(one.cols).toBe(1);
		expect(contentHeight(one, 30)).toBeLessThanOrEqual(400);
		const eight = tileGeometry(1400, 800, 8, page);
		const many = tileGeometry(1400, 800, 48, page);
		expect(eight.cell).toBe(many.cell);
		expect(eight.cellH).toBeLessThanOrEqual(eight.cell);
		expect(eight.cellH).toBeGreaterThan(many.cellH);
		expect(contentHeight(eight, 30)).toBeLessThanOrEqual(800);
	});

	it('a page too narrow for four takes fewer across, each tile still readable', () => {
		const g = tileGeometry(300, 300, 48, { left: 4, top: 0, bottom: 30 });
		expect(g.cols).toBe(2);
		expect(g.cell).toBeGreaterThanOrEqual(TILE_MIN.w);
		expect(g.cellH).toBeGreaterThanOrEqual(TILE_MIN.h);
		expect(tileGeometry(100, 300, 48, { left: 4, top: 0, bottom: 30 }).cols).toBe(1);
	});

	it('48 tiles are prepared reading each point as often as in one tile', () => {
		const perPoint = [[1, 32], [48, 256]].map(([tiles, lines]) => {
			const x = Float64Array.from({ length: lines }, (_, i) => 20 * 10 ** ((2 * i) / (lines - 1)));
			const read: (() => number)[] = [];
			const spectra: SpectrumView[] = fortyEight.slice(0, tiles).map((name) => ({
				view: 'spectrum',
				title: name,
				x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
				y: { label: 'ASD', unit: 'g²/Hz', scale: 'log' },
				series: ['measured', 'reference', 'tolerance', 'tolerance', 'abort', 'abort'].map((role, k) => {
					const { array, reads } = counted(x.map((f) => (k + 1) / f));
					read.push(reads);
					return { name: role, role: role as 'measured', x, y: array };
				})
			}));
			const g = tileGeometry(1500, 800, tiles, { left: 4, top: 0, bottom: 30 });
			expect(prepareGrid(gridCells(tiles, 'none', null, spectra), g).length).toBe(tiles);
			return read.reduce((sum, reads) => sum + reads(), 0) / (tiles * lines);
		});
		expect(perPoint[0]).toBeGreaterThan(0);
		expect(perPoint[1]).toBe(perPoint[0]);
	});
});

describe('a control’s cell in the report look', () => {
	const lines = Float64Array.from([10, 100, 1000]);
	const edges = Float64Array.from([10 ** 0.5, 10 ** 1.5, 10 ** 2.5, 10 ** 3.5]);
	const curve = (name: string, role: SpectrumView['series'][number]['role'], v: number) => ({ name, role, x: lines, y: lines.map(() => v), shape: 'steps' as const, edges });
	const own: SpectrumView = {
		view: 'spectrum',
		title: 'Control',
		x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
		y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' },
		series: [curve('Control', 'measured', 1), curve('Reference', 'reference', 1), curve('Alarm high', 'tolerance', 2), curve('Alarm low', 'tolerance', 0.5), curve('Abort high', 'abort', 4), curve('Abort low', 'abort', 0.25)],
		regions: [{ x0: 10 ** 1.5, x1: 10 ** 2.5, kind: 'over' }]
	};

	it('shades the zones and the lines past abort, and strokes the measured and reference lines alone', () => {
		const g = gridGeometry(900, 700, 2, { left: 90, top: 24, bottom: 30 });
		const [diag] = prepareGrid(gridCells(2, 'coh_phase', null, [own, null]), g);
		expect(diag.paths.map((p) => p.role)).toEqual(['measured', 'reference']);
		expect(diag.zones.map((z) => z.kind).sort()).toEqual(['over', 'under', 'warning', 'warning']);
		expect(diag.zones.every((z) => z.polys.length === 1)).toBe(true);
		expect(diag.marks).toHaveLength(1);
		const rect = cellRect(g, 0, 0);
		const { x0, x1, kind } = diag.marks[0];
		expect(kind).toBe('over');
		expect(x0).toBeCloseTo(rect.x + rect.w / 3, 6);
		expect(x1).toBeCloseTo(rect.x + (2 * rect.w) / 3, 6);
	});
});
