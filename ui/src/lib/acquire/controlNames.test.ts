/**
 * A channel's name beside its number wherever a run's screens speak of one: in a label, in a
 * sentence of the service's, and on the plots and tables it sends.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { ChannelRow, SpectrumView, View } from '$lib/protocol/types';
import { namesOf } from './controlNames';
import { overlay } from './plots/present';
import { MsViewsState } from './mimoshock/msViews.svelte';
import { MsineViewsState } from './mimosine/msineViews.svelte';

const rows = [
	{ index: 1, description: '104Z+' },
	{ index: 2, description: ' ' },
	{ index: 3, description: '101Z+' },
	{ index: 7, description: 'Shaker 3' }
] as ChannelRow[];
const names = namesOf(rows);

const spectrum = (title: string, series: string[]): SpectrumView => ({ view: 'spectrum', title, x: { label: 'Time', unit: 's', scale: 'linear' }, y: { label: 'Amplitude', unit: 'g', scale: 'linear' }, series: series.map((name) => ({ name, role: 'measured', x: [0], y: [1] })) }) as unknown as SpectrumView;

describe("a channel's name beside its number", () => {
	it('gives the number alone where the table has no name', () => {
		expect([1, 2, 9].map(names.of)).toEqual(['1, 104Z+', '2', '9']);
		expect(namesOf([{ index: 1, description: 'Control 1' }] as ChannelRow[]).of(1)).toBe('1');
	});

	it('names every channel a sentence speaks of, and no other number', () => {
		expect(names.said('Controls 1, 2 and 3 cannot reach their targets: 4.2, 5.3 and 6.1 dB from them.')).toBe('Controls 1 (104Z+), 2 and 3 (101Z+) cannot reach their targets: 4.2, 5.3 and 6.1 dB from them.');
		expect(names.said('drive 7 would play 9.503 V, over its abort of 9.5 V')).toBe('drive 7 (Shaker 3) would play 9.503 V, over its abort of 9.5 V');
		expect(names.said('1 of 3 controls passed; control 1.5')).toBe('1 of 3 controls passed; control 1.5');
	});

	it('names the plots and tables the service sends by number, and gives one frame back as one array', () => {
		const sent: View[] = [spectrum('Control 1', ['Measured']), spectrum('Error', ['Control 1', 'Control 3', 'Alarm high']), spectrum('Control, channel 3', []), { view: 'table', title: 'Verdicts', columns: ['Control', 'Passed'], rows: [['1', 'pass'], ['2', 'fail']] } as unknown as View];
		const out = names.views(sent) as (SpectrumView & { rows: string[][] })[];
		expect(out.slice(0, 3).map((v) => v.title)).toEqual(['Control 1, 104Z+', 'Error', 'Control, channel 3, 101Z+']);
		expect(out[1].series.map((s) => s.name)).toEqual(['Control 1, 104Z+', 'Control 3, 101Z+', 'Alarm high']);
		expect(out[3].rows.map((r) => r[0])).toEqual(['1, 104Z+', '2']);
		expect(names.views(sent)).toBe(out);
	});

	it('names the lines of a plot of every control drawn on one pane', () => {
		const pulses = [1, 2, 3].map((channel) => ({ ...spectrum(`Control, channel ${channel}`, ['Target', 'Measured']), channel }));
		const drawn = overlay(names.views(pulses) as SpectrumView[], 'Pulse: all inputs', [1, 2, 3]);
		expect(drawn.series.map((s) => s.name)).toEqual(['Target, channel 1, 104Z+', 'Measured, channel 1, 104Z+', 'Target, channel 2', 'Measured, channel 2', 'Target, channel 3, 101Z+', 'Measured, channel 3, 101Z+']);
	});

	it('is what the MIMO Shock and MIMO Sine plots draw', () => {
		const opts = { setupTitle: () => null, showing: () => false, storage: null, session: null, events: null };
		const control = { status: 'open', on: () => () => {}, request: async () => ({}) } as unknown as ServiceClient;
		const make: [string, (c: ServiceClient) => MsViewsState | MsineViewsState, string][] = [
			['mimo_shock', (c) => new MsViewsState(c, opts, { lastViews: [], names }), 'pulse'],
			['mimo_sine', (c) => new MsineViewsState(c, opts, () => undefined, () => names), 'control']
		];
		for (const [type, of, quantity] of make) {
			const screen = of(control);
			const panel = screen.pages.flatMap((p) => p.panels).find((p) => p.kind === 'plot' && p.plot.quantity === quantity)!;
			screen.data = { run_id: 'r', plots: [{ id: panel.id, quantity, channels: [1], views: [spectrum('Control 1', [])] }] } as never;
			expect(screen.views(panel.id).map((v) => v.title), type).toEqual(['Control 1, 104Z+']);
		}
	});

	it('leaves no control by its number alone on the MIMO Shock and MIMO Sine screens', () => {
		for (const file of ['mimoshock/MsSummary', 'mimoshock/MsTargets', 'mimoshock/MsTiming', 'mimoshock/MsLaw', 'mimoshock/MsRunView', 'mimoshock/MsVerdictGrid', 'mimoshock/MsPulseDetail', 'mimoshock/MsLevelCard', 'mimosine/MsineSummary', 'mimosine/MsineReferences', 'mimosine/MsineLaw', 'mimosine/MsineRunView', 'mimosine/MsineLevelCard']) {
			const text = readFileSync(resolve(process.cwd(), `src/lib/acquire/${file}.svelte`), 'utf8').replace(/data-testid="[^"]*"/g, '');
			expect(text.match(/(Control|Limit) (\{(ch|c|\w+\.channel|d\.controls\[0\])\}|\$\{(c|ch|x|x\.channel|l\.channel)\})|<t[dh][^>]*>\{(c\.channel|ch|l\.channel|x\.channel)\}/g) ?? [], file).toEqual([]);
		}
	});
});
