import { describe, expect, it } from 'vitest';
import type { MimoStatus } from '$lib/protocol/mimo';
import { summaries } from '$lib/viz/heatmap';
import { errorOfRows, mimoLevelStatus } from './words';

describe('the MIMO level card words', () => {
	it('says an applied setup is ready to start, not that it is not applied', () => {
		const s = (state: string) => ({ state, phase: 'idle' }) as unknown as MimoStatus;
		expect(mimoLevelStatus(s('unconfigured')).text).toBe('Setup not applied');
		expect(mimoLevelStatus(s('configured')).text).toBe('Set up, not started');
	});
});

describe('the error map', () => {
	it("gives each control the service's rms error, the figure on the level card, not one worked out from the columns drawn", () => {
		const status = { shape: { labels: ['104Z+', '101Z+', '103Z+'] }, control_error_db: [0.77, 1.91, 2.12] } as unknown as MimoStatus;
		const given = errorOfRows(['101Z+', '103Z+', 'Roll'], status);
		expect(given).toEqual([1.91, 2.12, null]);
		const map = { rows: 2, cols: 2, values: new Float32Array([3, -3, 1, 1]), bands: [] };
		expect(summaries(map, 'error', given).map((x) => x.rms)).toEqual([1.91, 2.12]);
		expect(summaries(map, 'error', errorOfRows(['101Z+', '103Z+'], null)).map((x) => x.rms)).toEqual([3, 1]);
	});
});
