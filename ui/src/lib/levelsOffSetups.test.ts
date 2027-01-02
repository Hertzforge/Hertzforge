/**
 * Alarms and aborts switched off at a level: every test type's setup carries them to the control
 * service and back, and the schedule shows them.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import LevelOffNow from './acquire/LevelOffNow.svelte';
import ScheduleEditor from './acquire/ScheduleEditor.svelte';
import * as mmix from './acquire/mimomixed/mmixSetup';
import * as ms from './acquire/mimoshock/msSetup';
import * as msine from './acquire/mimosine/msineSetup';
import * as mtwr from './acquire/mimotwr/mtwrSetup';
import * as mixed from './acquire/mixed/mixedSetup';
import { defaultSetup, fromConfig, toConfig } from './acquire/setup';
import * as shock from './acquire/shock/shockSetup';
import * as sine from './acquire/sine/sineSetup';
import * as srs from './acquire/srs/srsSetup';
import * as twr from './acquire/twr/twrSetup';
import type { LevelOff } from './acquire/levelsOff';

const OFF: LevelOff[] = [{ alarms_off: true, aborts_off: true }, { aborts_off: true }];
const SENT = { alarms_off_db: [-12], aborts_off_db: [-12, -9] };
const none = null as never;
const onRows = (levels: LevelOff[]) => OFF.forEach((o, i) => Object.assign(levels[i], o));
/** The first function of `m` named `default...`. */
const start = (m: object) => (Object.entries(m).find(([k, v]) => /^default\w*(Draft|Setup)$|^new\w*Draft$/.test(k) && typeof v === 'function')![1] as () => never)();

/** For each test type: a draft with the two levels switched off, what it sends, and that opened and sent again. */
const TYPES: Record<string, () => [object, object]> = {
	random: () => {
		const d = defaultSetup();
		onRows(d.schedule.levels);
		const c = toConfig(d);
		return [c.schedule, toConfig(fromConfig(c)).schedule];
	},
	mixed: () => {
		const d = start(mixed) as ReturnType<typeof mixed.fromMixedConfig>;
		onRows(d.schedule.levels);
		const laws = { floor: null, tones: null };
		const c = mixed.toMixedConfig(d, laws);
		return [c.schedule, mixed.toMixedConfig(mixed.fromMixedConfig(c), laws).schedule];
	},
	sine: () => {
		const d = start(sine) as ReturnType<typeof sine.fromSineConfig>;
		onRows(d.schedule.off);
		const c = sine.toSineConfig(d, none);
		return [c.schedule!, sine.toSineConfig(sine.fromSineConfig(c), none).schedule!];
	},
	shock: () => {
		const d = start(shock) as ReturnType<typeof shock.fromShockConfig>;
		onRows(d.schedule.levels);
		const c = shock.toShockConfig(d, none);
		return [c.schedule, shock.toShockConfig(shock.fromShockConfig(c), none).schedule];
	},
	srs: () => {
		const d = start(srs) as ReturnType<typeof srs.fromSrsConfig>;
		onRows(d.schedule.levels);
		const c = srs.toSrsConfig(d, none);
		return [c.schedule, srs.toSrsConfig(srs.fromSrsConfig(c), none).schedule];
	},
	twr: () => {
		const d = start(twr) as ReturnType<typeof twr.fromTwrConfig>;
		onRows(d.schedule.off);
		const c = twr.toTwrConfig(d, none);
		return [c.schedule!, twr.toTwrConfig(twr.fromTwrConfig(c), none).schedule!];
	},
	mimo_sine: () => {
		const d = start(msine) as ReturnType<typeof msine.fromMsineConfig>;
		onRows(d.schedule.off);
		const c = msine.toMsineConfig(d, none);
		return [c.schedule!, msine.toMsineConfig(msine.fromMsineConfig(c), none).schedule!];
	},
	mimo_twr: () => {
		const d = start(mtwr) as ReturnType<typeof mtwr.fromMtwrConfig>;
		onRows(d.ladder.off);
		const c = mtwr.toMtwrConfig(d, none);
		return [c.ladder!, mtwr.toMtwrConfig(mtwr.fromMtwrConfig(c), none).ladder!];
	}
};

describe('levels switched off in a setup', () => {
	for (const [name, both] of Object.entries(TYPES))
		it(`${name}: are sent, and come back as they were`, () => {
			for (const schedule of both()) {
				expect(schedule).toMatchObject(SENT);
				expect(schedule).not.toHaveProperty('off');
			}
		});

	it('MIMO Shock sends its aborts alone', () => {
		const d = start(ms) as ReturnType<typeof ms.fromMsConfig>;
		d.schedule.off[0].aborts_off = true;
		const c = ms.toMsConfig(d, none);
		expect(c.schedule).toMatchObject({ aborts_off_db: [-12] });
		expect(ms.fromMsConfig(c).schedule.off[0]).toEqual({ aborts_off: true });
	});

	it('MIMO Mixed Mode opens its rungs with their switches', () => {
		const d = start(mmix) as ReturnType<typeof mmix.fromMmixConfig>['draft'];
		onRows(d.schedule.levels);
		const c = mmix.toMmixConfig(d, null, { floor: null, tones: null });
		expect(c.schedule).toMatchObject(SENT);
	});
});

describe('the schedule and the run', () => {
	const setup = defaultSetup();
	const drawn = () => render(ScheduleEditor, { props: { acq: { setup, locked: false, fieldErrors: {} } } }).body;

	it('says which levels are off and what stays on, and warns at full level', () => {
		expect(drawn()).not.toContain('levels-off-note');
		onRows(setup.schedule.levels);
		expect(drawn()).toContain('Alarms off at -12 dB. Aborts off at -12 and -9 dB.');
		expect(drawn()).toContain("each channel's own abort");
		expect(drawn()).not.toContain('off at full level');
		setup.schedule.levels.at(-1)!.aborts_off = true;
		expect(drawn()).toContain('The aborts on the control are off at full level.');
	});

	it('says it during a run only at a level that is off', () => {
		const at = (level_db: number, state = 'running') => render(LevelOffNow, { props: { run: { state, levels_db: [-12, -9, 0], aborts_off_db: [-12], level_db } as never } }).body;
		expect(at(-12)).toContain('Aborts off at this level');
		expect(at(-9)).not.toContain('off at this level');
		expect(at(-12, 'finished')).not.toContain('off at this level');
	});
});
