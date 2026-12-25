// @vitest-environment node
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { ABORTS, isAbortKey, runToAbort, type Aborts } from './abortKey';

const key = (over: Partial<KeyboardEvent> = {}) => ({ metaKey: false, ctrlKey: false, altKey: false, shiftKey: false, key: '.', code: 'Period', ...over });
const acquire = fileURLToPath(new URL('../acquire', import.meta.url));

function stores(live: string | null) {
	const aborted: string[] = [];
	const app = Object.fromEntries(ABORTS.map((n) => [n, { actions: { abort: { enabled: n === live } }, abort: () => aborted.push(n) }]));
	return { app: app as unknown as Aborts, aborted };
}

describe('the abort key', () => {
	it('is Cmd or Ctrl and period, and no other', () => {
		expect(isAbortKey(key({ metaKey: true }))).toBe(true);
		expect(isAbortKey(key({ ctrlKey: true, key: 'Unidentified' }))).toBe(true);
		for (const other of [key(), key({ metaKey: true, shiftKey: true }), key({ ctrlKey: true, altKey: true }), key({ metaKey: true, key: ',', code: 'Comma' })]) expect(isAbortKey(other)).toBe(false);
	});

	it.each([...ABORTS])('aborts the run of %s', (name) => {
		const { app, aborted } = stores(name);
		runToAbort(app)?.abort();
		expect(aborted).toEqual([name]);
	});

	it('does nothing with no run live', () => {
		expect(runToAbort(stores(null).app)).toBeNull();
	});

	/** Every screen that shows the key, with the store whose run it shows. A series' test is a MIMO Random run. */
	const SCREENS: Record<string, (typeof ABORTS)[number]> = {
		'RandomScreen.svelte': 'acquire',
		'explorer/ExplorerScreen.svelte': 'explorer',
		'mimo/MimoRandomScreen.svelte': 'mimo',
		'mimomixed/MimoMixedScreen.svelte': 'mimoMixed',
		'mimoshock/MimoShockScreen.svelte': 'mimoShock',
		'mimosine/MimoSineScreen.svelte': 'mimoSine',
		'mimotwr/MimoTwrScreen.svelte': 'mimoTwr',
		'mixed/MixedScreen.svelte': 'mixed',
		'modal_test/ModalTestScreen.svelte': 'modalTest',
		'playback/PlaybackScreen.svelte': 'playback',
		'recorder/RecorderScreen.svelte': 'recorder',
		'series/SeriesScreen.svelte': 'mimo',
		'shock/ShockScreen.svelte': 'shock',
		'sine/SineScreen.svelte': 'sine',
		'srs/SrsScreen.svelte': 'srs',
		'twr/TwrScreen.svelte': 'twr'
	};
	const text = (f: string) => readFileSync(`${acquire}/${f}`, 'utf-8');

	it('has no screen that shows it and is not here', () => {
		const shown = readdirSync(acquire, { recursive: true, encoding: 'utf-8' })
			.map((f) => f.replaceAll('\\', '/'))
			// A frame that is handed the key is not a screen: the screens it frames are here.
			.filter((f) => f.endsWith('Screen.svelte') && text(f).includes('abortKeys') && !text(f).includes('abortKeys: string'));
		expect(shown.sort()).toEqual(Object.keys(SCREENS).sort());
	});

	it.each(Object.entries(SCREENS))('on %s aborts the run it shows', (screen, store) => {
		expect(text(screen)).toMatch(new RegExp(`\\bapp\\.${store}\\b`));
		const { app, aborted } = stores(store);
		runToAbort(app)?.abort();
		expect(aborted).toEqual([store]);
	});
});
