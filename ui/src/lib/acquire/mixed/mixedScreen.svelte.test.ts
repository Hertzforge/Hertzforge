/** Mixed Mode's System ID page: what it holds, a kept layout taken over, and when a window turns to it. */
import { describe, expect, it } from 'vitest';
import { ServiceClient } from '$lib/protocol/client.svelte';
import { createControlServer } from '$lib/protocol/mock/control';
import { mockSocketFactory } from '$lib/protocol/mock/socket';
import { newPlotSpec } from '../plots/types';
import { fits } from '../screen/grid';
import { screenKey, toSaved } from '../screen/layout';
import { SYSID_PAGE_ID } from '../screen/sysid';
import { MIXED_PLOT_TYPES, MIXED_SYSID } from './mixedLayout';
import { MIXED_HOOKS, MixedViewsState } from './mixedViews.svelte';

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

describe("Mixed Mode's System ID page", () => {
	it('draws the gain and the coherence over the time history and the spectrogram, and the review under them', () => {
		const page = MIXED_SYSID.page(1.4);
		expect(page.panels.map((p) => [p.kind === 'plot' ? p.plot.quantity : p.card, p.at.x, p.at.y, p.at.w, p.at.h])).toEqual([
			['identification', 0, 0, 6, 4],
			['coherence', 6, 0, 6, 4],
			['time', 0, 4, 6, 4],
			['spectrogram', 6, 4, 6, 4],
			['review', 0, 8, 12, 4]
		]);
		expect(page.panels.flatMap((p) => (p.kind === 'plot' && ['time', 'spectrogram'].includes(p.plot.quantity) ? [p.plot.channels] : []))).toEqual(['control', 'control']);
		expect(fits(page.panels, page.cols, page.rows)).toBe(true);
		expect(MIXED_HOOKS.cards).toContain('review');
	});

	it('turns to it as identification starts and off it as the floor engages, its old Identification page gone', async () => {
		const storage = memoryStorage();
		const before = MIXED_HOOKS.defaultLayout(1.4);
		const half = (quantity: string, x: number) => ({ id: `pl-9${x}`, kind: 'plot' as const, at: { x, y: 0, w: 6, h: 12 }, plot: newPlotSpec(MIXED_PLOT_TYPES.find((t) => t.id === quantity)!) });
		const old = { id: 'pg-9', name: 'Identification', cols: 12, rows: 12, linkTime: false, panels: [half('identification', 0), half('coherence', 6)] };
		storage.setItem(screenKey('mixed', 'Bench'), toSaved({ ...before, pages: [...before.pages, old] }));
		const client = new ServiceClient({ service: 'control', url: 'ws://mock/', socketFactory: mockSocketFactory(createControlServer({ speed: 20 }), 1) });
		let run = $state.raw<{ run_id: string; state: string; phase: string } | null>(null);
		const views = new MixedViewsState(client, { setupTitle: () => 'Bench', showing: () => false, storage, session: null, events: null, run: () => run });
		const stop = views.watch();
		await effects();
		expect(views.pages.map((p) => p.name)).toEqual(['Control', 'Parts', 'Tones', 'Narrowbands', 'Drive', 'Law', 'System ID']);
		views.selectPage(views.pages[1].id);
		const to = async (state: string, phase: string) => {
			run = { run_id: 'r1', state, phase };
			await effects();
			return views.pageId === SYSID_PAGE_ID ? 'System ID' : views.page.name;
		};
		expect(await to('running', 'sysid')).toBe('System ID');
		expect(await to('running', 'coherence_gate')).toBe('System ID');
		expect(await to('review', 'awaiting_review')).toBe('System ID');
		expect(await to('running', 'floor_only')).toBe('Parts');
		views.selectPage(SYSID_PAGE_ID);
		expect(await to('running', 'engaged')).toBe('System ID');
		stop();
	});
});
