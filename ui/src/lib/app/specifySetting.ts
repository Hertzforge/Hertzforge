/**
 * Whether the rail offers the Specify workspace. On unless the person turns it off, in the menu
 * the version at the rail's foot opens; its operations are in Analysis either way. Kept with
 * the app's other preferences.
 */
export const SPECIFY_KEY = 'hertzforge.specify.shown';

type Store = Pick<Storage, 'getItem' | 'setItem'>;

function store(): Store | null {
	try {
		return globalThis.localStorage ?? null;
	} catch {
		return null;
	}
}

export function specifyShown(storage: Store | null = store()): boolean {
	try {
		return storage?.getItem(SPECIFY_KEY) !== 'false';
	} catch {
		return true;
	}
}

export function keepSpecifyShown(on: boolean, storage: Store | null = store()): void {
	try {
		storage?.setItem(SPECIFY_KEY, String(on));
	} catch {
		/* not kept; still applies until the app closes */
	}
}
