/**
 * (Rendered here, in the shell project, because the acquire folder's tests run in the runes
 * environment, which has no server render.) The station panel offers a rescan when the NI scan found nothing, so a chassis plugged in
 * after the service started can be found without restarting it.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import StationPanel from '$lib/acquire/StationPanel.svelte';

function acqWith(ni: Record<string, unknown>): never {
	return {
		stations: {
			stations: [
				{ kind: 'sim', title: 'Simulator', available: true, class: 'sim', inputs: 4, outputs: 1 },
				{ kind: 'ni', title: 'NI-DAQmx', devices: [], scanned_unix: 1, ...ni }
			]
		},
		selected: { kind: 'sim' },
		stationDraft: { kind: 'sim', devices: [] },
		locked: false,
		scanning: false,
		connected: true,
		rescan: () => {},
		chooseStation: () => {}
	} as never;
}

describe('the station panel', () => {
	it('offers a rescan when the NI scan found no devices', () => {
		const body = render(StationPanel, {
			props: {
				acq: acqWith({
					available: false,
					unavailable: { reason: 'no_devices', message: 'The NI-DAQmx scan found no devices.' }
				})
			}
		}).body;
		expect(body).toContain('data-testid="ni-unavailable"');
		expect(body).toContain('data-testid="rescan-unavailable"');
	});

	it('keeps the one Rescan in the device table once NI is available', () => {
		const body = render(StationPanel, { props: { acq: acqWith({ available: true, unavailable: null }) } }).body;
		expect(body).not.toContain('data-testid="rescan-unavailable"');
	});
});
