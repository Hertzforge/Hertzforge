// @vitest-environment node
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { TEST_TYPES } from '$lib/acquire/testTypes.svelte';
import { fuzzyMatch, listRank } from './fuzzy';

describe('the search box', () => {
	it('opens each test type a person can choose, and "series" finds the board', () => {
		const source = readFileSync(fileURLToPath(new URL('./CommandPalette.svelte', import.meta.url)), 'utf-8');
		// Once: a list with one id twice does not open.
		expect(source.split('app.tests.types').length).toBe(2);
		expect(source.split('id: `test:').length).toBe(2);
		const series = TEST_TYPES.find((t) => t.id === 'series')!;
		expect(series.ready).toBe(true);
		expect(fuzzyMatch('series', `Open ${series.title}`)).not.toBeNull();
	});

	it('keeps the board in sight while another test runs and it cannot open', () => {
		const rank = (title: string, disabled = false) => listRank(fuzzyMatch('series', title)!.score, disabled);
		const board = rank(`Open ${TEST_TYPES.find((t) => t.id === 'series')!.title}`, true);
		expect(board).toBeLessThan(rank('Report of a Test Series'));
		expect(board).toBeGreaterThan(rank('Reconnect Services'));
		expect(board).toBeGreaterThan(rank('Slide Coordinate System'));
	});
});
