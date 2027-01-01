/**
 * The test spec scaled up or down: what the panel shows before and after, what is kept in the
 * setup, and the mark of a spec or a level that the scale takes over the original.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { AppliedScale, RandomState } from '$lib/protocol/types';
import SpecScale from './acquire/SpecScale.svelte';
import { levelAboveSpec } from './acquire/aboveSpec';
import LevelCard from './acquire/display/LevelCard.svelte';
import { defaultSetup, fromConfig, localErrors, toConfig, type SpecScaleDraft } from './acquire/setup';

const NAME = 'Above Test Spec';

const applied = (db: number): AppliedScale => ({ by: 'g_rms', value: 2, db, spec_grms_g: 6.06, grms_g: 12.12, rows: [{ freq_hz: 20, spec_g2_hz: 0.01, g2_hz: 0.04 }], message: 'Scaled 2x on g RMS (+6.02 dB): 12.12 g RMS, where the test spec is 6.06 g RMS.' });

describe('a scaled test spec', () => {
	const panel = (scale: Partial<SpecScaleDraft>, done: AppliedScale | null, fieldWarnings = {}) => {
		const setup = defaultSetup();
		Object.assign(setup.scale, scale);
		return render(SpecScale, { props: { acq: { setup, locked: false, fieldErrors: {}, fieldWarnings, derived: done ? ({ scale: done } as never) : null } } }).body;
	};

	it('is shown before and after, whole and row by row, and marked over the original', () => {
		const html = panel({ how: 'multiplier', multiplier: 2 }, applied(6.021), { 'profile.scale.value': ['the warning'] });
		for (const said of ['>6.060 g RMS<', '>12.12 g RMS<', '0.01 g²/Hz', '0.04 g²/Hz', 'the warning', NAME]) expect(html).toContain(said);
		expect(html).toContain('2x on g RMS is +6 dB');
		expect(panel({ how: 'multiplier', on: 'psd' }, null)).toContain('2x on PSD is +3 dB');
	});

	it('is stated and not marked under the original', () => {
		const html = panel({ how: 'db', db: -3 }, applied(-3));
		expect(html).toContain('data-testid="scale-said"');
		expect(html).not.toContain(NAME);
		expect(panel({ how: 'none' }, applied(-3))).not.toContain('scale-said');
	});

	it('is kept in the setup beside the rows as they were entered', () => {
		const setup = defaultSetup();
		const rows = toConfig(setup).profile.breakpoints;
		expect(toConfig(setup).profile.scale).toBeUndefined();
		for (const [scale, kept] of [
			[{ how: 'multiplier', on: 'g_rms', multiplier: 2, db: 0 }, { by: 'g_rms', value: 2 }],
			[{ how: 'multiplier', on: 'psd', multiplier: 0.5, db: 0 }, { by: 'psd', value: 0.5 }],
			[{ how: 'db', on: 'g_rms', multiplier: 1, db: -3 }, { by: 'db', value: -3 }]
		] as const) {
			const config = toConfig({ ...setup, scale });
			expect(config.profile.scale).toEqual(kept);
			expect(config.profile.breakpoints).toEqual(rows);
			expect(fromConfig(config).scale).toEqual(scale);
		}
		expect(localErrors({ ...setup, scale: { ...setup.scale, how: 'db', db: NaN } })['profile.scale.value']).toBeDefined();
	});

	it('marks the levels it takes over the original', () => {
		expect([-12, -6, 0].map((l) => levelAboveSpec(l, 6))).toEqual([false, false, true]);
		expect([levelAboveSpec(1, -6), levelAboveSpec(0, -6), levelAboveSpec(-6.021, 6.021)]).toEqual([true, false, false]);
		const run = { run_id: 'r-1', state: 'running', phase: 'engaged', mode: 'auto', levels_db: [-9, -3, 0], spec_scale_db: 6, level_db: -9, end: null } as unknown as RandomState;
		const html = render(LevelCard, { props: { run, frame: null } }).body;
		expect(html).toContain('Test spec scaled +6 dB');
		expect(html.slice(html.indexOf('data-testid="level-ladder"')).split(/<li[^>]*>/).slice(1).map((li) => li.includes(NAME))).toEqual([false, true, true]);
	});
});
