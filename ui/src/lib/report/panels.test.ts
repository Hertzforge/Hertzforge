import { describe, expect, it } from 'vitest';
import type { View } from '$lib/protocol/types';
import { axesSaid } from './panels';

const plot = (label: string, unit: string | null): View =>
	({ view: 'spectrum', title: '', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label, unit, scale: 'log' }, series: [] }) as unknown as View;

describe('what a figure of small plots says it draws', () => {
	it('names the one unit all of them are in', () => {
		expect(axesSaid([plot('Acceleration', 'g²/Hz'), plot('Acceleration', 'g²/Hz')])).toBe('Acceleration (g²/Hz) against Frequency (Hz)');
	});
	it('names no one unit for plots in several', () => {
		expect(axesSaid([plot('Acceleration', 'g²/Hz'), plot('Peak acceleration', 'g')])).toBe("Level against Frequency (Hz); each plot's unit is in its title");
		expect(axesSaid([plot('Acceleration', 'g'), plot('Acceleration', 'rad/s²')])).toBe("Acceleration against Frequency (Hz); each plot's unit is in its title");
	});
	it('says nothing where nothing is plotted', () => {
		expect(axesSaid([])).toBe('');
	});
});
