/**
 * Browser storage of the Simulate frame's own. The frame is this shell again on the same origin,
 * so without this its control lease and its drafts would be the window's: the two would take
 * each other's control session after a reload. Every key is kept under `prefix`, except the
 * `shared` ones, which the frame reads and writes as the window does (the theme, the units).
 */
export function ownStorage(prefix: string, shared: string[]): void {
	for (const kind of ['sessionStorage', 'localStorage'] as const) {
		let real: Storage;
		try {
			real = window[kind];
		} catch {
			continue;
		}
		const name = (key: string) => (shared.includes(key) ? key : prefix + key);
		const own = {
			get length() {
				return real.length;
			},
			key: (i: number) => real.key(i),
			getItem: (key: string) => real.getItem(name(key)),
			setItem: (key: string, value: string) => real.setItem(name(key), value),
			removeItem: (key: string) => real.removeItem(name(key)),
			clear: () => {
				for (let i = real.length - 1; i >= 0; i--) {
					const key = real.key(i);
					if (key?.startsWith(prefix)) real.removeItem(key);
				}
			}
		} as Storage;
		Object.defineProperty(window, kind, { configurable: true, get: () => own });
	}
}
