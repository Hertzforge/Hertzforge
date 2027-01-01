/**
 * A list that every window of this browser reads and writes, in its storage. A change shows here at
 * once and is written in its turn, under a lock that all the windows take: the list is read again and
 * only what was changed is put into it, so that what another window wrote at the same moment stays.
 * Where storage takes no write the changes wait here, `trouble` says so, and `retry` writes them once
 * it does. A list that cannot be read is made again from what this window last knew. With no storage
 * the list is the page's own.
 */

/** What one change did, by the ids of the entries. */
interface Change<T> {
	added: T[];
	gone: Set<string>;
	parts: Map<string, Partial<T>>;
}

/**
 * How long the lock is kept after a write. The windows of a browser may be in processes of their own,
 * where no rule says that what was written is there before the lock is.
 */
const PASS_ON_MS = 40;

const same = (a: unknown, b: unknown): boolean => a === b || JSON.stringify(a) === JSON.stringify(b);

export class SharedList<T extends object> {
	private held = $state.raw<T[]>([]);
	/** What of the list cannot be kept: storage is `full`, or held a list that was `damaged`. */
	trouble = $state<'full' | 'damaged' | null>(null);
	/** What was last read or written, and the list that is. */
	private raw: string | null = null;
	private base: T[] = [];
	/** Changes that are not in storage yet, oldest first. */
	private pending: Change<T>[] = [];
	/** What is in storage cannot be read, and is to be replaced. */
	private broken = false;
	private asked = false;

	constructor(
		private readonly storage: Storage | null,
		readonly key: string,
		private readonly idOf: (each: T) => string,
		/** Whether an entry read from storage is one of these. */
		private readonly known: (each: T) => boolean,
		private readonly locks: LockManager | null = globalThis.navigator?.locks ?? null,
		private readonly passOn = PASS_ON_MS
	) {
		this.sync();
	}

	/** The list as this window last saw it. */
	get all(): T[] {
		return this.held;
	}
	set all(all: T[]) {
		this.held = this.base = all;
	}

	/** The list as it is in storage, with what this window has yet to write. */
	sync(): T[] {
		if (!this.storage) return this.held;
		const raw = this.storage.getItem(this.key);
		if (raw === this.raw) return this.held;
		this.raw = raw;
		let read: unknown = null;
		try {
			read = JSON.parse(raw ?? '[]');
		} catch {
			// nothing that can be read
		}
		this.broken = !Array.isArray(read);
		if (this.broken) this.trouble = 'damaged';
		else this.base = (read as T[]).filter((each) => each && this.known(each));
		this.held = this.pending.reduce((all, each) => this.put(each, all), this.base);
		return this.held;
	}

	change(edit: (all: T[]) => T[]): void {
		const was = this.sync();
		const next = edit(was);
		if (next === was || (next.length === was.length && next.every((each, i) => each === was[i]))) return;
		this.held = next;
		if (!this.storage) return;
		this.pending.push(this.between(was, next));
		this.write();
	}

	/** Write what waits, where it could not be before. */
	retry(): void {
		this.sync();
		if (this.pending.length || this.broken) this.write();
	}

	/** A person has read that the list was damaged. */
	heard(): void {
		if (this.trouble === 'damaged') this.trouble = null;
	}

	/** Write what waits now, in no turn: for a page that is being left, or a browser with no locks. */
	flush(): void {
		const { key, storage } = this;
		if (!storage) return;
		this.sync();
		if (!this.pending.length && !this.broken) return;
		const raw = JSON.stringify(this.held);
		try {
			storage.setItem(key, raw);
		} catch {
			this.trouble = 'full';
			return;
		}
		this.raw = raw;
		this.base = this.held;
		this.pending = [];
		this.broken = false;
		if (this.trouble === 'full') this.trouble = null;
	}

	private write(): void {
		if (!this.locks) return this.flush();
		// one turn writes all that waits when it comes
		if (this.asked) return;
		this.asked = true;
		const turn = () => {
			this.asked = false;
			this.flush();
			return new Promise((done) => setTimeout(done, this.passOn));
		};
		this.locks.request(`hertzforge.list.${this.key}`, turn).catch(() => {
			// a page with no right to a lock writes without one
			this.asked = false;
			this.flush();
		});
	}

	private between(was: T[], next: T[]): Change<T> {
		const before = new Map(was.map((each) => [this.idOf(each), each]));
		const after = new Set(next.map(this.idOf));
		const parts = new Map<string, Partial<T>>();
		for (const each of next) {
			const old = before.get(this.idOf(each));
			if (!old || old === each) continue;
			const keys = [...new Set([...Object.keys(old), ...Object.keys(each)])] as (keyof T)[];
			parts.set(this.idOf(each), Object.fromEntries(keys.filter((k) => !same(old[k], each[k])).map((k) => [k, each[k]])) as Partial<T>);
		}
		return { added: next.filter((each) => !before.has(this.idOf(each))), gone: new Set([...before.keys()].filter((id) => !after.has(id))), parts };
	}
	private put({ added, gone, parts }: Change<T>, all: T[]): T[] {
		const there = new Set(all.map(this.idOf));
		const kept = all.filter((each) => !gone.has(this.idOf(each))).map((each) => (parts.has(this.idOf(each)) ? { ...each, ...parts.get(this.idOf(each)) } : each));
		return [...kept, ...added.filter((each) => !there.has(this.idOf(each)))];
	}
}
