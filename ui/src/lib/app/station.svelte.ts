/**
 * Who is at the station. Asked once a session, in the frame; a person may choose to stay unnamed,
 * which is an answer and is not asked again. The service is told on each connection and on each
 * change (`project.station`), so every operation this page sends after it is that person's.
 */
const KEY = 'hertzforge.station.person';

type Store = Pick<Storage, 'getItem' | 'setItem'>;
type Ask = (method: string, params: Record<string, unknown>) => Promise<unknown>;

function session(): Store | null {
	try {
		return globalThis.sessionStorage ?? null;
	} catch {
		return null;
	}
}

export class StationPerson {
	/** The name given; '' for a person who chose to stay unnamed; null while not yet asked. */
	name = $state<string | null>(null);
	/** The question is on screen again, to change the answer. */
	changing = $state(false);

	constructor(
		private readonly ask: Ask,
		private readonly store: Store | null = session()
	) {
		try {
			this.name = store?.getItem(KEY) ?? null;
		} catch {
			this.name = null;
		}
	}

	get asked(): boolean {
		return this.name !== null;
	}

	get words(): string {
		return this.name || 'Not named';
	}

	async answer(name: string): Promise<void> {
		this.name = name.trim();
		this.changing = false;
		try {
			this.store?.setItem(KEY, this.name);
		} catch {
			// asked again after a reload
		}
		await this.tell();
	}

	/** Tell the service; one that keeps no names answers that it knows no such method, and works on without. */
	async tell(): Promise<void> {
		if (this.name === null) return;
		try {
			await this.ask('project.station', { name: this.name });
		} catch {
			// it is told again when the connection is back
		}
	}
}
