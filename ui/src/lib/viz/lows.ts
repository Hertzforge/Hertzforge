/**
 * The smallest values of a thinned series. Each point of one stands for an interval of the
 * original: `y` is the largest value in it and `y_min` the smallest. The pane's lines run along
 * `y`; what is here draws `y_min`.
 */
import type { SpectrumView } from '$lib/protocol/types';

/** A series as the pane draws it, by what its layer and its smallest values take. */
export interface LowSeries {
	series: SpectrumView['series'][number];
	index: number;
	style: { z: number; dash: readonly number[] };
	shown: boolean;
}

/**
 * Drawing order of the smallest values: low-z roles first, so the measured line stays on top. They
 * are drawn solid whatever the series' own line is, so those of a broken line, which the pane
 * draws over a solid one, go under it here: over it they would hide it.
 */
export function layerOrder<T extends Pick<LowSeries, 'index' | 'style'>>(styled: readonly T[]): T[] {
	const layer = ({ z, dash }: LowSeries['style']) => (z < 0 ? 0 : dash.length ? 1 : 2);
	return [...styled].sort((a, b) => layer(a.style) - layer(b.style) || a.style.z - b.style.z || a.index - b.index);
}

/** A view against time. Without its smallest values a thinned one shows the upper half alone. */
export function isTimeHistory(view: Pick<SpectrumView, 'link' | 'x'>): boolean {
	return view.link === 'time' || view.x.unit === 's';
}

/**
 * Draws the smallest values of every series shown, in the order its lines are drawn: a reference
 * drawn after the response it lies on would hide it. `band` fills from them to the largest;
 * otherwise a line runs along them, as wide as the line along the largest: the two are one trace.
 */
export function drawLows<T extends LowSeries>(
	ctx: Pick<CanvasRenderingContext2D, 'beginPath' | 'moveTo' | 'lineTo' | 'closePath' | 'fill' | 'stroke' | 'globalAlpha' | 'fillStyle' | 'strokeStyle' | 'lineWidth'>,
	styled: readonly T[],
	at: { x: (v: number) => number; y: (v: number) => number },
	{ band, logX, logY, width, color }: { band: boolean; logX: boolean; logY: boolean; width: (s: T) => number; color: (s: T) => string }
): void {
	for (const s of layerOrder(styled)) {
		const { x, y, y_min: lows } = s.series;
		if (!s.shown || !lows) continue;
		const n = Math.min(x.length, y.length, lows.length);
		const keep = (i: number) => Number.isFinite(x[i]) && (!logX || x[i] > 0) && Number.isFinite(y[i]) && Number.isFinite(lows[i]) && (!logY || lows[i] > 0);
		const idx: number[] = [];
		for (let i = 0; i < n; i++) if (keep(i)) idx.push(i);
		if (idx.length < 2) continue;
		const along = (values: ArrayLike<number>) => idx.forEach((i, k) => (k === 0 ? ctx.moveTo(at.x(x[i]), at.y(values[i])) : ctx.lineTo(at.x(x[i]), at.y(values[i]))));
		ctx.beginPath();
		if (band) {
			along(y);
			for (let k = idx.length - 1; k >= 0; k--) ctx.lineTo(at.x(x[idx[k]]), at.y(lows[idx[k]]));
			ctx.closePath();
			ctx.globalAlpha = 0.3;
			ctx.fillStyle = color(s);
			ctx.fill();
			ctx.globalAlpha = 1;
		} else {
			along(lows);
			ctx.lineWidth = width(s);
			ctx.strokeStyle = color(s);
			ctx.stroke();
		}
	}
}
