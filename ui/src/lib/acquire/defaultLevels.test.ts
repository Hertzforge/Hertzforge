/**
 * The Default Levels: what a new setup of each test type starts with, what a setup already made
 * keeps, and what the setting refuses.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { defaultLevels, keepDefaultLevels, levelsProblem, parseLevels, replacedByDefault, STANDARD_LEVELS } from './defaultLevels.svelte';
import { defaultMimoSetup } from './mimo/mimoSetup';
import { defaultMixedSetup } from './mixed/mixedSetup';
import { defaultMmixSetup } from './mimomixed/mmixSetup';
import { defaultMsSetup } from './mimoshock/msSetup';
import { defaultMsineSetup } from './mimosine/msineSetup';
import { defaultMtwrSetup, fromMtwrConfig } from './mimotwr/mtwrSetup';
import { defaultSetup, fromConfig, toConfig } from './setup';
import { defaultShockSetup } from './shock/shockSetup';
import { defaultSineSetup, fromSineConfig, toSineConfig } from './sine/sineSetup';
import { defaultSrsSetup } from './srs/srsSetup';
import { AcquireState } from './store.svelte';
import { defaultTwrSetup, fromTwrConfig, toTwrConfig } from './twr/twrSetup';

afterEach(() => {
	keepDefaultLevels([...STANDARD_LEVELS]);
	vi.unstubAllGlobals();
	vi.resetModules();
});

const dbs = (levels: { db: number }[]) => levels.map((l) => l.db);

/** The levels a new setup of each test type has. */
const made = (): Record<string, number[]> => ({
	random: dbs(defaultSetup().schedule.levels),
	mixed: dbs(defaultMixedSetup().schedule.levels),
	mimo: dbs(defaultMimoSetup().schedule.levels),
	mimoMixed: dbs(defaultMmixSetup().schedule.levels),
	shock: dbs(defaultShockSetup().schedule.levels),
	srs: dbs(defaultSrsSetup().schedule.levels),
	sine: defaultSineSetup().schedule.levels,
	twr: defaultTwrSetup().schedule.levels_db,
	mimoSine: defaultMsineSetup().schedule.levels,
	mimoShock: defaultMsSetup().schedule.levels_db,
	mimoTwr: defaultMtwrSetup().ladder.rungs_db
});

describe('a new setup', () => {
	it('of every test type starts at -12 dB and climbs 3 dB at a time', () => {
		for (const [type, levels] of Object.entries(made())) expect([type, levels]).toEqual([type, [-12, -9, -6, -3, 0]]);
	});

	it('takes the levels a test house set, with the last held for the full level time', () => {
		expect(keepDefaultLevels([-6, -4.5, -3, -1.5, 0])).toBeNull();
		for (const [type, levels] of Object.entries(made())) expect([type, levels]).toEqual([type, [-6, -4.5, -3, -1.5, 0]]);
		expect(defaultSetup().schedule.levels.map((l) => l.dwell_s)).toEqual([30, 30, 30, 30, 0]);
		expect([defaultShockSetup().schedule.start_db, defaultSrsSetup().schedule.start_db, defaultMsineSetup().schedule.start_db, defaultSineSetup().schedule.start_db]).toEqual([-6, -6, -6, -6]);
	});

	it('is a list of its own: editing its levels leaves the default as it was', () => {
		defaultTwrSetup().schedule.levels_db.push(3);
		defaultSetup().schedule.levels[0].db = -30;
		expect(defaultLevels()).toEqual([...STANDARD_LEVELS]);
	});
});

