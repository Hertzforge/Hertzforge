// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { TEST_TYPES, type TestTypeId } from '$lib/acquire/testTypes.svelte';
import { abortAny, isAbortKey, runLevel, runState, SERIES_RUN, type RunHost, type RunStores } from './liveRun';

const host = (enabled: boolean, aborted: string[], id: string): RunHost => ({ actions: { stop: { visible: enabled, enabled }, abort: { enabled } }, stop: () => undefined, abort: () => aborted.push(id) });
const stores = (live: TestTypeId | null, aborted: string[]) => Object.fromEntries(TEST_TYPES.map((t) => [t.id, host(t.id === live, aborted, t.id)])) as unknown as RunStores;

describe('the abort key and the top bar', () => {
	it.each(TEST_TYPES.map((t) => t.id))('aborts a live %s run and no other', (id) => {
		const aborted: string[] = [];
		expect(abortAny(stores(id, aborted))).toBe(true);
		expect(aborted).toEqual([id]);
	});

	/** Every screen that shows the key, with the app's store and the test type of the run it shows. A series' test is a MIMO Random run. */
	const SCREENS: Record<string, [string, TestTypeId]> = {
		'RandomScreen.svelte': ['acquire', 'random'],
		'explorer/ExplorerScreen.svelte': ['explorer', 'explorer'],
		'mimo/MimoRandomScreen.svelte': ['mimo', 'mimo_random'],
		'mimomixed/MimoMixedScreen.svelte': ['mimoMixed', 'mimo_mixed'],
		'mimoshock/MimoShockScreen.svelte': ['mimoShock', 'mimo_shock'],
		'mimosine/MimoSineScreen.svelte': ['mimoSine', 'mimo_sine'],
		'mimotwr/MimoTwrScreen.svelte': ['mimoTwr', 'mimo_twr'],
		'mixed/MixedScreen.svelte': ['mixed', 'mixed'],
		'modal_test/ModalTestScreen.svelte': ['modalTest', 'modal_test'],
		'modelfinder/ModelFinderScreen.svelte': ['modelFinder', 'model_finder'],
		'playback/PlaybackScreen.svelte': ['playback', 'playback'],
		'recorder/RecorderScreen.svelte': ['recorder', 'recorder'],
		'series/SeriesScreen.svelte': ['mimo', 'mimo_random'],
		'shock/ShockScreen.svelte': ['shock', 'shock'],
		'sine/SineScreen.svelte': ['sine', 'sine'],
		'srs/SrsScreen.svelte': ['srs', 'srs'],
		'twr/TwrScreen.svelte': ['twr', 'twr']
	};
	const acquire = fileURLToPath(new URL('../acquire', import.meta.url));
	const text = (f: string) => readFileSync(`${acquire}/${f}`, 'utf-8');

	it('has no screen that shows the key and is not here', () => {
		const shown = readdirSync(acquire, { recursive: true, encoding: 'utf-8' })
			.map((f) => f.replaceAll('\\', '/'))
			// A frame that is handed the key is not a screen: the screens it frames are here.
			.filter((f) => f.endsWith('Screen.svelte') && text(f).includes('abortKeys') && !text(f).includes('abortKeys: string'));
		expect(shown.sort()).toEqual(Object.keys(SCREENS).sort());
	});

	it.each(Object.entries(SCREENS))('on %s aborts the run it shows', (screen, [store, id]) => {
		expect(text(screen)).toMatch(new RegExp(`\\bapp\\.${store}\\b`));
		const aborted: string[] = [];
		expect(abortAny({ ...stores(id, aborted), series: SERIES_RUN })).toBe(true);
		expect(aborted).toEqual([id]);
	});

	it('does nothing when no run can be aborted', () => {
		const aborted: string[] = [];
		expect(abortAny(stores(null, aborted))).toBe(false);
		expect(aborted).toEqual([]);
	});

	it('is Cmd or Ctrl and period, and nothing near it', () => {
		const key = { metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, key: '.', code: 'Period' };
		expect([isAbortKey(key), isAbortKey({ ...key, metaKey: true }), isAbortKey({ ...key, ctrlKey: true }), isAbortKey({ ...key, ctrlKey: true, shiftKey: true })]).toEqual([false, true, true, false]);
	});

	it("says a run's state in its own test's words, and a level only where there is one", () => {
		const r = host(true, [], 'x');
		expect(runState({ ...r, run: { state: 'review' }, stateWords: { review: 'Held' } })).toBe('held');
		expect(runState({ ...r, run: { state: 'running' } })).toBe('running');
		expect([runLevel(r), runLevel({ ...r, frame: null }), runLevel({ ...r, frame: { level_db: -6 } })]).toEqual([null, null, -6]);
	});
});
