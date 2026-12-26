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
});
