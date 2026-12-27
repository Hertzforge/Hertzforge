import { describe, expect, it } from 'vitest';
import type { SpectrumView } from '$lib/protocol/types';
import { atWaveform, waveformHome } from './waveformHome';

const grid = (section_start: number, section_len: number, record_len = 65536, fs_hz = 4096) => ({ fs_hz, record_len, section_start, section_len });
const view = (end: number, unit = 's'): SpectrumView => ({ view: 'spectrum', title: 'Response', x: { label: 'Time', unit, scale: 'linear' }, y: { label: 'a', unit: 'g', scale: 'linear' }, series: [{ name: 'Response', role: 'measured', x: Float32Array.from([0, end]), y: Float32Array.from([0, 0]) }] }) as unknown as SpectrumView;

describe('the range a TWR time plot opens on', () => {
	it('is the waveform with its lead-in at both ends, whatever the padded record holds', () => {
		expect(waveformHome(grid(2048, 8192))).toEqual([0, 3]);
		expect(waveformHome(grid(2048, 40960))).toEqual([0, 11]);
		expect(waveformHome(grid(2048, 63000))).toEqual([0, 16]);
		expect(waveformHome(null)).toBeNull();
	});

	it('goes on a view of the whole record alone', () => {
		const home = waveformHome(grid(2048, 8192));
		expect(atWaveform(view(16), home).x_home).toEqual([0, 3]);
		expect(atWaveform(view(16000, 'ms'), home).x_home).toEqual([0, 3000]);
		for (const v of [view(2), view(1500, 'Hz')]) expect(atWaveform(v, home)).toBe(v);
		expect(atWaveform(view(16), null).x_home).toBeUndefined();
	});
});
