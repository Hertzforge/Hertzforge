/**
 * Levels above the test spec as they are drawn: striped, named in words, with what the level comes
 * to, in the schedule, on the run screen and in the question asked before the run.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { AboveSpec, RandomLiveHead, RandomState } from '$lib/protocol/types';
import AboveSpecDialog from './acquire/AboveSpecDialog.svelte';
import ScheduleEditor from './acquire/ScheduleEditor.svelte';
import LevelCard from './acquire/display/LevelCard.svelte';
import { didYouMean, levelAboveWords } from './acquire/aboveSpec';
import { defaultSetup } from './acquire/setup';
import type { AcquireState } from './acquire/store.svelte';

const NAME = 'Above Test Spec';
const rows = (html: string, open: RegExp) => html.split(open).slice(1);

describe('a level above the test spec', () => {
	const schedule = (levels: number[], fieldWarnings = {}) => {
		const setup = defaultSetup();
		setup.schedule.levels = levels.map((db) => ({ db, dwell_s: 10 }));
		return rows(render(ScheduleEditor, { props: { acq: { setup, locked: false, fieldErrors: {}, fieldWarnings } } }).body, /<tr[^>]*>/).slice(1);
	};

	it('is marked in the schedule alone among its levels, with what it comes to', () => {
		const said = '+3 dB is above the test spec: 8.56 g RMS, where the spec is 6.06 g RMS. Did you mean -3 dB?';
		const drawn = schedule([-6, 0, 3], { 'schedule.levels.2.db': [said] });
		expect(drawn.map((r) => r.includes(NAME)).slice(0, 2)).toEqual([false, false]);
		const over = drawn.slice(2).join('');
		expect(over).toContain(NAME);
		expect(over).toContain(said);
	});

	it('is marked while it is typed, before the service has said what it comes to', () => {
		expect(schedule([1.5]).join('')).toContain('+1.5 dB is above the test spec. Did you mean -1.5 dB?');
		expect(schedule([0]).join('')).not.toContain(NAME);
	});

	it('is worded with the sign and the digits that were typed', () => {
		expect(levelAboveWords(0.25)).toBe('+0.25 dB is above the test spec. Did you mean -0.25 dB?');
		expect(didYouMean({ db: 3 })).toBe('Did you mean -3 dB?');
	});

	it('stays marked on the run screen, in the ladder and at the level now', () => {
		const card = (level_db: number) => {
			const run = { run_id: 'r-1', state: 'running', phase: 'engaged', mode: 'auto', levels_db: [-3, 0, 3], level_db, end: null } as unknown as RandomState;
			const frame = { run_id: 'r-1', level_db, commanded_db: level_db, at_level_s: null, level_s: null, remaining_at_level_s: null, channels: [], alarms: [], reference_rms_g: 1, control_rms_g: 1, control_error_db: 0 } as unknown as RandomLiveHead;
			return render(LevelCard, { props: { run, frame } }).body;
		};
		const ladder = (html: string) => rows(html.slice(html.indexOf('data-testid="level-ladder"')), /<li[^>]*>/).map((li) => li.includes(NAME));
		expect(ladder(card(0))).toEqual([false, false, true]);
		expect(card(0)).not.toContain('data-testid="level-above"');
		expect(card(3)).toContain('data-testid="level-above"');
	});

	it('is asked about before the run with the result and the likely slip', () => {
		const ask: AboveSpec = { db: 3, spec_grms_g: 6.06, grms_g: 8.56, message: 'This run goes to 8.56 g RMS, 3 dB above the test spec of 6.06 g RMS.', question: 'Did you mean -3 dB?' };
		const dialog = (aboveSpecAsk: AboveSpec | null) => render(AboveSpecDialog, { props: { acq: { aboveSpecAsk, busy: null } as unknown as AcquireState } }).body;
		expect(dialog(null)).not.toContain('dialog');
		const html = dialog(ask);
		expect(html).toContain(`${ask.message} ${ask.question}`);
		expect(html).toContain(NAME);
		expect(html.indexOf('Go Back')).toBeLessThan(html.indexOf('Arm Above Test Spec'));
	});
});
