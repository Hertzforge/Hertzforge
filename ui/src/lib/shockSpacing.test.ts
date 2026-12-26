/**
 * (Rendered here, in the shell project, because the acquire folder's tests run in the runes
 * environment, which has no server render.) The setup check's advice on a spacing shorter than
 * the record around a pulse, at the field it is about.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import ShockSchedule from '$lib/acquire/shock/ShockSchedule.svelte';
import ShockTrains from '$lib/acquire/shock/ShockTrains.svelte';
import { defaultShockSetup } from '$lib/acquire/shock/shockSetup';

const store = (fieldWarnings: Record<string, string[]>) => {
	const setup = defaultShockSetup();
	setup.gunfire.enabled = true;
	return { setup, locked: false, fieldErrors: {}, fieldWarnings, check: null, checkedKey: '', key: '', acq: {} } as never;
};
/** The words said under the field with this id. */
const under = (html: string, id: string) => (html.split(`id="${id}-msg"`)[1]?.split('</ul>')[0] ?? '').replace(/<!--[\s\S]*?-->|<[^>]+>/g, '');

describe('a spacing shorter than the record', () => {
	it("warns at the train's spacing and at the burst's rate", () => {
		const html = render(ShockTrains, { props: { shock: store({ 'train.spacing_s': ['Train advice.'], 'gunfire.rounds_per_min': ['Burst advice.'] }) } }).body;
		expect(under(html, 'st-s')).toContain('Train advice.');
		expect(under(html, 'st-rpm')).toContain('Burst advice.');
	});

	it.each([
		['spacing.cooling_s', 'sc-cool'],
		['spacing.settling_s', 'sc-set'],
		['spacing.compute_s', 'sc-cmp']
	])('warns at the time between pulses: %s', (key, id) => {
		const html = render(ShockSchedule, { props: { shock: store({ [key]: ['Spacing advice.'] }) } }).body;
		expect(under(html, id)).toContain('Spacing advice.');
	});
});
