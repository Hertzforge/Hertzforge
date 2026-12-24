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

	/** A screen that shows the key names its store in the markup it hands the key to. */
	it('covers the store of every screen that shows it', () => {
		const shown = readdirSync(acquire, { recursive: true, encoding: 'utf-8' })
			.filter((f) => f.endsWith('Screen.svelte'))
			.map((f) => ({ f, text: readFileSync(`${acquire}/${f}`, 'utf-8') }))
			.filter((s) => s.text.includes('abortKeys'))
			// A frame that is handed the key is not a screen: the screens it frames are here.
			.filter((s) => !s.text.includes('abortKeys: string'));
		const known: readonly string[] = ABORTS;
		expect(shown.length).toBeGreaterThanOrEqual(15);
		for (const { f, text } of shown) {
			const used = [...text.matchAll(/\bapp\.(\w+)/g)].map((m) => m[1]);
			expect(used.filter((n) => known.includes(n) && n !== 'acquire').length > 0 || f === 'RandomScreen.svelte', f).toBe(true);
		}
	});
});
