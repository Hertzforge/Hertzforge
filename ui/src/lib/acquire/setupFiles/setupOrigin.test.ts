import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { canonical } from '../mimo/mimoSetup';
import type { SetupOrigin } from './setupFile';
import { SetupOriginState } from './setupOrigin.svelte';

const seeded = (module: string) => JSON.parse(readFileSync(resolve(process.cwd(), `../schema/golden/seeds/${module}.json`), 'utf8')).config as Record<string, unknown>;

describe('whether a seeded setup was edited', () => {
	it.each(['random', 'mimo_sine'])('is no for %s read back from the service with a last digit off, and yes for any edit', (module) => {
		const config = { ...seeded(module), level: 21.869955166548078 };
		let now: unknown = config;
		const origin = new SetupOriginState(() => canonical(now));
		origin.set({ kind: 'seed', object: 'Floor Spec' } as unknown as SetupOrigin, canonical(config));
		expect(origin.edited).toBe(false);
		now = { ...config, level: 21.86995516654808 };
		expect(origin.edited).toBe(false);
		for (const edit of [{ level: 21.8699552 }, { level: null }, { title: 'Another' }, { added: 1 }]) {
			now = { ...config, ...edit };
			expect(origin.edited, JSON.stringify(edit)).toBe(true);
		}
	});

	it('is no when the drive limits it asks for are typed, and yes when a limit it had is changed', () => {
		const config = { title: 'T', limits: { drive_vpk_ceiling: null as number | null, drive_vpk_abort: null as number | null, peak_accel_g: null as number | null } };
		let now: unknown = config;
		const origin = new SetupOriginState(() => canonical(now));
		origin.set({ kind: 'seed', object: 'Floor Spec' } as unknown as SetupOrigin, canonical(config));
		now = { ...config, limits: { ...config.limits, drive_vpk_ceiling: 8, drive_vpk_abort: 10 } };
		expect(origin.edited).toBe(false);
		now = { ...config, limits: { ...config.limits, drive_vpk_ceiling: 8, drive_vpk_abort: 10, peak_accel_g: 50 } };
		expect(origin.edited).toBe(true);
		const given = { ...config, limits: { ...config.limits, drive_vpk_ceiling: 5, drive_vpk_abort: 6 } };
		origin.set({ kind: 'seed', object: 'Floor Spec' } as unknown as SetupOrigin, canonical(given));
		now = { ...given, limits: { ...given.limits, drive_vpk_ceiling: 8 } };
		expect(origin.edited).toBe(true);
	});
});
