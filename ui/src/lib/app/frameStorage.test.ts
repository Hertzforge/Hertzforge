import { afterEach, describe, expect, it } from 'vitest';
import { ownStorage } from './frameStorage';

/** A Storage held in a map, as a browser's is. */
function memory(): Storage {
	const held = new Map<string, string>();
	return {
		get length() {
			return held.size;
		},
		key: (i: number) => [...held.keys()][i] ?? null,
		getItem: (key: string) => held.get(key) ?? null,
		setItem: (key: string, value: string) => void held.set(key, value),
		removeItem: (key: string) => void held.delete(key),
		clear: () => held.clear()
	};
}

const g = globalThis as unknown as { window?: unknown };

afterEach(() => {
	delete g.window;
});

describe("the Simulate frame's own browser storage", () => {
	it('keeps its keys apart from the window under its prefix, and shares only the ones named', () => {
		const session = memory();
		const local = memory();
		g.window = { sessionStorage: session, localStorage: local };
		session.setItem('lease', 'window');
		local.setItem('theme', 'dark');
		ownStorage('simulate:', ['theme']);
		const frame = g.window as { sessionStorage: Storage; localStorage: Storage };
		expect(frame.sessionStorage.getItem('lease')).toBeNull();
		frame.sessionStorage.setItem('lease', 'frame');
		expect(session.getItem('lease')).toBe('window');
		expect(session.getItem('simulate:lease')).toBe('frame');
		expect(frame.localStorage.getItem('theme')).toBe('dark');
		frame.localStorage.setItem('theme', 'light');
		expect(local.getItem('theme')).toBe('light');
		// clearing the frame's storage leaves the window's
		frame.sessionStorage.clear();
		expect(session.getItem('simulate:lease')).toBeNull();
		expect(session.getItem('lease')).toBe('window');
	});
});
