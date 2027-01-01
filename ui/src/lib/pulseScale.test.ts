/**
 * A shock test run higher or lower than its spec, as it is drawn: the scale panel on peak g, the
 * levels over the spec striped in the schedule, and the mark and the scale on the run's card.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { ShockState } from '$lib/protocol/shock';
import type { SrsState } from '$lib/protocol/srs';
import SpecScale from './acquire/SpecScale.svelte';
import { ON_PEAK_G } from './acquire/pulse/pulseScale';
import ShockLevelCard from './acquire/shock/ShockLevelCard.svelte';
import ShockSchedule from './acquire/shock/ShockSchedule.svelte';
import { defaultShockSetup } from './acquire/shock/shockSetup';
import SrsLevelCard from './acquire/srs/SrsLevelCard.svelte';

const NAME = 'Above Test Spec';

describe('a shock setup over its test spec', () => {
	const setup = defaultShockSetup();
	const host = { setup, locked: false, fieldErrors: {}, fieldWarnings: {}, check: null, checkedKey: '', key: '' };

	it('shows what the scale comes to, on peak g', () => {
		setup.scale = { how: 'multiplier', on: 'peak_g', multiplier: 2, db: 0 };
		const message = 'Scaled 2x on peak g (+6.02 dB): 4 g peak, where the test spec is 2 g peak.';
		const html = render(SpecScale, { props: { acq: { ...host, derived: { scale: { db: 6.021, message } } }, at: 'pulse.scale.value', on: ON_PEAK_G } }).body;
		for (const said of [message, '2x on peak g is +6 dB', NAME]) expect(html).toContain(said);
		for (const not of ['PSD', 'scale-table', 'NaN']) expect(html).not.toContain(not);
	});

	it('stripes each level over the spec, by its own sign or with the scale', () => {
		setup.schedule.levels = [-6, 0, 3].map((db) => ({ db, pulses: 1 }));
		const marked = (specScaleDb: number) => {
			const html = render(ShockSchedule, { props: { shock: { ...host, specScaleDb } } }).body;
			return [0, 1, 2].map((i) => html.includes(`data-testid="shock-level-${i}-above"`));
		};
		expect(marked(0)).toEqual([false, false, true]);
		expect(marked(7)).toEqual([true, true, true]);
		expect(render(ShockSchedule, { props: { shock: host } }).body).toContain('+3 dB is above the test spec. Did you mean -3 dB?');
	});
});

describe('the run at a level over the spec', () => {
	it('is marked on the card, with the scale said', () => {
		const at = (level_db: number, spec_scale_db: number | null) => ({ run_id: 'r', state: 'running', phase: 'waiting', mode: 'auto', levels_db: [-6, 0], level_db, spec_scale_db, pulses: 0, last_pulse: null, end: null });
		const cards = (level: number, scale: number | null) => [
			render(ShockLevelCard, { props: { status: at(level, scale) as unknown as ShockState, planned: 2 } }).body,
			render(SrsLevelCard, { props: { status: at(level, scale) as unknown as SrsState, planned: 2 } }).body
		];
		for (const html of cards(-3, 6.02)) {
			expect(html).toContain(NAME);
			expect(html).toContain('Test spec scaled +6.02 dB');
		}
		for (const html of cards(-3, null)) {
			expect(html).not.toContain(NAME);
			expect(html).not.toContain('Test spec scaled');
		}
	});
});
