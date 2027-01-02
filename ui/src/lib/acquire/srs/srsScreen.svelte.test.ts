/** SRS shock on the test screen's frame: its plot types, its first pages, a kept layout taken over, and the picked pulses laid over the SRS plot. */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import type { Series, SpectrumView, View } from '$lib/protocol/types';
import { newPlotSpec } from '../plots/types';
import { fits } from '../screen/grid';
import { screenKey, toSaved } from '../screen/layout';
import type { PlotPanel } from '../screen/screen.svelte';
import { SYSID_PAGE_ID } from '../screen/sysid';
import { SRS_PLOT_TYPES, SRS_SYSID } from './srsLayout';
import { SRS_HOOKS, SrsViewsState } from './srsViews.svelte';

const shape = (l: ReturnType<typeof SRS_HOOKS.defaultLayout>) => l.pages.map((p) => [p.name, p.panels.map((x) => (x.kind === 'plot' ? x.plot.quantity : `card:${x.card}`))]);

describe('SRS shock on the screen frame', () => {
	it('offers every quantity it draws as a plot type; the pulse table is a card', () => {
		expect(SRS_PLOT_TYPES.map((t) => [t.id, t.group, t.time])).toEqual([
			['srs', 'frequency', false],
			['control_error', 'frequency', false],
			['pulse', 'time', true],
			['velocity', 'time', true],
			['displacement', 'time', true],
			['identification', 'frequency', false],
			['frf', 'frequency', false],
			['coherence', 'frequency', false],
			['time', 'time', true],
			['spectrogram', 'frequency', false],
			['components', 'frequency', false],
			['limit_channels', 'frequency', false],
			['limit_frf', 'frequency', false],
			['law', 'numbers', false],
			['readings', 'numbers', false]
		]);
		expect(SRS_PLOT_TYPES.filter((t) => t.channels).map((t) => t.id)).toEqual(['time', 'spectrogram']);
		expect(SRS_HOOKS.cards).toEqual(['run', 'level', 'pulses', 'review']);
	});

	it('opens on its seven pages, the pulse table on the Pulses page', () => {
		const l = SRS_HOOKS.defaultLayout(1.4);
		expect(shape(l)).toEqual([
			['SRS', ['srs']],
			['Pulse', ['pulse']],
			['Kinematics', ['velocity', 'displacement']],
			['Limit Channels', ['limit_channels', 'limit_frf']],
			['Components', ['components']],
			['Pulses', ['card:pulses', 'readings']],
			['Law', ['law', 'readings']]
		]);
		expect(SRS_HOOKS.feed?.method).toBe('srs.subscribe');
	});

	it('takes over a layout the page layer kept, and no classical shock one', () => {
		const l = SRS_HOOKS.legacy?.read(JSON.stringify({ version: 1, rate: 1, serial: 3, pages: [{ id: 'rp-5', name: 'Limits', kind: 'limit_channels' }] }));
		expect(l && shape(l)).toEqual([['Limits', ['limit_channels', 'limit_frf']]]);
		expect(SRS_HOOKS.legacy?.read('{"version":1,"rate":2,"serial":1,"pages":[{"id":"sp-1","name":"Spectrum","kind":"spectrum"}]}')).toBeNull();
	});

	it('lays the pulses picked in the table over the SRS plot', () => {
		const s = (name: string, role: Series['role']): Series => ({ name, role, x: Float64Array.from([10, 100]), y: Float64Array.from([1, 2]) });
		const srsView = (series: Series[]): SpectrumView => ({ view: 'spectrum', title: 'SRS', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'SRS', unit: 'g', scale: 'log' }, series });
		const store = { lastViews: [] as View[], overlaid: [{ index: 0, views: [srsView([s('Measured', 'measured')])] }] };
		const control = { status: 'closed', on: () => () => {}, request: async () => ({}) } as unknown as ServiceClient;
		const views = new SrsViewsState(control, { setupTitle: () => null, showing: () => false, storage: null, session: null, events: null }, store);
		const id = (views.layout.pages[0].panels[0] as PlotPanel).id;
		views.data = { plots: [{ id, views: [srsView([s('Target', 'reference'), s('Measured', 'measured')])] }] } as never;
		expect((views.views(id)[0] as SpectrumView).series.map((x) => x.name)).toEqual(['Target', 'Measured', 'Pulse 1, measured']);
	});

	it('draws the response, the coherence, the time history and the spectrogram two by two, the review under them', () => {
		const page = SRS_SYSID.page(1.4);
		expect(page.panels.map((p) => [p.kind === 'plot' ? p.plot.quantity : p.card, p.at.x, p.at.y, p.at.w, p.at.h])).toEqual([
			['frf', 0, 0, 6, 4],
			['coherence', 6, 0, 6, 4],
			['time', 0, 4, 6, 4],
			['spectrogram', 6, 4, 6, 4],
			['review', 0, 8, 12, 4]
		]);
		expect(fits(page.panels, page.cols, page.rows)).toBe(true);
	});

	it('turns to System ID as identification starts and off it as the first pulse is waited for', async () => {
		const kept = new Map<string, string>();
		const storage = { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v), removeItem: (k: string) => void kept.delete(k), key: () => null, clear: () => {}, length: 0 } as Storage;
		const before = SRS_HOOKS.defaultLayout(1.4);
		const old = { id: 'pg-9', name: 'Identification', cols: 12, rows: 12, linkTime: false, panels: [{ id: 'pl-90', kind: 'plot' as const, at: { x: 0, y: 0, w: 12, h: 12 }, plot: newPlotSpec(SRS_PLOT_TYPES.find((t) => t.id === 'identification')!) }] };
		kept.set(screenKey('srs', 'Bench'), toSaved({ ...before, pages: [...before.pages, old] }));
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 20 }), 1) });
		let run = $state.raw<{ run_id: string; state: string; phase: string } | null>(null);
		const views = new SrsViewsState(client, { setupTitle: () => 'Bench', showing: () => false, storage, session: null, events: null, run: () => run });
		const stop = views.watch();
		const settled = async () => {
			await Promise.resolve();
			await Promise.resolve();
		};
		await settled();
		// the old page, never changed, is the new one's now
		expect(views.pages.map((p) => p.name)).toEqual(['SRS', 'Pulse', 'Kinematics', 'Limit Channels', 'Components', 'Pulses', 'Law', 'System ID']);
		views.selectPage(views.pages[1].id);
		run = { run_id: 'srs-1', state: 'running', phase: 'sysid' };
		await settled();
		expect(views.pageId).toBe(SYSID_PAGE_ID);
		run = { run_id: 'srs-1', state: 'review', phase: 'awaiting_review' };
		await settled();
		expect(views.pageId).toBe(SYSID_PAGE_ID);
		run = { run_id: 'srs-1', state: 'running', phase: 'waiting' };
		await settled();
		expect(views.page?.name).toBe('Pulse');
		run = { run_id: 'srs-1', state: 'running', phase: 'firing' };
		await settled();
		expect(views.page?.name).toBe('Pulse');
		stop();
	});
});
