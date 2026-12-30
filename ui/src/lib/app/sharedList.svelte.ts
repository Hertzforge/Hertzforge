/**
 * A list that every window of this browser reads and writes, in its storage. Each change is made to
 * the list as it is then, whichever window wrote it last. Where storage takes no write, or there is
 * none, the list is this page's own and lasts as long as the page.
 */
export class SharedList<T extends object> {
	private held = $state.raw<T[]>([]);
	/** What was last read or written. */
	private raw: string | null = null;
	private kept = true;

	constructor(
		private readonly storage: Storage | null,
		readonly key: string,
		/** Whether an entry read from storage is one of these. */
		private readonly known: (each: T) => boolean
	) {
		this.sync();
	}

	/** The list as this window last saw it. */
	get all(): T[] {
		return this.held;
	}
	set all(all: T[]) {
		this.held = all;
	}

	/** The list as it is in storage. */
	sync(): T[] {
		if (!this.storage || !this.kept) return this.held;
		const raw = this.storage.getItem(this.key);
		if (raw === this.raw) return this.held;
		this.raw = raw;
		let read: unknown = null;
		try {
			read = JSON.parse(raw ?? 'null');
		} catch {
			// nothing that can be read
		}
		this.held = Array.isArray(read) ? (read as T[]).filter((each) => each && this.known(each)) : [];
		return this.held;
	}

	change(edit: (all: T[]) => T[]): void {
		const was = this.sync();
		const next = edit(was);
		if (next === was || (next.length === was.length && next.every((each, i) => each === was[i]))) return;
		this.held = next;
		const { key, storage } = this;
		if (!storage || !this.kept) return;
		const raw = JSON.stringify(next);
		try {
			storage.setItem(key, raw);
			this.raw = raw;
		} catch {
			this.kept = false;
		}
	}
}
