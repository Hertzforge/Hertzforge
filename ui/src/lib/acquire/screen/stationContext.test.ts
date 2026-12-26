import { describe, expect, it } from 'vitest';
import { headerStation, softeningWords } from './stationContext';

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

describe('softeningWords', () => {
	it('says the plant softens, how many modes and by how much', () => {
		const said = softeningWords({ ...sim, softening: { modes: 25, fraction: 0.16 } });
		expect(said?.text).toBe('Softening Structure');
		expect(said?.title).toBe("The simulated structure softens: 25 modes fall in frequency with level, by up to 16 %.");
		expect(softeningWords({ ...sim, softening: { modes: 1, fraction: 0.07 } })?.title).toContain('one mode falls in frequency with level, by up to 7 %');
	});
	it('says nothing of a linear plant or of hardware', () => {
		expect(softeningWords(sim)).toBeNull();
		expect(softeningWords(ni)).toBeNull();
		expect(softeningWords(undefined)).toBeNull();
		expect(softeningWords(null)).toBeNull();
	});
});
