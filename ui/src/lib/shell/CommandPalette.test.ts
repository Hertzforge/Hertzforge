// @vitest-environment node
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import { TEST_TYPES } from '$lib/acquire/testTypes.svelte';
import { WORKSPACES } from '$lib/app/workspaces';
import CommandPalette from './CommandPalette.svelte';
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

	it('starts no run that no screen shows: a simulation is started on the test screens in Simulate', () => {
		const verb = { visible: true, reason: null };
		// everything a command asks before it is offered says yes, so one that is listed is listed as ready
		const app = {
			paletteOpen: true,
			specifyShown: true,
			catalog: null,
			control: { isOpen: true },
			analysis: { isOpen: true },
			project: { awaited: false, fileOff: null },
			sim: { canStart: true, runState: 'idle', profile: null, values: {} },
			tests: { types: TEST_TYPES, canChoose: () => true },
			workspaces: WORKSPACES,
			acquire: { connected: true, isController: true, actions: { abort: verb, stop: verb, apply: verb, arm: verb, start: verb, proceed: verb, reset: verb } }
		};
		const rows = [...render(CommandPalette as never, { props: { app } as never }).body.matchAll(/palette-row-([\w:-]+)/g)].map((m) => m[1]);
		expect(rows).toContain('ws:simulate');
		expect(rows).toContain('random:start');
		// the commands that act: each is the shell's own, or a run's whose screen is in Acquire & Control
		expect(rows.filter((id) => /^act:/.test(id) && !/^act:(new-project|project-details|retry|update|theme-\w+|pane-\w+)$/.test(id))).toEqual([]);
	});
});
