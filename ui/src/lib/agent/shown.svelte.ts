/**
 * Whether this screen offers its agent controls while no agent is at work. Off until a person
 * turns it on with Alt+Shift and a click on the version at the rail's foot (Option+Shift on a Mac),
 * and kept with the app's other preferences. It is about what a person sees: the station's agent
 * seat (`sds-control seat`) is what lets an agent in, and this changes nothing of it. While an
 * agent holds the seat or asks for an approval its controls show whatever this says, so Take Back
 * is never hidden from the person beside the shaker (`AgentSeatFeed.shownSeat`).
 */
export const AGENTS_KEY = 'hertzforge.agents.shown';

type Store = Pick<Storage, 'getItem' | 'setItem'>;

function store(): Store | null {
	try {
		return globalThis.localStorage ?? null;
	} catch {
		return null;
	}
}

export function agentsShownKept(storage: Store | null = store()): boolean {
	try {
		return storage?.getItem(AGENTS_KEY) === 'true';
	} catch {
		return false;
	}
}

class AgentsShown {
	on = $state(agentsShownKept());

	set(on: boolean, storage: Store | null = store()): void {
		this.on = on;
		try {
			storage?.setItem(AGENTS_KEY, String(on));
		} catch {
			/* not kept; still applies until the app closes */
		}
	}
}

export const agentsShown = new AgentsShown();

/** The click on the version that turns it on or off. */
export const isAgentsClick = (e: Pick<MouseEvent, 'altKey' | 'shiftKey'>): boolean => e.altKey && e.shiftKey;
