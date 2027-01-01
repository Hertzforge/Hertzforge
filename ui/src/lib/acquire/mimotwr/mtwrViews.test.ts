/**
 * The MIMO TWR run screen draws only the current run's data: after New Run the last run's frame is
 * not drawn until the next run sends its own (the loopback bench, 2026-12-13).
 */
import { describe, expect, it } from 'vitest';
import type { ServiceClient } from '$lib/protocol/client.svelte';
import type { MimoTwrData } from '$lib/protocol/mimoTwr';
import type { View } from '$lib/protocol/types';
import type { PlotPanel } from '../screen/screen.svelte';
import { MAX_SUBSCRIBED, mtwrSubscription } from './mtwrLayout';
import { MtwrViewsState } from './mtwrViews.svelte';

const control = { status: 'open', on: () => () => {}, request: async () => ({}) } as unknown as ServiceClient;
const opts = { setupTitle: () => null, showing: () => false, storage: null, session: null, events: null };
const view = { view: 'table', title: 'Plays', columns: [], rows: [] } as unknown as View;
const frame = (run_id: string | null) => ({ run_id, plots: [{ id: 'pl-1', quantity: 'plays', views: [view] }] }) as unknown as MimoTwrData;

describe('the MIMO TWR run screen', () => {
	it("draws a frame only while it is the current run's", () => {
		let run: string | null | undefined = 'mimo-twr-0001';
		const screen = new MtwrViewsState(control, opts, () => run);
		screen.data = frame('mimo-twr-0001');
		expect(screen.views('pl-1')).toEqual([view]);
		// New Run: the service reports no run yet, then the next run; the old frame is not drawn.
		run = null;
		expect(screen.views('pl-1')).toEqual([]);
		run = 'mimo-twr-0002';
		expect(screen.views('pl-1')).toEqual([]);
		screen.data = frame('mimo-twr-0002');
		expect(screen.views('pl-1')).toEqual([view]);
		// Before the run state has been read, the frame is drawn as it came.
		run = undefined;
		screen.data = frame('mimo-twr-0001');
		expect(screen.views('pl-1')).toEqual([view]);
	});
});

describe('a MIMO TWR plot on every channel', () => {
	const panel = (id: string, quantity: string, channels: unknown = 'all') => ({ id, kind: 'plot', plot: { quantity, channels, points: 1024 } }) as unknown as PlotPanel;
	const chans = { controls: ['1', '3'], drives: ['2', '6'], limits: [] };

	it('is asked for once per channel of its kind, and a picked channel or a plot with none once', () => {
		const sent = mtwrSubscription([panel('pl-1', 'envelope'), panel('pl-2', 'drive'), panel('pl-3', 'response', [3]), panel('pl-4', 'limit'), panel('pl-5', 'error_by_play')], 2, chans);
		expect(sent.plots).toEqual([
			{ id: 'pl-1@1', quantity: 'envelope', points: 1024, channel: '1' },
			{ id: 'pl-1@3', quantity: 'envelope', points: 1024, channel: '3' },
			{ id: 'pl-2@2', quantity: 'drive', points: 1024, channel: '2' },
			{ id: 'pl-2@6', quantity: 'drive', points: 1024, channel: '6' },
			{ id: 'pl-3', quantity: 'response', points: 1024, channel: '3' },
			{ id: 'pl-4', quantity: 'limit', points: 1024 },
			{ id: 'pl-5', quantity: 'error_by_play' }
		]);
		// Before the channels are known, once: the service draws the first.
		expect((mtwrSubscription([panel('pl-1', 'envelope')], 2).plots as unknown[]).length).toBe(1);
		// Past the service's plot limit, once each.
		const many = { controls: Array.from({ length: 24 }, (_, i) => String(i + 1)), drives: [], limits: [] };
		const big = mtwrSubscription([panel('pl-1', 'envelope'), panel('pl-2', 'response'), panel('pl-3', 'error')], 2, many).plots as unknown[];
		expect(big.length).toBe(3);
		expect(3 * 24).toBeGreaterThan(MAX_SUBSCRIBED);
	});

	it('asks for the control error once: the service draws its controls in one view', () => {
		const sent = mtwrSubscription([panel('pl-1', 'control_error'), panel('pl-2', 'control_error', [3])], 2, chans);
		expect(sent.plots).toEqual([{ id: 'pl-1', quantity: 'control_error' }, { id: 'pl-2', quantity: 'control_error', channel: '3' }]);
	});

	it("draws each channel's views in one panel, each titled with its channel", () => {
		const screen = new MtwrViewsState(control, opts, () => 'r1');
		const v = (title: string) => ({ view: 'spectrum', title }) as unknown as View;
		screen.data = { run_id: 'r1', plots: [{ id: 'pl-1@1', quantity: 'envelope', views: [v('Envelope')] }, { id: 'pl-1@3', quantity: 'envelope', views: [v('Envelope')] }] } as unknown as MimoTwrData;
		expect(screen.views('pl-1').map((x) => x.title)).toEqual(['Envelope: Channel 1', 'Envelope: Channel 3']);
		expect(screen.views('pl-2')).toEqual([]);
	});
});

describe('identification under way', () => {
	it('says how long it has run against its bound, and when it has run past it', async () => {
		const { identificationWords } = await import('./mtwrWords');
		expect(identificationWords(42, 150)).toBe('Running, 42.0 s of at most 2:30');
		expect(identificationWords(160, 150)).toBe('Running, 2:40, past the 2:30 it was bounded by');
		expect(identificationWords(5, null)).toBe('Running, 5.0 s');
	});
});

describe('the prediction table', () => {
	it('gives each motion its unit, with a limit entered or without', async () => {
		const { motionCell } = await import('./mtwrWords');
		expect(motionCell(3.21, null, 'in/s')).toBe('3.21 in/s');
		expect(motionCell(3.21, 40, 'in/s')).toBe('3.21 of 40 in/s');
		expect(motionCell(null, null, 'in')).toBe('-');
	});
});
