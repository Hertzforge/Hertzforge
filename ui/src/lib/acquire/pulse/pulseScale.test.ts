/**
 * Classical Shock and SRS run higher or lower than their spec: the scale kept beside the spec as
 * entered, and a run above it asked about before it arms. How it is drawn is in
 * `src/lib/pulseScale.test.ts`.
 */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { defaultShockSetup, fromShockConfig, localErrors, mergeShockSetup, previewParams, toShockConfig } from '../shock/shockSetup';
import { ShockStore } from '../shock/shockStore.svelte';
import { defaultSrsSetup, fromSrsConfig, localErrors as srsErrors, mergeSrsSetup, previewParams as srsPreview, toSrsConfig } from '../srs/srsSetup';
import { SrsStore } from '../srs/srsStore.svelte';
import { AcquireState } from '../store.svelte';

const TWICE = { how: 'multiplier', on: 'peak_g', multiplier: 2, db: 0 } as const;

async function station() {
	const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 20 }), 1) });
	const acq = new AcquireState(client, { session: null, local: null, checkDelayMs: 0 });
	client.connect();
	await client.whenOpen();
	await acq.sync();
	await acq.claim();
	return acq;
}

const options = { local: null, checkDelayMs: 0 };
const tests = {
	'Classical Shock': async () => {
		const store = new ShockStore(await station(), options);
		await store.sync();
		return { store, at: 'pulse.scale.value', ran: 4 };
	},
	SRS: async () => {
		const store = new SrsStore(await station(), options);
		await store.sync();
		return { store, at: 'target.scale.value', ran: 200 };
	}
};

describe.each(Object.entries(tests))('%s above its test spec', (_name, open) => {
	it('says what the scale makes of the spec, and keeps the spec as entered', async () => {
		const { store, at, ran } = await open();
		store.setup.limits.drive_vpk_ceiling = 0.5;
		store.setup.limits.drive_vpk_abort = 0.8;
		store.setup.scale = { ...TWICE };
		await store.checkSetup();
		expect(store.derived?.scale).toMatchObject({ by: 'peak_g', value: 2, db: 6.021, spec_peak_g: ran / 2, peak_g: ran });
		expect(store.specScaleDb).toBe(6.021);
		expect(store.fieldWarnings[at]).toEqual([store.derived?.scale?.message]);
		store.setup.scale.multiplier = 9;
		await store.checkSetup();
		expect(store.fieldErrors[at]?.[0]).toContain('from 0.001 to 4 times');
	});

	it('warns at the level over it, and asks a person before it arms', async () => {
		const { store } = await open();
		store.setup.limits.drive_vpk_ceiling = 0.5;
		store.setup.limits.drive_vpk_abort = 0.8;
		store.setup.schedule.levels = [-6, 0, 3].map((db) => ({ db, pulses: 1 }));
		await store.checkSetup();
		expect(store.fieldWarnings['schedule.levels.2.db']?.[0]).toContain('+3 dB is above the test spec: ');
		expect(await store.apply()).toBe(true);
		expect(await store.arm()).toBe(false);
		expect(store.status?.state).toBe('configured');
		expect(store.aboveSpecAsk?.message).toContain('3 dB above the test spec');
		expect(store.aboveSpecAsk?.question).toBe('Did you mean -3 dB?');
		store.cancelAboveSpec();
		expect([store.aboveSpecAsk, store.refusal]).toEqual([null, null]);
		// A start that would arm is asked about too.
		expect(await store.start()).toBe(false);
		expect(store.aboveSpecAsk?.db).toBe(3);
		expect(await store.confirmAboveSpec()).toBe(true);
		expect(store.status?.state).toBe('armed');
		await store.abort();
	});
});

describe('a scaled shock spec in the setup', () => {
	it('goes on the wire beside the spec and comes back, and older drafts open unscaled', () => {
		const shock = defaultShockSetup();
		const srs = defaultSrsSetup();
		expect(toShockConfig(shock, null).pulse).not.toHaveProperty('scale');
		expect(toSrsConfig(srs, null).target).not.toHaveProperty('scale');
		for (const [scale, kept] of [
			[TWICE, { by: 'peak_g', value: 2 }],
			[{ ...TWICE, how: 'db', multiplier: 1, db: -3 }, { by: 'db', value: -3 }]
		] as const) {
			const c = toShockConfig({ ...shock, scale }, null);
			expect(c.pulse).toMatchObject({ amplitude_g: shock.pulse.amplitude_g, scale: kept });
			expect(previewParams({ ...shock, scale })?.pulse.scale).toEqual(kept);
			expect(fromShockConfig(c).scale).toEqual(scale);
			const s = toSrsConfig({ ...srs, scale }, null);
			expect(s.target).toEqual({ ...toSrsConfig(srs, null).target, scale: kept });
			expect(srsPreview({ ...srs, scale })?.target.scale).toEqual(kept);
			expect(fromSrsConfig(s).scale).toEqual(scale);
		}
		const { scale: _a, ...oldShock } = shock;
		const { scale: _b, ...oldSrs } = srs;
		expect(mergeShockSetup(oldShock).scale.how).toBe('none');
		expect(mergeSrsSetup(oldSrs).scale.how).toBe('none');
		const empty = { ...TWICE, multiplier: NaN };
		expect(localErrors({ ...shock, scale: empty })['pulse.scale.value']).toBeDefined();
		expect(srsErrors({ ...srs, scale: empty })['target.scale.value']).toBeDefined();
	});
});
