/**
 * (Rendered here, in the shell project, because the acquire folder's tests run in the runes
 * environment, which has no server render.) The station panel offers a rescan when the NI scan found nothing, so a chassis plugged in
 * after the service started can be found without restarting it.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import ConfigureScreen from '$lib/acquire/ConfigureScreen.svelte';
import StationPanel from '$lib/acquire/StationPanel.svelte';
import { AcquireState } from '$lib/acquire/store.svelte';
import { fakeControl } from '$lib/agent/fixtures/seatData';

function acqWith(ni: Record<string, unknown>, lanxi?: Record<string, unknown>, more: Record<string, unknown> = {}): never {
	return {
		stations: {
			stations: [
				{ kind: 'sim', title: 'Simulator', available: true, class: 'sim', inputs: 4, outputs: 1 },
				{ kind: 'ni', title: 'NI-DAQmx', devices: [], scanned_unix: 1, ...ni },
				...(lanxi ? [{ kind: 'lanxi', title: 'LAN-XI', experimental: true, scanned_unix: 1, addresses: [], devices: [], unanswered: [], available: false, unavailable: null, ...lanxi }] : [])
			]
		},
		selected: { kind: 'sim', devices: [] },
		stationDraft: { kind: 'sim', devices: [] },
		locked: false,
		scanning: false,
		connected: true,
		rescan: () => {},
		chooseStation: () => {},
		isController: true,
		busy: null,
		...more
	} as never;
}

const NI = { available: true, unavailable: null };
const panel = (acq: never, canClaim = false) => render(StationPanel, { props: { acq, canClaim } }).body;
const MODULE = {
	id: '192.168.1.20', product: '3050-B-040', serial: '100123', simulated: false, parent: null, slot: null, timing_family: null,
	inputs: [{ id: '192.168.1.20/ai1', label: 'ai1' }], outputs: [], experimental: true, firmware: '2.10.0.344', sample_rates_hz: [65536, 32768, 16384], in_use: null
};

describe('the station panel', () => {
	it('says what each device can do, and what nobody reported', () => {
		const device = (id: string, inputs: number, outputs: number, capabilities?: unknown) => ({
			id, product: 'NI', serial: '', simulated: false, parent: null, slot: null, timing_family: id,
			inputs: Array.from({ length: inputs }, (_, k) => ({ id: `ai${k}`, label: `ai${k}` })),
			outputs: Array.from({ length: outputs }, (_, k) => ({ id: `ao${k}`, label: `ao${k}` })), capabilities
		});
		const body = panel(
			acqWith(
				{
					...NI,
					devices: [
						device('In', 4, 0, { input_ranges_v: [5], output_ranges_v: null, iepe: true, sample_rate_hz: { min: 1651.6, max: 51200 } }),
						device('Out', 0, 4, { input_ranges_v: null, output_ranges_v: [10], iepe: null, sample_rate_hz: { min: 0.02, max: 100000 } }),
						device('Old', 2, 0)
					]
				},
				undefined,
				{ stationDraft: { kind: 'ni', devices: [] } }
			)
		);
		const cell = (name: string, id: string) => body.match(new RegExp(`data-testid="can-${name}-${id}"[^>]*>(.*?)</td>`, 's'))?.[1].replace(/<[^>]*>/g, '').trim();
		const row = (id: string) => ['input', 'output', 'rate'].map((n) => cell(n, id));
		expect(row('In')).toEqual(['4, ±5 V, IEPE', '-', '1,652 to 51,200 Hz']);
		expect(row('Out')).toEqual(['-', '4, ±10 V', 'Up to 100,000 Hz']);
		expect(row('Old')).toEqual(['2, range not reported', '-', 'Not reported']);
	});

	it('offers a rescan when the NI scan found no devices', () => {
		const body = render(StationPanel, {
			props: {
				acq: acqWith({
					available: false,
					unavailable: { reason: 'no_devices', message: 'The NI-DAQmx scan found no devices.' }
				}),
				canClaim: false
			}
		}).body;
		expect(body).toContain('data-testid="ni-unavailable"');
		expect(body).toContain('data-testid="rescan-unavailable"');
	});

	it('keeps the one Rescan in the device table once NI is available', () => {
		const body = render(StationPanel, { props: { acq: acqWith({ available: true, unavailable: null }), canClaim: false } }).body;
		expect(body).not.toContain('data-testid="rescan-unavailable"');
	});

	it('does not name LAN-XI until a module is added, and offers the way to add one', () => {
		const body = panel(acqWith(NI, {}));
		expect(body).toContain('data-testid="add-by-address"');
		expect(body).not.toContain('LAN-XI');
		// a service that runs simulations only lists no such station, and offers nothing
		expect(panel(acqWith(NI))).not.toContain('data-testid="add-by-address"');
	});

	it('lists a module with what it says of itself, a busy one that cannot be chosen, and an address with no answer', () => {
		const lanxi = {
			available: true,
			addresses: ['192.168.1.20', '192.168.1.21', '192.168.1.22'],
			devices: [MODULE, { ...MODULE, id: '192.168.1.22', in_use: 'RecorderRecording' }],
			unanswered: [{ address: '192.168.1.21', message: 'no LAN-XI module answers at 192.168.1.21' }]
		};
		const body = panel(acqWith(NI, lanxi, { stationDraft: { kind: 'lanxi', devices: ['192.168.1.20'] } }));
		const input = (id: string) => new RegExp(`<input[^>]*data-testid="lanxi-device-${id}"[^>]*>`).exec(body)?.[0] ?? '';
		expect(body).not.toContain('data-testid="add-by-address"');
		expect(body).toContain('16,384 to 65,536 Hz, 3 rates');
		expect(body).toContain('2.10.0.344');
		expect(input('192.168.1.20')).toContain('checked');
		expect(input('192.168.1.20')).not.toContain('disabled');
		expect(input('192.168.1.22')).toContain('disabled');
		expect(body).toContain('Another program has it (RecorderRecording).');
		expect(body).toContain('no LAN-XI module answers at 192.168.1.21');
	});

	it('asks how modules keep time only once more than one is chosen', () => {
		const second = { ...MODULE, id: '192.168.1.30' };
		const lanxi = { available: true, addresses: ['192.168.1.20', '192.168.1.30'], devices: [MODULE, second] };
		const on = (devices: string[]) => panel(acqWith(NI, lanxi, { stationDraft: { kind: 'lanxi', devices, ptp: { domain: 45, switch: 'ptp' } } }));
		const one = on(['192.168.1.30']);
		expect(one).not.toContain('PTP');
		expect(one).not.toContain('Sets the Clock');
		const two = on(['192.168.1.30', '192.168.1.20']);
		expect(two).toContain('data-testid="lanxi-domain"');
		const master = (id: string) => new RegExp(`<input[^>]*data-testid="lanxi-master-${id}"[^>]*>`).exec(two)?.[0] ?? '';
		expect(master('192.168.1.30')).toContain('checked');
		expect(master('192.168.1.20')).not.toContain('checked');
	});

	it('gives the way to take control where the list needs it', () => {
		const lanxi = { available: true, addresses: ['192.168.1.20'], devices: [MODULE] };
		const draft = { stationDraft: { kind: 'lanxi', devices: [] }, isController: false };
		expect(panel(acqWith(NI, lanxi, draft), true)).toContain('data-testid="lanxi-claim"');
		expect(panel(acqWith(NI, lanxi, { ...draft, isController: true }))).not.toContain('data-testid="lanxi-claim"');
	});

	it('says in Configure how many outputs the station in use has', () => {
		const tests = { configureFrom: 'chooser', type: () => undefined, takeFocus: () => false, fromConfigure() {} };
		const line = (cls: string, outputs: number) => {
			const acq = new AcquireState(fakeControl() as never, { session: null, local: null, drafts: false });
			const selected = { kind: 'lanxi', class: cls, devices: ['127.0.0.1:8090'], inputs: 4, outputs, ptp: null };
			acq.stations = { stations: [{ kind: 'sim', title: 'Simulator', available: true, class: 'sim', inputs: 4, outputs: 1 }], selected } as never;
			return render(ConfigureScreen, { props: { app: { acquire: acq, tests, config: { embed: true } } as never } }).body;
		};
		expect(line('lanxi_real', 0)).toContain('LAN-XI (experimental station): 127.0.0.1:8090. 4 inputs, no outputs.');
		expect(line('lanxi_emulated', 1)).toContain('LAN-XI (emulator): 127.0.0.1:8090. 4 inputs, 1 output.');
		expect(line('lanxi_emulated', 2)).toContain('4 inputs, 2 outputs.');
	});

	it('says in Configure why the service refused a station or an address', () => {
		const acq = new AcquireState(fakeControl() as never, { session: null, local: null, drafts: false });
		acq.refusal = { verb: 'Add Module', reason: 'bad_params', code: 'bad_request', title: 'Not Valid', message: '"module.local" is not an address', facts: [], detail: undefined };
		const tests = { configureFrom: 'chooser', type: () => undefined, takeFocus: () => false, fromConfigure() {} };
		const body = render(ConfigureScreen, { props: { app: { acquire: acq, tests } as never } }).body;
		expect(body).toContain('data-testid="refusal"');
		expect(body).toContain('is not an address');
	});
});
