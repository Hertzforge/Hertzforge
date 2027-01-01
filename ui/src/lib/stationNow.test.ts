/**
 * What the service says of its station, as the screens draw it: the wait for the sensors on a level
 * card while the station arms, and the sample rate chosen from the station's rates. Rendered on the
 * server.
 */
import { render } from 'svelte/server';
import { afterEach, describe, expect, it } from 'vitest';
import ExplorerLevelCard from '$lib/acquire/explorer/ExplorerLevelCard.svelte';
import SampleRateField from '$lib/acquire/SampleRateField.svelte';
import { setArming, setRates } from '$lib/acquire/stationNow.svelte';

afterEach(() => {
	setArming(null);
	setRates(null);
});

describe('the level card while the station arms', () => {
	const card = () => render(ExplorerLevelCard as never, { props: { status: { state: 'configured', phase: 'idle' }, live: null } } as never).body;
	it('says that the sensors are settling, and since when, then that the test is set up', () => {
		setArming({ active: true, step: 'settling', elapsed_s: 12.5 });
		expect(card()).toContain('Settling the sensors: 12 s so far, nothing driving');
		expect(card()).not.toContain('Set up, not started');
		setArming({ active: false, step: null, elapsed_s: 34 });
		expect(card()).toContain('Set up, not started');
	});
});

describe('the sample rate field', () => {
	const field = (value: number | null, more = {}) => render(SampleRateField as never, { props: { id: 'fs', label: 'Sample rate', unit: 'Hz', value, ...more } } as never).body;
	const options = (body: string) => [...body.matchAll(/<option[^>]*>([^<]*)<\/option>/g)].map((m) => m[1]);
	const chosen = (body: string) => /<option[^>]*selected[^>]*>([^<]*)</.exec(body)?.[1];

	it('is chosen from the rates of the selected station', () => {
		setRates([4096, 8192, 51200 / 6]);
		const body = field(8192);
		expect(options(body)).toEqual(['4096 Hz', '8192 Hz', '8533.333 Hz']);
		expect(chosen(body)).toBe('8192 Hz');
	});
	it('keeps the rate a saved setup holds, and says that it is the setup\'s', () => {
		setRates([4096, 8192]);
		const body = field(5000);
		expect(options(body)).toEqual(['5000 Hz, as set up', '4096 Hz', '8192 Hz']);
		expect(chosen(body)).toBe('5000 Hz, as set up');
	});
	it('offers the usual rate by its own words where the setup may leave the rate out', () => {
		setRates([4096]);
		const body = field(null, { nullable: 'Usual (8192 Hz)' });
		expect(options(body)).toEqual(['Usual (8192 Hz)', '4096 Hz']);
		expect(chosen(body)).toBe('Usual (8192 Hz)');
	});
	it('is typed on a service that names no rates', () => {
		setRates(undefined);
		expect(field(8192)).toMatch(/<input[^>]*value="8192"/);
	});
});
