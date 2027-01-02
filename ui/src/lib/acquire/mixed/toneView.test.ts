import { describe, expect, it } from 'vitest';
import type { SpectrumView } from '$lib/protocol/types';
import { toneView } from './toneView';

const line = (name: string, x: number[], y: number[]) => ({ name, role: 'reference' as const, x: Float64Array.from(x), y: Float64Array.from(y), shape: 'line' as const });
const tones = (...series: ReturnType<typeof line>[]): SpectrumView => ({
	view: 'spectrum',
	title: 'Tones',
	x: { label: 'Frequency', unit: 'Hz', scale: 'log' },
	y: { label: 'Amplitude', unit: 'g', scale: 'log' },
	series
});

describe('the Tone Amplitudes preview', () => {
	it('opens wider than the tones when one stands still, so its marker is not on the edge', () => {
		const t = toneView([tones(line('Tone 1', [120], [1]), line('Tone 2', [200, 400], [1, 2]))])!;
		expect(Array.from(t.view.series[0].x)).toEqual([120, 120]);
		expect(Array.from(t.view.series[1].x)).toEqual([200, 400]);
		expect(t.view.x_home![0]).toBeLessThan(120);
		expect(t.view.x_home![1]).toBeGreaterThan(400);
		expect(t.y![0]).toBeLessThan(1);
		expect(t.y![1]).toBeGreaterThan(2);
	});

	it('leaves swept tones to the plot, and shows nothing without a tone', () => {
		const swept = tones(line('Tone 1', [200, 400], [1, 2]));
		expect(toneView([swept])).toEqual({ view: swept, y: null });
		expect(toneView([tones()])).toBeNull();
		expect(toneView([])).toBeNull();
	});
});
