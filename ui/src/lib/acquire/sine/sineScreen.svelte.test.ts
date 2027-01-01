/** Sine on the test screen's frame: its plot types, its first pages and a kept layout taken over. */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { layoutKey } from '../display/layout';
import { newPlotSpec } from '../plots/types';
import { screenKey, toSaved } from '../screen/layout';
import { fits } from '../screen/grid';
import { SYSID_PAGE_ID } from '../screen/sysid';
import { SINE_PLOT_TYPES, SINE_SYSID } from './sineLayout';
import { SINE_HOOKS, SineViewsState } from './sineViews.svelte';

const kinds = (l: ReturnType<typeof SINE_HOOKS.defaultLayout>) => l.pages.map((p) => [p.name, p.panels.map((x) => (x.kind === 'plot' ? `${x.plot.quantity}${x.plot.channels === 'all' ? '' : `:${String(x.plot.channels)}`}` : `card:${x.card}`))]);

function memoryStorage(): Storage & { map: Map<string, string> } {
	const map = new Map<string, string>();
	return {
		map,
		get length() {
			return map.size;
		},
		clear: () => map.clear(),
		getItem: (k) => map.get(k) ?? null,
		key: (i) => [...map.keys()][i] ?? null,
		removeItem: (k) => void map.delete(k),
		setItem: (k, v) => void map.set(k, v)
	};
}

/** The effects run (a microtask). */
const effects = async () => {
	await Promise.resolve();
	await Promise.resolve();
};

describe('Sine on the screen frame', () => {
	it('offers every quantity the service draws as a plot type', () => {
		expect(SINE_PLOT_TYPES.map((t) => [t.id, t.words, t.group, t.channels, t.time])).toEqual([
			['control', 'Control', 'frequency', false, false],
			['control_error', 'Control Error', 'frequency', false, false],
			['drive', 'Drive', 'frequency', false, false],
			['response', 'Response', 'frequency', true, false],
			['phase', 'Phase', 'frequency', true, false],
			['thd', 'Distortion', 'frequency', false, false],
			['time', 'Time History', 'time', true, true],
			['spectrogram', 'Spectrogram', 'frequency', true, false],
			['identification', 'Identification', 'frequency', false, false],
			['law', 'Law Values', 'numbers', false, false],
			['readings', 'Readings', 'numbers', false, false]
		]);
		for (const t of SINE_PLOT_TYPES) expect(t.help.length).toBeGreaterThan(10);
	});

	it('opens on its four pages, each of its quantities a plot; the cards in the dock', () => {
		const l = SINE_HOOKS.defaultLayout(1.4);
		expect(kinds(l)).toEqual([
			['Control', ['control', 'drive']],
			['Limits', ['response:limited']],
			['Responses', ['response', 'phase']],
			['Law', ['law', 'readings']]
		]);
		expect(l.dock.cards.map((c) => [c.kind, c.shown])).toEqual([
			['run', true],
			['level', true],
			['law', true],
			['review', true]
		]);
		expect(l.rate).toBe(5);
	});

	it('takes over a layout the page layer kept, the first time it is read, and keeps it in the new form', async () => {
		const storage = memoryStorage();
		const v1 = { version: 1, rate: 2, serial: 9, pages: [{ id: 'np-1', name: 'Control', kind: 'control' }, { id: 'np-7', name: 'Distortion Check', kind: 'distortion' }, { id: 'np-9', name: 'Samples', kind: 'time' }] };
		storage.setItem(layoutKey('sine', 'Bench'), JSON.stringify(v1));
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 20 }), 1) });
		const views = new SineViewsState(client, { setupTitle: () => 'Bench', showing: () => false, storage, session: null, events: null });
		const stop = views.watch();
		await effects();
		expect(kinds(views.layout)).toEqual([
			['Control', ['control', 'drive']],
			['Distortion Check', ['thd']],
			['Samples', ['time']],
			['System ID', ['identification', 'time', 'spectrogram', 'card:review']]
		]);
		expect(views.layout.rate).toBe(2);
		expect(storage.getItem(screenKey('sine', 'Bench'))).not.toBeNull();
		stop();
	});

	it('draws the gain and the coherence over the time history and the spectrogram, two by two, and the review under them', () => {
		const page = SINE_SYSID.page(1.4);
		expect(page.panels.map((p) => [p.kind === 'plot' ? p.plot.quantity : p.card, p.at.x, p.at.y, p.at.w, p.at.h])).toEqual([
			['identification', 0, 0, 12, 4],
			['time', 0, 4, 6, 4],
			['spectrogram', 6, 4, 6, 4],
			['review', 0, 8, 12, 4]
		]);
		expect(fits(page.panels, page.cols, page.rows)).toBe(true);
	});

	it('turns to System ID as identification starts and off it as the test does, its old Identification page gone', async () => {
		const storage = memoryStorage();
		const before = SINE_HOOKS.defaultLayout(1.4);
		const old = { id: 'pg-9', name: 'Identification', cols: 12, rows: 12, linkTime: false, panels: [{ id: 'pl-90', kind: 'plot' as const, at: { x: 0, y: 0, w: 12, h: 12 }, plot: newPlotSpec(SINE_PLOT_TYPES.find((t) => t.id === 'identification')!) }] };
		storage.setItem(screenKey('sine', 'Bench'), toSaved({ ...before, pages: [...before.pages, old] }));
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 20 }), 1) });
		let run = $state.raw<{ run_id: string; state: string; phase: string } | null>(null);
		const views = new SineViewsState(client, { setupTitle: () => 'Bench', showing: () => false, storage, session: null, events: null, run: () => run });
		const stop = views.watch();
		await effects();
		expect(views.pages.map((p) => p.name)).toEqual(['Control', 'Limits', 'Responses', 'Law', 'System ID']);
		views.selectPage(views.pages[1].id);
		run = { run_id: 'r1', state: 'running', phase: 'sysid' };
		await effects();
		expect(views.pageId).toBe(SYSID_PAGE_ID);
		run = { run_id: 'r1', state: 'review', phase: 'awaiting_review' };
		await effects();
		expect(views.pageId).toBe(SYSID_PAGE_ID);
		run = { run_id: 'r1', state: 'running', phase: 'engaged' };
		await effects();
		expect(views.page.name).toBe('Limits');
		stop();
	});
});
