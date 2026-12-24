// @vitest-environment node
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { TEST_TYPES } from '$lib/acquire/testTypes.svelte';
import { fuzzyMatch } from './fuzzy';

describe('the search box', () => {
	it('opens each test type a person can choose, and "series" finds the board', () => {
		const source = readFileSync(fileURLToPath(new URL('./CommandPalette.svelte', import.meta.url)), 'utf-8');
		expect(source).toContain('TEST_TYPES.filter((t) => t.ready)');
		const series = TEST_TYPES.find((t) => t.id === 'series')!;
		expect(series.ready).toBe(true);
		expect(fuzzyMatch('series', `Open ${series.title}`)).not.toBeNull();
	});
});