describe('a setup already made', () => {
	it('keeps its own levels when it is opened', () => {
		const saved = toConfig(defaultSetup());
		saved.schedule.levels = [{ db: -10, dwell_s: 5 }, { db: 0 }];
		keepDefaultLevels([-3, 0]);
		expect(dbs(fromConfig(saved).schedule.levels)).toEqual([-10, 0]);
		const sine = toSineConfig(defaultSineSetup(), null);
		sine.schedule!.levels_db = [-12, -6, 0];
		expect(fromSineConfig(sine).schedule.levels).toEqual([-12, -6, 0]);
	});

	it('that names no levels has the ones the service gives it, not the ones set here', () => {
		const { levels_db: _, ...schedule } = toTwrConfig(defaultTwrSetup(), null).schedule!;
		keepDefaultLevels([-3, 0]);
		expect(fromTwrConfig({ ...toTwrConfig(defaultTwrSetup(), null), schedule }).schedule.levels_db).toEqual([...STANDARD_LEVELS]);
		const { levels_db: __, ...ladder } = toSineConfig(defaultSineSetup(), null).schedule!;
		expect(fromSineConfig({ ...toSineConfig(defaultSineSetup(), null), schedule: ladder }).schedule.levels).toEqual([...STANDARD_LEVELS]);
		expect(fromMtwrConfig({ title: '', channels: [] } as never).ladder.rungs_db).toEqual([...STANDARD_LEVELS]);
	});
});

describe('putting the defaults in a setup', () => {
	it('keeps the dwell of a level that stays, and gives a new one that of the first', () => {
		const levels = [{ db: -12, dwell_s: 60 }, { db: -6, dwell_s: 45 }, { db: 0, dwell_s: 0 }];
		expect(replacedByDefault(levels)).toEqual([
			{ db: -12, dwell_s: 60 },
			{ db: -9, dwell_s: 60 },
			{ db: -6, dwell_s: 45 },
			{ db: -3, dwell_s: 60 },
			{ db: 0, dwell_s: 0 }
		]);
		expect(replacedByDefault([{ db: 0, dwell_s: 0 }])[0]).toEqual({ db: -12, dwell_s: 30 });
	});
});

describe('the setting', () => {
	const acquire = () => new AcquireState(new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({}), 1) }), { name: 'Shell', session: null, local: null });

	it('reaches a Random setup nobody has changed yet, and no other', () => {
		const acq = acquire();
		expect(acq.setDefaultLevels([-6, -3, 0])).toBeNull();
		expect(dbs(acq.setup.schedule.levels)).toEqual([-6, -3, 0]);
		// and again: it is still as a new one is made
		acq.setDefaultLevels([-9, 0]);
		expect(dbs(acq.setup.schedule.levels)).toEqual([-9, 0]);
		acq.setup.breakpoints[0].psd_g2_hz = 0.02;
		acq.setDefaultLevels([-6, -3, 0]);
		expect(dbs(acq.setup.schedule.levels)).toEqual([-9, 0]);
	});

	it('refuses what is not a rising list at or under the test spec, and keeps what it had', () => {
		const acq = acquire();
		for (const [typed, words] of [
			['', 'Give at least one level.'],
			['-12, x, 0', 'Every level is a number, in dB.'],
			['-12, -12, 0', 'The levels rise from one to the next.'],
			['-6, 3', 'A default level is not above 0 dB, the test spec. Set a higher level in the test itself.'],
			['-90, 0', 'A level is at least -60 dB.']
		]) {
			expect(acq.setDefaultLevels(parseLevels(typed))).toBe(words);
			expect(levelsProblem(parseLevels(typed))).toBe(words);
		}
		expect(defaultLevels()).toEqual([...STANDARD_LEVELS]);
		expect(dbs(acq.setup.schedule.levels)).toEqual([...STANDARD_LEVELS]);
	});

	it('is kept across a restart, and what cannot be read back is the standard list', async () => {
		const m = new Map<string, string>();
		vi.stubGlobal('localStorage', { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) });
		const restarted = async () => {
			vi.resetModules();
			return (await import('./defaultLevels.svelte')).defaultLevels();
		};
		(await import('./defaultLevels.svelte')).keepDefaultLevels([-6, 0]);
		expect(await restarted()).toEqual([-6, 0]);
		for (const bad of ['{', '"x"', '[-6, 3]', '[null]', '[]']) {
			for (const k of m.keys()) m.set(k, bad);
			expect([bad, await restarted()]).toEqual([bad, [...STANDARD_LEVELS]]);
		}
	});
});
