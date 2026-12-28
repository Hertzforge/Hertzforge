<script lang="ts">
	/**
	 * An n by n grid of small plots on one canvas: the MIMO matrix grid. The diagonal shows each
	 * control's spectrum against its reference with its alarm and abort lines, drawn as steps over
	 * the service's bins; above the diagonal the coherence of the two controls (0 to 1) against the
	 * reference's, below it their phase against the reference's, or on both sides the
	 * cross-spectrum magnitude. With the cross terms off (`off` 'none') each control's spectrum is
	 * a tile of its own, named above it, as many across as fit, the page scrolling when they would
	 * be too small to read. Every cell shares the frequency axis, and the cursor is one frequency
	 * across all of them; the readout above names the cell and gives its numbers on one line of a
	 * fixed height, so the grid under it never moves as the cursor goes from cell to cell.
	 *
	 * Keyboard: the arrow keys move the selected cell, `[` and `]` move the cursor's frequency,
	 * Enter opens the cell full size, P pins or unpins the selected row's control, Page Up and Page
	 * Down scroll the window. Drawn as a report draws a channel against its reference: every
	 * line solid, the reference wide and gray behind the measurement, the alarm and abort lines
	 * as the zones they bound, and each line past abort marked red above or blue below.
	 */
	import type { SdmView, SpectrumView } from '$lib/protocol/types';
	import { cssVar, theme } from '$lib/theme/theme.svelte';
	import CopyImage from './CopyImage.svelte';
	import { copyCanvas, plotBackground } from './copyImage';
	import { formatFixed, formatNumber, formatTick, counted } from './format';
	import { logTicks } from './logTicks';
	import {
		cellAtPoint,
		cellRect,
		CELL_WORDS,
		contentHeight,
		curveValueAt,
		frac,
		frequencyRange,
		gridCells,
		gridGeometry,
		prepareGrid,
		tileGeometry,
		TILE_TITLE,
		unfrac,
		type CellData,
		type OffDiagonal,
		type PreparedCell
	} from './matrixGrid';
	import { ROLE_STYLES, roleColorVar } from './roles';
	import { MARK_ALPHA, RUN_MEASURED, RUN_REFERENCE, ZONE_ALPHA, ZONE_COLORS } from './runLook';

	interface Props {
		/** The window's controls, by name, in window order. */
		labels: string[];
		/** Which window controls are pinned, by window index. */
		pinned?: boolean[];
		sdm: SdmView | null;
		/** Each window control's own spectrum, or null until it comes. */
		spectra: (SpectrumView | null)[];
		off?: OffDiagonal;
		/** Each control's spectrum on its lines, or on octave bands with its lines translucent behind. */
		spacing?: 'lines' | 'bands';
		/** On bands: the bands to the octave chosen; null for the width the service opens on. */
		perOctave?: number | null;
		/** The selected cell. */
		selected?: { r: number; c: number } | null;
		/** The unit of a control's spectrum, for the readout. */
		unit?: string;
		onopen?: (r: number, c: number) => void;
		onpin?: (k: number) => void;
		onscroll?: (by: number) => void;
	}
	let { labels, pinned = [], sdm, spectra, off = 'coh_phase', spacing = 'lines', perOctave = null, selected = $bindable(null), unit = 'g²/Hz', onopen, onpin, onscroll }: Props = $props();

	const MATRIX_GUTTER = { left: 96, top: 26, bottom: 30 };
	const TILE_GUTTER = { left: 4, top: 0, bottom: 30 };

	let host = $state<HTMLDivElement | null>(null);
	let canvas = $state<HTMLCanvasElement | null>(null);
	let width = $state(0);
	let height = $state(0);
	let hover = $state<{ r: number; c: number } | null>(null);
	let cursorF = $state<number | null>(null);
	let drawMs = $state(0);

	const n = $derived(labels.length);
	const tiles = $derived(off === 'none');
	const GUTTER = $derived(tiles ? TILE_GUTTER : MATRIX_GUTTER);
	const cells = $derived<CellData[]>(gridCells(n, off, sdm, spectra, spacing, perOctave));
	/** The legend names the zones only where some are drawn. */
	const drawn = $derived(spectra?.some((v) => v) ?? false);
	const zoned = $derived(drawn && cells.some((c) => !!c.zones?.length));
	const xr = $derived(frequencyRange(cells));
	const geom = $derived(tiles ? tileGeometry(width, height, n, TILE_GUTTER) : gridGeometry(width, height, n, MATRIX_GUTTER));
	/** The drawing's height: the box's, or taller when the tiles need the page to scroll. */
	const drawH = $derived(Math.max(height, tiles ? contentHeight(geom, TILE_GUTTER.bottom) : 0));
	const focus = $derived(hover ?? selected);

	/** The cell the readout describes and its numbers at the cursor's frequency. */
	const reading = $derived.by(() => {
		if (!focus || cursorF === null) return null;
		const cell = cells.find((x) => x.r === focus.r && x.c === focus.c);
		if (!cell) return null;
		const val = (role: string, which = 0) => {
			const cv = cell.curves.filter((c) => c.role === role)[which];
			return cv ? curveValueAt(cv, cursorF!) : null;
		};
		const fmt = (v: number | null) => (v === null ? '-' : cell.kind === 'coh' ? formatFixed(v, 3) : cell.kind === 'phase' ? `${formatFixed(v, 3)} deg` : `${formatNumber(v, 3)}`);
		const name = cell.r === cell.c ? labels[cell.r] : `${labels[cell.r]} with ${labels[cell.c]}`;
		const parts: string[] = [`${CELL_WORDS[cell.kind]} ${fmt(val('measured'))}${cell.kind === 'psd' || cell.kind === 'csd' ? ` ${unit}` : ''}`, `reference ${fmt(val('reference'))}`];
		if (cell.kind === 'psd') {
			const tol = cell.curves.filter((c) => c.role === 'tolerance').map((c) => curveValueAt(c, cursorF!));
			const ab = cell.curves.filter((c) => c.role === 'abort').map((c) => curveValueAt(c, cursorF!));
			if (tol.length === 2 && tol[0] !== null && tol[1] !== null) parts.push(`alarm ${formatNumber(Math.min(tol[0], tol[1]), 3)} to ${formatNumber(Math.max(tol[0], tol[1]), 3)}`);
			if (ab.length === 2 && ab[0] !== null && ab[1] !== null) parts.push(`abort ${formatNumber(Math.min(ab[0], ab[1]), 3)} to ${formatNumber(Math.max(ab[0], ab[1]), 3)}`);
		}
		return { name, f: cursorF, parts };
	});

	let frame = 0;
	function schedule() {
		if (frame) return;
		frame = requestAnimationFrame(() => {
			frame = 0;
			draw();
		});
	}

	function strokeFor(role: keyof typeof ROLE_STYLES) {
		return cssVar(roleColorVar(role, 0));
	}

	function draw() {
		if (!canvas || !width || !height) return;
		const t0 = performance.now();
		const dpr = Math.min(2, devicePixelRatio || 1);
		if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(drawH * dpr)) {
			canvas.width = Math.round(width * dpr);
			canvas.height = Math.round(drawH * dpr);
			canvas.style.width = `${width}px`;
			canvas.style.height = `${drawH}px`;
		}
		const ctx = canvas.getContext('2d');
		if (!ctx) return;
		ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
		ctx.clearRect(0, 0, width, drawH);
		if (!n || geom.cell < 8) return;

		const prepared: PreparedCell[] = prepareGrid(cells, geom, xr);
		const grid = cssVar('--plot-grid');
		const line1 = cssVar('--line-1');
		const line3 = cssVar('--line-3');
		const text1 = cssVar('--text-1');
		const text2 = cssVar('--text-2');
		const axisColor = cssVar('--plot-axis');
		const fontUi = cssVar('--font-ui');
		const fontMono = cssVar('--font-mono');
		const cell = geom.cell;
		const cellH = geom.cellH;
		const ticks = logTicks(xr.lo, xr.hi, [1]);

		for (const p of prepared) {
			const { rect } = p;
			const diag = p.cell.r === p.cell.c;
			// frame and decade lines
			ctx.fillStyle = cssVar(diag ? '--bg-3' : '--bg-plot');
			ctx.fillRect(rect.x, rect.y, rect.w, rect.h);
			ctx.strokeStyle = grid;
			ctx.lineWidth = 1;
			ctx.beginPath();
			for (const t of ticks) {
				const x = Math.round(rect.x + frac(t, xr) * rect.w) + 0.5;
				ctx.moveTo(x, rect.y);
				ctx.lineTo(x, rect.y + rect.h);
			}
			if (p.cell.kind === 'coh') {
				const y = Math.round(rect.y + rect.h - frac(1, p.yr) * rect.h) + 0.5;
				ctx.moveTo(rect.x, y);
				ctx.lineTo(rect.x + rect.w, y);
			} else if (p.cell.kind === 'phase') {
				const y = Math.round(rect.y + rect.h / 2) + 0.5;
				ctx.moveTo(rect.x, y);
				ctx.lineTo(rect.x + rect.w, y);
			}
			ctx.stroke();

			// curves, a translucent one first, then low roles, so the measured line stays on top
			const z = (q: (typeof p.paths)[number]) => (q.alpha !== undefined ? -1 : ROLE_STYLES[q.role].z);
			const order = [...p.paths].sort((a, b) => z(a) - z(b));
			ctx.save();
			ctx.beginPath();
			ctx.rect(rect.x, rect.y, rect.w, rect.h);
			ctx.clip();
			// the zones the limits bound, then the lines past abort, behind the curves (the report's look)
			const fillZone = (z: (typeof p.zones)[number], alpha: number) => {
				ctx.globalAlpha = alpha;
				ctx.fillStyle = ZONE_COLORS[z.kind];
				for (const poly of z.polys) {
					ctx.beginPath();
					for (let i = 0; i < poly.length; i += 2) {
						if (i) ctx.lineTo(poly[i], poly[i + 1]);
						else ctx.moveTo(poly[i], poly[i + 1]);
					}
					ctx.closePath();
					ctx.fill();
				}
			};
			for (const z of p.zones) fillZone(z, ZONE_ALPHA[z.kind]);
			// a line past abort: its side's zone shaded again across its bin, from the abort line out
			for (const m of p.marks) {
				const z = p.zones.find((zone) => zone.kind === m.kind);
				if (!z) continue;
				ctx.save();
				ctx.beginPath();
				ctx.rect(m.x0, rect.y, Math.max(m.x1 - m.x0, 1), rect.h);
				ctx.clip();
				fillZone(z, MARK_ALPHA);
				ctx.restore();
			}
			ctx.globalAlpha = 1;
			const shrink = cell < 90 ? 0.8 : 1;
			for (const path of order) {
				const st = ROLE_STYLES[path.role] ?? ROLE_STYLES.other;
				// the run look (runLook.ts): the reference thin and gray, the measurement bold in teal
				const look = path.role === 'reference' ? RUN_REFERENCE : path.role === 'measured' ? RUN_MEASURED : null;
				const lineWidth = Math.max(1, (look?.width ?? st.width) * shrink);
				ctx.globalAlpha = path.alpha ?? 1;
				ctx.setLineDash([]);
				ctx.beginPath();
				let pen = false;
				const pts = path.pts;
				for (let i = 0; i < pts.length; i += 2) {
					const x = pts[i];
					const y = pts[i + 1];
					if (Number.isNaN(x) || Number.isNaN(y)) {
						pen = false;
						continue;
					}
					if (pen) ctx.lineTo(x, y);
					else ctx.moveTo(x, y);
					pen = true;
				}
				if (look?.halo && diag) {
					// a thin gap in the tile's own background parts the measurement from the reference
					ctx.strokeStyle = cssVar('--bg-3');
					ctx.lineWidth = lineWidth + 2.5 * shrink;
					ctx.stroke();
				}
				ctx.strokeStyle = look?.colorVar ? cssVar(look.colorVar) : strokeFor(path.role);
				ctx.lineWidth = lineWidth;
				ctx.stroke();
			}
			ctx.globalAlpha = 1;
			ctx.setLineDash([]);
			ctx.restore();

			ctx.strokeStyle = diag ? line3 : line1;
			ctx.lineWidth = diag ? 1.5 : 1;
			ctx.strokeRect(rect.x + 0.5, rect.y + 0.5, rect.w - 1, rect.h - 1);
			if (!p.cell.curves.length) {
				ctx.fillStyle = text2;
				ctx.font = `11px ${fontUi}`;
				ctx.textAlign = 'center';
				ctx.textBaseline = 'middle';
				ctx.fillText('waiting', rect.x + rect.w / 2, rect.y + rect.h / 2);
			}
		}

		// the cursor frequency across every cell
		if (cursorF !== null && cursorF >= xr.lo && cursorF <= xr.hi) {
			ctx.strokeStyle = cssVar('--plot-cursor');
			ctx.lineWidth = 1;
			ctx.beginPath();
			if (tiles) {
				for (const p of prepared) {
					const x = Math.round(p.rect.x + frac(cursorF, xr) * p.rect.w) + 0.5;
					ctx.moveTo(x, p.rect.y);
					ctx.lineTo(x, p.rect.y + p.rect.h);
				}
			} else {
				for (let c = 0; c < n; c++) {
					const x = Math.round(geom.x0 + c * (cell + geom.gap) + frac(cursorF, xr) * cell) + 0.5;
					ctx.moveTo(x, geom.y0);
					ctx.lineTo(x, geom.y0 + n * (cellH + geom.gap) - geom.gap);
				}
			}
			ctx.stroke();
		}

		// the selected and hovered cells
		const outline = (r: number, c: number, w: number, dash: number[]) => {
			const { x, y } = cellRect(geom, r, c);
			ctx.strokeStyle = text1;
			ctx.lineWidth = w;
			ctx.setLineDash(dash);
			ctx.strokeRect(x - 1.5, y - 1.5, cell + 3, cellH + 3);
			ctx.setLineDash([]);
		};
		if (selected) outline(selected.r, selected.c, 2, []);
		if (hover && (!selected || hover.r !== selected.r || hover.c !== selected.c)) outline(hover.r, hover.c, 1, [3, 2]);

		if (tiles) {
			drawTileNames(ctx, prepared, focus, text1, text2, fontUi);
			drawTileAxes(ctx, prepared, ticks, axisColor, fontMono, fontUi);
			drawMs = performance.now() - t0;
			return;
		}

		// names: rows on the left, columns on top; a pinned control carries a pin mark
		ctx.textBaseline = 'middle';
		const size = cell < 70 ? 11 : 12;
		for (let k = 0; k < n; k++) {
			const y = geom.y0 + k * (cellH + geom.gap) + cellH / 2;
			const x = geom.x0 + k * (cell + geom.gap) + cell / 2;
			const strong = focus && (focus.r === k || focus.c === k);
			ctx.font = `${strong ? 640 : 400} ${size}px ${fontUi}`;
			ctx.fillStyle = strong ? text1 : text2;
			ctx.textAlign = 'right';
			const pinW = pinned[k] ? 12 : 0;
			ctx.fillText(fit(ctx, labels[k], GUTTER.left - 12 - pinW), GUTTER.left - 8 - pinW, y);
			if (pinned[k]) pinMark(ctx, GUTTER.left - 14, y, text2);
			ctx.textAlign = 'center';
			ctx.fillText(fit(ctx, labels[k], cell - 4), x, GUTTER.top - 12);
		}

		// the shared frequency axis under the last row
		const yAxis = geom.y0 + n * (cellH + geom.gap) - geom.gap;
		ctx.fillStyle = axisColor;
		ctx.strokeStyle = axisColor;
		ctx.font = `10.5px ${fontMono}`;
		ctx.textAlign = 'center';
		ctx.textBaseline = 'top';
		for (let c = 0; c < n; c++) {
			const x0 = geom.x0 + c * (cell + geom.gap);
			let lastRight = -Infinity;
			for (const t of ticks) {
				const x = x0 + frac(t, xr) * cell;
				const label = formatTick(t);
				const w = ctx.measureText(label).width;
				if (x - w / 2 < lastRight + 4 || x < x0 - 1 || x > x0 + cell + 1) continue;
				ctx.beginPath();
				ctx.moveTo(x, yAxis);
				ctx.lineTo(x, yAxis + 3);
				ctx.stroke();
				ctx.fillText(label, x, yAxis + 5);
				lastRight = x + w / 2;
			}
		}
		ctx.textAlign = 'left';
		ctx.font = `11px ${fontUi}`;
		ctx.fillText('Hz', geom.x0 + n * (cell + geom.gap) - geom.gap + 4, yAxis + 5);
		drawMs = performance.now() - t0;
	}

	/** Each tile's name in the strip above it, a pinned control's with its pin mark. */
	function drawTileNames(ctx: CanvasRenderingContext2D, prepared: PreparedCell[], focus: { r: number; c: number } | null, text1: string, text2: string, fontUi: string) {
		ctx.textBaseline = 'middle';
		ctx.textAlign = 'left';
		for (const p of prepared) {
			const k = p.cell.r;
			const strong = focus?.r === k;
			ctx.font = `${strong ? 640 : 400} 11.5px ${fontUi}`;
			ctx.fillStyle = strong ? text1 : text2;
			const y = p.rect.y - TILE_TITLE / 2;
			const pinW = pinned[k] ? 12 : 0;
			if (pinned[k]) pinMark(ctx, p.rect.x + 4, y, text2);
			ctx.fillText(fit(ctx, labels[k], p.rect.w - 4 - pinW), p.rect.x + 2 + pinW, y);
		}
	}

	/** The frequency axis under the lowest tile of each column. */
	function drawTileAxes(ctx: CanvasRenderingContext2D, prepared: PreparedCell[], ticks: number[], axisColor: string, fontMono: string, fontUi: string) {
		const lowest = new Map<number, PreparedCell>();
		for (const p of prepared) {
			const held = lowest.get(p.rect.x);
			if (!held || p.rect.y > held.rect.y) lowest.set(p.rect.x, p);
		}
		ctx.fillStyle = axisColor;
		ctx.strokeStyle = axisColor;
		ctx.font = `10.5px ${fontMono}`;
		ctx.textAlign = 'center';
		ctx.textBaseline = 'top';
		let right = 0;
		for (const p of lowest.values()) {
			const yAxis = p.rect.y + p.rect.h;
			let lastRight = -Infinity;
			for (const t of ticks) {
				const x = p.rect.x + frac(t, xr) * p.rect.w;
				const label = formatTick(t);
				const w = ctx.measureText(label).width;
				if (x - w / 2 < lastRight + 4 || x < p.rect.x - 1 || x > p.rect.x + p.rect.w + 1) continue;
				ctx.beginPath();
				ctx.moveTo(x, yAxis);
				ctx.lineTo(x, yAxis + 3);
				ctx.stroke();
				ctx.fillText(label, x, yAxis + 5);
				lastRight = x + w / 2;
			}
			right = Math.max(right, p.rect.x + p.rect.w);
		}
		const last = [...lowest.values()].at(-1);
		if (last) {
			ctx.textAlign = 'left';
			ctx.font = `11px ${fontUi}`;
			ctx.fillText('Hz', right + 4 > width - 14 ? width - 14 : right + 4, last.rect.y + last.rect.h + 5);
		}
	}

	function pinMark(ctx: CanvasRenderingContext2D, x: number, y: number, color: string) {
		ctx.save();
		ctx.fillStyle = color;
		ctx.beginPath();
		ctx.arc(x, y - 2, 3, 0, Math.PI * 2);
		ctx.fill();
		ctx.fillRect(x - 0.6, y, 1.2, 5);
		ctx.restore();
	}

	function fit(ctx: CanvasRenderingContext2D, s: string, w: number): string {
		if (w <= 0) return '';
		if (ctx.measureText(s).width <= w) return s;
		let t = s;
		while (t.length > 1 && ctx.measureText(`${t}...`).width > w) t = t.slice(0, -1);
		return `${t}...`;
	}

	$effect(() => {
		void cells;
		void width;
		void height;
		void hover;
		void selected;
		void cursorF;
		void pinned;
		void drawH;
		void theme.version;
		schedule();
	});

	$effect(() => {
		if (!host) return;
		const measure = () => {
			width = host!.clientWidth;
			height = host!.clientHeight;
		};
		const obs = new ResizeObserver(measure);
		obs.observe(host);
		measure();
		return () => {
			obs.disconnect();
			if (frame) cancelAnimationFrame(frame);
		};
	});

	function pointAt(e: MouseEvent) {
		if (!canvas) return null;
		const r = canvas.getBoundingClientRect();
		return cellAtPoint(geom, e.clientX - r.left, e.clientY - r.top);
	}

	function onMove(e: MouseEvent) {
		const at = pointAt(e);
		hover = at ? { r: at.r, c: at.c } : null;
		if (at) cursorF = unfrac(at.fx, xr);
	}

	function onClick(e: MouseEvent) {
		const at = pointAt(e);
		if (!at) return;
		selected = { r: at.r, c: at.c };
		cursorF = unfrac(at.fx, xr);
		onopen?.(at.r, at.c);
	}

	function onKey(e: KeyboardEvent) {
		if (!n) return;
		const s = selected ?? { r: 0, c: 0 };
		const tile = (k: number) => ({ r: Math.min(n - 1, Math.max(0, k)), c: Math.min(n - 1, Math.max(0, k)) });
		const stepF = (by: number) => {
			const t = cursorF === null ? 0.5 : frac(cursorF, xr);
			cursorF = unfrac(Math.min(1, Math.max(0, t + by / Math.max(16, geom.cell))), xr);
		};
		switch (e.key) {
			case 'ArrowUp':
				selected = tiles ? tile(s.r - geom.cols) : { r: Math.max(0, s.r - 1), c: s.c };
				break;
			case 'ArrowDown':
				selected = tiles ? (s.r + geom.cols < n ? tile(s.r + geom.cols) : s) : { r: Math.min(n - 1, s.r + 1), c: s.c };
				break;
			case 'ArrowLeft':
				selected = tiles ? tile(s.r - 1) : { r: s.r, c: Math.max(0, s.c - 1) };
				break;
			case 'ArrowRight':
				selected = tiles ? tile(s.r + 1) : { r: s.r, c: Math.min(n - 1, s.c + 1) };
				break;
			case '[':
				stepF(e.shiftKey ? -10 : -1);
				break;
			case ']':
				stepF(e.shiftKey ? 10 : 1);
				break;
			case 'Enter':
				onopen?.(s.r, s.c);
				break;
			case 'p':
			case 'P':
				onpin?.(s.r);
				break;
			case 'PageDown':
				onscroll?.(1);
				break;
			case 'PageUp':
				onscroll?.(-1);
				break;
			default:
				return;
		}
		if (cursorF === null) cursorF = unfrac(0.5, xr);
		hover = null;
		e.preventDefault();
	}

	/** The grid as it stands, as an image on the clipboard. */
	const copyImage = async () => (canvas ? copyCanvas(canvas, plotBackground(canvas), undefined, 'matrix grid') : null);
