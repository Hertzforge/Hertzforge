/** The smallest values of a thinned time history: which views draw them, and what lies on top. */
import { describe, expect, it } from 'vitest';
import type { Series } from '$lib/protocol/types';
import { drawLows, isTimeHistory, layerOrder, type LowSeries } from './lows';
import { seriesLooks } from './roles';

const thinned = (name: string, role: Series['role'], low: number): Series => ({ name, role, x: Float64Array.from([0, 1]), y: Float64Array.from([1, 1]), y_min: Float64Array.from([low, low]) });
/** As the service sends a replication: the response, then the target it lies on. */
const SERIES = [thinned('Response', 'measured', -0.61), thinned('Target', 'reference', -0.62)];
const styled = (): LowSeries[] => seriesLooks(SERIES).map((look, index) => ({ series: SERIES[index], index, style: look.style, shown: true }));

function drawn(lines: LowSeries[], band: boolean) {
	const out: string[] = [];
	const ys: number[] = [];
	const put = (_x: number, y: number) => void ys.push(y);
	const ctx = { globalAlpha: 1, fillStyle: '', strokeStyle: '', lineWidth: 0, beginPath: () => void (ys.length = 0), moveTo: put, lineTo: put, closePath() {}, fill: () => out.push(`${ctx.fillStyle} ${ys}`), stroke: () => out.push(`${ctx.strokeStyle} ${ys}`) };
	drawLows(ctx, lines, { x: (v) => v, y: (v) => v }, { band, logX: false, logY: false, width: () => 1, color: (s) => s.series.name });
	return out;
}

describe('the smallest values of a thinned series', () => {
	it("draws the response's over the target's, though the target is sent last", () => {
		expect(drawn(styled(), false)).toEqual(['Target -0.62,-0.62', 'Response -0.61,-0.61']);
		expect(drawn(styled(), true)).toEqual(['Target 1,1,-0.62,-0.62', 'Response 1,1,-0.61,-0.61']);
		expect(layerOrder(styled()).map((s) => s.series.name)).toEqual(['Target', 'Response']);
	});

	it('leaves out a series that is hidden, or that was not thinned', () => {
		const [response, target] = styled();
		expect(drawn([{ ...response, shown: false }, target], false)).toEqual(['Target -0.62,-0.62']);
		expect(drawn([response, { ...target, series: { ...target.series, y_min: undefined } }], false)).toEqual(['Response -0.61,-0.61']);
	});

	it('takes a view against time for a time history without being told, and a spectrum not', () => {
		const x = (unit: string) => ({ label: '', unit, scale: 'linear' as const });
		expect(isTimeHistory({ link: 'time', x: x('ms') })).toBe(true);
		expect(isTimeHistory({ x: x('s') })).toBe(true);
		expect(isTimeHistory({ link: 'frequency', x: x('Hz') })).toBe(false);
	});
});
