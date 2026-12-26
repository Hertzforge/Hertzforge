import { afterEach, describe, expect, it } from 'vitest';
import { applyRows } from './tableHome';
import { valueWords, wordsOf } from './setupFiles/settingWords';
import { kinematicsWords } from './mixed/mixedWords';
import { tripFacts } from './words';
import { entryFor, readOut, setEntryUnits, withUnit } from './entryUnits.svelte';

afterEach(() => setEntryUnits({}));

describe('the unit a setup mass is typed in', () => {
	it('is kilograms under a metric system, and what is typed becomes pounds', () => {
		setEntryUnits({ mass: { unit: 'kg', to_si: 1 } });
		const mass = entryFor('lb')!;
		expect(mass.unit).toBe('kg');
		expect(10 * mass.toWire).toBeCloseTo(22.0462, 4);
	});
	it('takes velocities and displacements the same way, and keeps what follows the unit', () => {
		setEntryUnits({ velocity: { unit: 'm/s', to_si: 1 }, length: { unit: 'm', to_si: 1 } });
		expect(entryFor('in/s pk')!.unit).toBe('m/s pk');
		expect(1.27 * entryFor('in/s')!.toWire).toBeCloseTo(50, 9);
		expect(0.0127 * entryFor('mil')!.toWire).toBeCloseTo(500, 9);
		expect(withUnit(50, 'in/s')).toBe('1.27 m/s');
		setEntryUnits({ velocity: { unit: 'in/s', to_si: 0.0254 }, length: { unit: 'in', to_si: 0.0254 } });
		expect(entryFor('in/s')).toBeNull();
		expect(withUnit(500, 'mil')).toBe('500 mil');
	});
	it('is what the lists of a restored table and of a seed say too', () => {
		setEntryUnits({ velocity: { unit: 'm/s', to_si: 1 }, length: { unit: 'm', to_si: 1 }, mass: { unit: 'kg', to_si: 1 } });
		const row = { index: 1, enabled: true, description: 'Base', role: 'control', units: 'g', sensitivity_mv_per_eu: 100, range_max: 50, polarity: 'positive', abort: { accel_g: 30, velocity_ips: 50, displacement_mil: 500 } } as never;
		expect(applyRows([row])[0].abort).toBe('30 g, 1.27 m/s, 0.0127 m');
		expect(`${wordsOf('max_velocity_ips')}: ${valueWords(50, 'max_velocity_ips')}`).toBe('largest velocity (m/s): 1.27');
		expect(valueWords({ moving_mass_lb: 100 })).toBe('moving mass (kg) 45.3592');
	});
	it('is what the numbers worked out from a setup are read in', () => {
		expect(readOut(50.1234, 'in/s pk')).toBe('50.12 in/s pk');
		setEntryUnits({ velocity: { unit: 'm/s', to_si: 1 }, length: { unit: 'm', to_si: 1 } });
		expect(readOut(50, 'in/s pk')).toBe('1.27 m/s pk');
		expect(kinematicsWords({ peak_accel_g: 10, peak_velocity_ips: 50, peak_disp_pp_in: 1 } as never)).toBe('10 g, 1.27 m/s, 0.0254 m pk-pk');
		expect(tripFacts({ kind: 'kinematic', axis: 'velocity', value: 60, limit: 50, at_level_db: 0, at_loop: 3 } as never).slice(0, 3).map((f) => f.value)).toEqual(expect.arrayContaining(['1.524 m/s']));
	});
	it('stays pounds under an inch or foot system, and a level keeps the unit of its channel', () => {
		setEntryUnits({ mass: { unit: 'slinch', to_si: 175.1268 }, acceleration: { unit: 'm/s²', to_si: 1 } });
		expect(entryFor('lb')).toBeNull();
		expect(entryFor('g')).toBeNull();
	});
});
