/**
 * Where each test screen's draft came from: typed here, a saved setup by its name, a run by its id,
 * or a seed. The origin holds until the operator edits the draft, after which it reads as edited.
 * It is kept with the draft in the browser's storage, as a cache of the draft only; the setup
 * object in the project is what is saved.
 *
 * The origin is found from the test's store, the object the screen's run verbs are given, so the
 * Arm verb can say where the setup it arms came from.
 */

import { sameKey } from '../setup';
import { replacedOrigin } from './brought';
import { carried, filledIn, marked, MODULE_TITLES, originWords, type SetupModule, type SetupOrigin } from './setupFile';

function readStore(storage: Storage | null, key: string): string | null {
	try {
		return storage?.getItem(key) ?? null;
	} catch {
		return null;
	}
}

function writeStore(storage: Storage | null, key: string, value: string) {
	try {
		storage?.setItem(key, value);
	} catch {
		/* storage refused; the origin just does not persist */
	}
}

/** Where the origin of `module`'s draft is kept in the browser's storage. */
export const originKey = (module: SetupModule): string => `hertzforge.acquire.${module}.setup.origin.v1`;

/** The origins kept in `storage`, by test: what each draft is marked by before its setup bar is shown. */
export function keptOrigins(storage: Storage | null): Partial<Record<SetupModule, SetupOrigin>> {
	const out: Partial<Record<SetupModule, SetupOrigin>> = {};
	for (const module of Object.keys(MODULE_TITLES) as SetupModule[]) {
		try {
			const { origin } = JSON.parse(readStore(storage, originKey(module)) ?? '{}') as { origin?: SetupOrigin };
			if (origin && typeof origin.kind === 'string') out[module] = origin;
		} catch {
			/* a cache that does not read is no cache */
		}
	}
	return out;
}

/** The drive limits every shaker test asks for and nothing else gives. */
const ASKED = ['drive_vpk_ceiling', 'drive_vpk_abort'];

/**
 * `opened` with the drive limits `now` gives where it had none: what was asked for and is typed in
 * is the setup finished, not the setup changed.
 */
export function withLimitsAsked(opened: string, now: string): string {
	try {
		const [was, is] = [JSON.parse(opened), JSON.parse(now)] as { limits?: Record<string, unknown> | null }[];
		if (!was?.limits || !is?.limits) return opened;
		for (const k of ASKED) if ((was.limits[k] ?? null) === null && k in is.limits) was.limits[k] = is.limits[k];
		return JSON.stringify(was);
	} catch {
		return opened;
	}
}

export class SetupOriginState {
	private held = $state.raw<SetupOrigin>({ kind: 'typed' });
	/** The draft's setup, as a key, when it was opened; null for a typed setup. */
	openedKey = $state<string | null>(null);

	constructor(
		/** The draft's setup as it stands, as a key (canonical JSON). */
		private readonly currentKey: () => string,
		private readonly storage: Storage | null = null,
		private readonly storageKey = '',
		/** What took the place of the reference the origin brought, in words; null while it is in use. */
		private readonly replacedBy: () => string | null = () => null
	) {
		const raw = this.storageKey ? readStore(this.storage, this.storageKey) : null;
		if (!raw) return;
		try {
			const saved = JSON.parse(raw) as { origin?: SetupOrigin; openedKey?: string | null };
			if (saved.origin && typeof saved.origin.kind === 'string') {
				this.held = saved.origin;
				this.openedKey = typeof saved.openedKey === 'string' ? saved.openedKey : null;
			}
		} catch {
			/* a cache that does not read is no cache */
		}
	}

	/** Where the draft came from. Once another reference is in it, it is no longer the seed's. */
	get origin(): SetupOrigin {
		return replacedOrigin(this.held, this.replacedBy());
	}

	/** The draft now holds a setup from `origin`, as `key` describes it. */
	set(origin: SetupOrigin, key: string | null): void {
		this.held = origin;
		this.openedKey = origin.kind === 'typed' ? null : key;
		if (this.storageKey) writeStore(this.storage, this.storageKey, JSON.stringify({ origin: this.held, openedKey: this.openedKey }));
	}

	/** The operator changed the draft since it was opened, beyond typing the drive limits it asks for. Who runs it is not a change to the setup. */
	get edited(): boolean {
		if (this.origin.kind === 'typed' || this.openedKey === null) return false;
		const [now, opened] = [unnamed(this.currentKey()), unnamed(this.openedKey)];
		return !sameKey(now, opened) && !sameKey(now, withLimitsAsked(opened, now));
	}

	/** The origin as a saved setup records it: an edited draft is the operator's own, still marked by the specification it was seeded from and the controls the seed made. */
	get recorded(): SetupOrigin {
		return this.edited ? { kind: 'typed', ...carried(this.origin, true) } : this.origin;
	}

	get words(): string {
		return originWords(this.origin, this.edited, this.edited && this.openedKey !== null ? filledIn(this.openedKey, this.currentKey()) : null);
	}
}

const origins = new WeakMap<object, SetupOriginState>();

/** A draft's key without who runs the test, and without how its specification stood when it was last asked. */
function unnamed(key: string): string {
	try {
		const { operator: _, ...rest } = JSON.parse(key);
		if (rest.config && typeof rest.config === 'object') delete rest.config.operator;
		for (const c of [rest, rest.config]) if (typeof c?.notes === 'string') c.notes = marked(c.notes, undefined) || undefined;
		return JSON.stringify(rest);
	} catch {
		return key;
	}
}

/** The origin of the draft of the test whose store is `store`, made the first time it is asked. */
export function originFor(store: object, make: () => SetupOriginState): SetupOriginState {
	let found = origins.get(store);
	if (!found) {
		found = make();
		origins.set(store, found);
	}
	return found;
}

/** The origin kept for `store`, or null when no setup bar has shown it. */
export function knownOrigin(store: object): SetupOriginState | null {
	return origins.get(store) ?? null;
}
