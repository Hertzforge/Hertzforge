import { describe, expect, it } from 'vitest';
import { headerStation } from './stationContext';

const sim = { source: 'SIM', cls: 'sim' } as const;
const ni = { source: 'HARDWARE', cls: 'ni_real' } as const;

describe('headerStation', () => {
	it('names the live run station while a run is live', () => {
		expect(headerStation(true, sim, ni)).toEqual(sim);
	});
	it('names the station the next run drives once none is live', () => {
		expect(headerStation(false, sim, ni)).toEqual(ni);
	});
	it('keeps the run station where nothing provides the next one, or it is not known yet', () => {
		expect(headerStation(false, sim, undefined)).toEqual(sim);
		expect(headerStation(false, sim, null)).toEqual(sim);
	});
});