</script>

<div class="grid" data-testid="matrix-grid" data-n={n} data-draw-ms={drawMs.toFixed(2)}>
	<div class="head">
	<div class="readout num" aria-live="polite" data-testid="grid-readout">
		{#if reading}
			<span class="who">{reading.name}</span>
			<span>{formatFixed(reading.f, 4)} Hz</span>
			{#each reading.parts as part, i (i)}<span class:val={i === 0}>{part}</span>{/each}
		{:else}
			<span class="dim">Point at a cell to read it; click it, or select it with the arrow keys and press Enter, to open it full size.</span>
		{/if}
	</div>
	{#if n}<CopyImage copy={copyImage} testid="grid-copy-image" what="grid" />{/if}
	</div>
	<div class="canvasbox" class:scrolls={tiles} bind:this={host}>
		<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
		<canvas
			bind:this={canvas}
			tabindex="0"
			aria-label={tiles
				? `The autospectra of ${counted(n, 'control')}, a tile each. Arrow keys select a tile, Enter opens it, P pins its control, Page Up and Page Down scroll.`
				: `Matrix grid of ${counted(n, 'control')}: spectra on the diagonal, ${off === 'csd' ? 'cross-spectrum magnitude off it' : 'coherence above and phase below'}. Arrow keys select a cell, Enter opens it, P pins its row, Page Up and Page Down scroll.`}
			data-testid="grid-canvas"
			onmousemove={onMove}
			onmouseleave={() => (hover = null)}
			onclick={onClick}
			onkeydown={onKey}
		></canvas>
	</div>
	<div class="legend" aria-hidden="true">
		<span><svg width="24" height="8"><line x1="0" y1="4" x2="24" y2="4" class="m" /></svg>measured</span>
		<span><svg width="24" height="8"><line x1="0" y1="4" x2="24" y2="4" class="r" /></svg>reference</span>
		{#if zoned}
			<span><i class="zone warning"></i>alarm to abort</span>
			<span><i class="zone over"></i>above abort</span>
			<span><i class="zone under"></i>below abort</span>
			<span><i class="mark over"></i><i class="mark under"></i>line past abort</span>
		{:else if drawn}
			<span data-testid="grid-no-limits">No alarm or abort limits come with these spectra, so no line is marked.</span>
		{/if}
		<span class="sep">{tiles ? "Each control's autospectrum; the cross terms are off." : off === 'csd' ? 'Off the diagonal: cross-spectrum magnitude' : 'Above the diagonal: coherence, 0 to 1. Below: phase, -180 to 180 deg.'}</span>
	</div>
</div>

<style>
	.grid {
		display: flex;
		flex-direction: column;
		height: 100%;
		min-height: 280px;
		padding: var(--sp-2);
		background: var(--bg-plot);
		border: 1px solid var(--line-1);
		border-radius: var(--radius-md);
	}

	.head {
		display: flex;
		align-items: flex-start;
		gap: var(--sp-2);
	}

	/* One line of a fixed height whatever it says, so the grid under it stays where it is as
	   the cursor moves between cells; what does not fit is cut short, the cell's name last. */
	.readout {
		flex: 1;
		min-width: 0;
		display: flex;
		flex-wrap: nowrap;
		gap: 0 12px;
		height: 22px;
		padding: 0 4px 4px;
		overflow: hidden;
		font-size: var(--text-sm);
		line-height: 18px;
		white-space: nowrap;
		color: var(--text-2);
	}

	.readout span {
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		flex-shrink: 1;
	}

	.readout .who {
		flex-shrink: 0;
		max-width: 30%;
		font-family: var(--font-ui);
		font-weight: var(--weight-strong);
		color: var(--text-1);
	}

	.readout .val {
		color: var(--text-1);
	}

	.readout .dim {
		font-family: var(--font-ui);
		color: var(--text-3);
	}

	.canvasbox {
		position: relative;
		flex: 1;
		min-height: 0;
	}

	.canvasbox.scrolls {
		overflow-y: auto;
		overflow-x: hidden;
	}

	canvas {
		position: absolute;
		inset: 0;
		display: block;
		cursor: crosshair;
	}

	canvas:focus-visible {
		outline: 2px solid var(--focus);
		outline-offset: 1px;
	}

	.legend {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 4px 14px;
		padding: 4px 4px 0;
		font-size: var(--text-xs);
		color: var(--text-2);
	}

	.legend span {
		display: inline-flex;
		align-items: center;
		gap: 5px;
	}

	.legend line {
		stroke-width: 1.6;
	}

	.legend .m {
		stroke: var(--series-run-measured);
		stroke-width: 2;
	}

	.legend .r {
		stroke: var(--series-run-reference);
		stroke-width: 1.25;
	}

	/* the zones and marks in ZONE_COLORS at their canvas strengths (runLook.ts) */
	.legend i {
		display: inline-block;
		width: 16px;
		height: 9px;
	}

	.legend .zone.warning {
		background: rgb(217 164 65 / 0.3);
	}

	.legend .zone.over {
		background: rgb(214 69 61 / 0.3);
	}

	.legend .zone.under {
		background: rgb(61 127 214 / 0.3);
	}

	.legend .mark {
		width: 6px;
	}

	.legend .mark.over {
		background: rgb(214 69 61 / 0.7);
	}

	.legend .mark.under {
		background: rgb(61 127 214 / 0.7);
	}

	.legend .sep {
		color: var(--text-3);
	}
</style>
