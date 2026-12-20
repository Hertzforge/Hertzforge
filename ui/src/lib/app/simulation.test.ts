/**
 * Simulate follows the project: when the window says the project changed, the frame asks the
 * service for the flagged objects' checksums, and takes the flags again (plant, table, and a new
 * count for the setup screens to seed from) only when one is not what it took.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AppState } from './state.svelte';
import { NO_FLAGS, simulation, SOFTENING, type SimulationFlags } from './simulation.svelte';

const FLAGS: SimulationFlags = { plant: { source: 'Modes', modes: null }, table: 'Channels', specification: 'Spec', softening: null, speed: 1 };

function frame(sums: Record<string, string>) {
	const calls: string[] = [];
	const asked: Record<string, unknown>[] = [];
	const acquire = {
		connected: true,
		stations: {},
		locked: false,
		isController: true,
		plantHeld: null as unknown,
		refusal: null,
		server: { revision: 4 },
		projectChecksums: async (names: string[]) => {
			calls.push(`checksums ${names.join(',')}`);
			return Object.fromEntries(names.filter((n) => n in sums).map((n) => [n, sums[n]]));
		},
		usePlant: async (params: Record<string, unknown>) => {
			calls.push('plant');
			asked.push(params);
			acquire.plantHeld = {};
			return { name: 'Modes', summary: '3 modes', channels: [] };
		},
		applyProjectTable: async () => {
			calls.push('table');
			return true;
		},
		useSpeed: async () => true,
		claim: async () => true
	};
	return { app: { acquire } as unknown as AppState, calls, asked, acquire };
}

const settled = async () => {
	for (let i = 0; i < 20; i++) await Promise.resolve();
};

describe('a flagged object that changes in the project', () => {
	beforeEach(() => {
		vi.stubGlobal('window', { parent: { postMessage: () => undefined } });
		vi.stubGlobal('location', { origin: 'http://localhost' });
	});
	afterEach(() => vi.unstubAllGlobals());

	it('is taken again, with a new count to seed from, and an unchanged one is left alone', async () => {
		const sums = { Modes: 'm1', Channels: 'c1', Spec: 's1' };
		const { app, calls, acquire } = frame(sums);
		simulation.take(app, FLAGS);
		await settled();
		expect(calls).toEqual(['checksums Modes,Channels,Spec', 'plant', 'table']);
		expect(simulation.report.table).toBe('Channels, revision 4');
		const stamp = simulation.stamp;

		// the project changed, the flagged objects did not: nothing is built and nothing seeded again
		calls.length = 0;
		simulation.changed(app);
		await settled();
		expect(calls).toEqual(['checksums Modes,Channels,Spec']);
		expect(simulation.stamp).toBe(stamp);

		// the specification's bands were edited
		calls.length = 0;
		sums.Spec = 's2';
		simulation.changed(app);
		await settled();
		expect(calls).toEqual(['checksums Modes,Channels,Spec', 'checksums Modes,Channels,Spec', 'plant', 'table']);
		expect(simulation.stamp).toBe(stamp + 1);
		expect(simulation.report).toMatchObject({ busy: null, problem: null, table: 'Channels, revision 4' });

		// and that is now what was taken
		calls.length = 0;
		simulation.changed(app);
		await settled();
		expect(calls).toEqual(['checksums Modes,Channels,Spec']);

		// during a run nothing is changed, and the change is still owed at the next word of the project
		calls.length = 0;
		sums.Channels = 'c2';
		acquire.locked = true;
		simulation.changed(app);
		await settled();
		expect(calls).toEqual(['checksums Modes,Channels,Spec']);
		expect(simulation.report.problem).toMatch(/A run is live/);
		acquire.locked = false;
		calls.length = 0;
		simulation.changed(app);
		await settled();
		expect(calls).toContain('plant');
	});

	it('is not judged when the service could not be asked, or when the object has left the project', async () => {
		const sums: Record<string, string> = { Modes: 'm1', Channels: 'c1', Spec: 's1' };
		const { app, calls, acquire } = frame(sums);
		simulation.take(app, { ...FLAGS, specification: 'Spec' });
		await settled();
		const stamp = simulation.stamp;
		calls.length = 0;
		delete sums.Spec;
		simulation.changed(app);
		await settled();
		expect(calls).toEqual(['checksums Modes,Channels,Spec']);
		acquire.projectChecksums = async () => null as unknown as Record<string, string>;
		simulation.changed(app);
		await settled();
		expect(simulation.stamp).toBe(stamp);
	});
});

describe('softening modes', () => {
	beforeEach(() => {
		vi.stubGlobal('window', { parent: { postMessage: () => undefined } });
		vi.stubGlobal('location', { origin: 'http://localhost' });
	});
	afterEach(() => vi.unstubAllGlobals());

	it('is off until it is turned on, and the plant is then asked for with nothing of it', async () => {
		expect(NO_FLAGS.softening).toBeNull();
		const { app, asked } = frame({ Modes: 'm1', Channels: 'c1', Spec: 's1' });
		simulation.take(app, FLAGS);
		await settled();
		expect(asked).toEqual([{ source: 'Modes', table: 'Channels', modes: '', specification: 'Spec' }]);
	});

	it('builds the plant again when it is turned on, changed or turned off, and not when the speed is', async () => {
		const { app, calls, asked } = frame({ Modes: 'm1', Channels: 'c1', Spec: 's1' });
		simulation.take(app, FLAGS);
		await settled();
		simulation.take(app, { ...FLAGS, softening: SOFTENING });
		await settled();
		expect(asked.at(-1)).toMatchObject({ softening: SOFTENING.percent, softening_above: 1 });
		simulation.take(app, { ...FLAGS, softening: { percent: 8, above: 12 } });
		await settled();
		expect(asked.at(-1)).toMatchObject({ softening: 8, softening_above: 12 });
		calls.length = 0;
		simulation.take(app, { ...FLAGS, softening: { percent: 8, above: 12 }, speed: 0 });
		await settled();
		expect(calls).toEqual([]);
		simulation.take(app, FLAGS);
		await settled();
		expect(calls).toContain('plant');
		expect(asked.at(-1)).not.toHaveProperty('softening');
	});

	it('keeps the setup typed on a test screen, which a flagging seeds again', async () => {
		const { app } = frame({ Modes: 'm1', Channels: 'c1', Spec: 's1' });
		simulation.take(app, FLAGS);
		await settled();
		const stamp = simulation.stamp;
		simulation.take(app, { ...FLAGS, softening: SOFTENING });
		simulation.take(app, { ...FLAGS, softening: SOFTENING, speed: 0 });
		await settled();
		expect(simulation.stamp).toBe(stamp);
		// flagging the same objects again seeds again, and so does another object
		simulation.take(app, { ...FLAGS, softening: SOFTENING, speed: 0 });
		expect(simulation.stamp).toBe(stamp + 1);
		simulation.take(app, { ...FLAGS, specification: null });
		expect(simulation.stamp).toBe(stamp + 2);
		await settled();
	});
});
