/**
 * What the shell fills in for the tests that start from a Model Finder model, and for Model Finder,
 * as `schema/golden/shell_defaults.json` holds it. The control service's `plain_simulator_model`
 * walks from the one to the others with that file: a default changed here is walked again there.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, it } from 'vitest';
import type { ChannelRow } from '$lib/protocol/types';
import { breakpointParams, defaultMimoSetup } from '../mimo/mimoSetup';
import { defaultMixedSetup, toMixedConfig } from '../mixed/mixedSetup';
import { defaultSetup, toConfig } from '../setup';
import { defaultTwrSetup, toTwrConfig } from '../twr/twrSetup';
import { buildParams, defaultFinderSetup, finderChannels, fitLines, toFinderConfig } from './finderSetup';

const PATH = `${dirname(fileURLToPath(import.meta.url))}/../../../../../schema/golden/shell_defaults.json`;
const row = (index: number, role: ChannelRow['role']) => ({ index, role, enabled: true, description: `${role} ${index}`, units: 'g' }) as unknown as ChannelRow;

function finder(drives: number) {
	const rows = [row(1, 'control'), ...Array.from({ length: drives }, (_, k) => row(11 + k, 'drive'))];
	const d = defaultFinderSetup();
	fitLines(d, drives);
	const { estimation, levels } = toFinderConfig(d, rows, [{} as never]);
	return { estimation, levels, reference: buildParams(d, d.tests[0], finderChannels(rows, d).controls) };
}

it('are the ones the service walks from Model Finder to each test module', () => {
	const random = toConfig(defaultSetup());
	const mixed = toMixedConfig(defaultMixedSetup(), { floor: null, tones: null });
	const { identification } = toTwrConfig(defaultTwrSetup(), null);
	const mimo = defaultMimoSetup();
	const { grid, tables } = breakpointParams(mimo, ['control 1']);
	const filled = {
		model_finder: { one_drive: finder(1), several_drives: finder(4) },
		random: { profile: random.profile, acquisition: random.acquisition },
		mixed: { floor: (mixed.parts[0] as { breakpoints: unknown }).breakpoints, acquisition: mixed.acquisition },
		twr: { identification },
		mimo_random: { reference: { grid, tables }, estimation: mimo.estimation }
	};
	if (process.env.HERTZFORGE_WRITE_DEFAULTS) writeFileSync(PATH, `${JSON.stringify(filled, null, 1)}\n`);
	expect(filled).toEqual(JSON.parse(readFileSync(PATH, 'utf-8')));
});
