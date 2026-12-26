import { describe, expect, it } from 'vitest';
import { unitsLong, unitsSaid } from './unitNames';

describe('the name of a system of units', () => {
	it('says which it is, and how acceleration is read in it', () => {
		// hertzforge/units.py, in its order
		const names = ['m-kg-N-s', 'mm-kg-N-s', 'in-slinch-lbf-s', 'ft-slug-lbf-s'];
		expect(names.map(unitsSaid)).toEqual(['SI', 'SI in mm', 'US', 'US in ft']);
		expect(names.map((name) => unitsSaid(`${name} (g)`))).toEqual(['SI, acceleration in g', 'SI in mm, acceleration in g', 'US, acceleration in g', 'US in ft, acceleration in g']);
	});

	it('has the units it is made of in its long form, and is itself where it is not known', () => {
		expect(unitsLong('in-slinch-lbf-s (g)')).toBe('US, acceleration in g: in, slinch, lbf, s');
		expect([unitsSaid('cm-g-dyn-s'), unitsLong('cm-g-dyn-s'), unitsSaid('')]).toEqual(['cm-g-dyn-s', 'cm-g-dyn-s', '']);
	});
});
