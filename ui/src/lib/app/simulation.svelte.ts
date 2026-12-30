/**
 * What a simulation runs on, flagged on the project tree in Simulate: the shape set that is the
 * plant (with the modes picked under it, or all of them), the channel table, whose Drive
 * rows (or force references, when it has none) are where the plant is driven, and the specification, whose channels are the controls. The window keeps what the person flagged and sends it to Simulate's frame; the
 * frame, which holds the connection to the control service that runs simulations only, takes
 * them: the plant is built and selected, the channel table sent and applied, and a test's setup
 * screen is seeded from the specification as it opens. When the project changes and a flagged
 * object is no longer the one that was taken (the service's checksum of it differs), the frame takes
 * the flags again, so the plant, the table and the seeded setup follow the project. Each side has
 * its own copy of this state.
 */
import type { AppState } from './state.svelte';

export interface Softening {
	/** The largest drop of a mode's frequency, in percent of it; a mode is about half of it down at the specification's full level. */
	percent: number;
	/** No mode at or below this frequency softens, in Hz. The service never softens one at or below 1 Hz, whatever this is. */
	above: number;
}

/** What Softening Modes starts from when it is turned on. */
export const SOFTENING: Softening = { percent: 16, above: 1 };

export interface SimulationFlags {
	/** The shape set, and the modes picked under it (0-based), or null for every mode. */
	plant: { source: string; modes: number[] | null } | null;
	table: string | null;
	specification: string | null;
	/** How the plant's modes soften as they respond, or null for a linear plant. */
	softening: Softening | null;
	/** 1 is real time, 0 as fast as it computes. */
	speed: number;
}

/** What the frame says of the flags it took. */
export interface SimulationReport {
	busy: string | null;
	plant: string | null;
	table: string | null;
	problem: string | null;
}

export const NO_FLAGS: SimulationFlags = { plant: null, table: null, specification: null, softening: null, speed: 1 };
const NOTHING: SimulationReport = { busy: null, plant: null, table: null, problem: null };

const sameObjects = (a: SimulationFlags, b: SimulationFlags) => JSON.stringify([a.plant, a.table, a.specification]) === JSON.stringify([b.plant, b.table, b.specification]);
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

class Simulation {
	flags = $state.raw<SimulationFlags>(NO_FLAGS);
	report = $state.raw<SimulationReport>(NOTHING);
	/** The window: a run screen is what the frame shows, so the project folds itself as it does in Acquire & Control. */
	runShowing = $state(false);
	/** Counts the flaggings taken, so a setup screen is seeded once from each. */
	stamp = $state(0);
	/** The flagging each module's setup screen was last seeded from. */
	seeded: Record<string, string> = {};
	private last: SimulationFlags = NO_FLAGS;
	/** The service's checksum of each flagged object as it was last taken, by name. */
	private taken: Record<string, string> | null = null;
	private queue: Promise<void> = Promise.resolve();

	/**
	 * The frame: take the flags the window sent, one set at a time. A change of the softening or the
	 * speed alone is not a flagging: the setup typed on a test's screen is kept, so one setup can be
	 * run on the plant as it is and as it softens.
	 */
	take(app: AppState, flags: SimulationFlags): void {
		const was = this.flags;
		const set = JSON.stringify([was.softening, was.speed]) !== JSON.stringify([flags.softening, flags.speed]);
		this.flags = flags;
		if (!set || !sameObjects(was, flags)) this.stamp++;
		this.queue = this.queue.then(() => this.apply(app, flags)).catch(() => undefined);
	}

	/** The frame: the project changed. A flagged object that is not the one taken is taken again. */
	changed(app: AppState): void {
		this.queue = this.queue.then(() => this.follow(app)).catch(() => undefined);
	}

	private names(flags: SimulationFlags): string[] {
		return [flags.plant?.source, flags.table, flags.specification].filter((n): n is string => !!n);
	}

	private async follow(app: AppState): Promise<void> {
		const flags = this.flags;
		if (!this.taken || !flags.plant || !flags.table) return;
		const now = await app.acquire.projectChecksums(this.names(flags));
		// an object that has left the project is the window's to clear; one not answered is not judged
		if (!now || this.names(flags).every((n) => now[n] === undefined || now[n] === this.taken?.[n])) return;
		// what was built is let go before the count moves: the plant is built again, and a setup
		// is seeded only once the table is applied again
		this.say({ busy: 'Building the structure' });
		this.stamp++;
		await this.apply(app, flags);
	}

	private say(report: Partial<SimulationReport>): void {
		this.report = { ...NOTHING, ...report };
		window.parent?.postMessage({ hertzforge: 'simulation', report: this.report }, location.origin);
	}

	private async apply(app: AppState, flags: SimulationFlags): Promise<void> {
		const acq = app.acquire;
		const was = this.last;
		if (!flags.plant || !flags.table) {
			this.say({ problem: flags.plant || flags.table ? `Flag a ${flags.plant ? 'channel table' : 'shape set'} too: the simulated structure is the shape set at the channel table's rows.` : null });
			return;
		}
		for (let i = 0; i < 100 && !(acq.connected && acq.stations); i++) await sleep(100);
		if (!acq.connected || !acq.stations) {
			this.say({ problem: 'The control service that runs simulations is not connected.' });
			return;
		}
		if (acq.locked) {
			this.say({ ...this.report, busy: null, problem: 'A run is live: the structure and the channel table change when it has ended.' });
			return;
		}
		if (!acq.isController) {
			this.say({ busy: 'Taking control' });
			if (!(await acq.claim())) {
				this.say({ problem: acq.refusal?.message ?? 'Control of the simulation service was not taken.' });
				return;
			}
		}
		if (sameObjects(was, flags) && JSON.stringify(was.softening) === JSON.stringify(flags.softening) && acq.plantHeld && this.report.plant) {
			// the speed alone changed: the plant and the table stand
			if (was.speed !== flags.speed && !(await acq.useSpeed(flags.speed))) {
				this.say({ ...this.report, problem: acq.refusal?.message ?? 'The speed was not set.' });
				return;
			}
			this.last = flags;
			this.say({ ...this.report, busy: null, problem: null });
			return;
		}
		this.say({ busy: 'Building the structure' });
		// read before the plant is built: a change made while it builds is then seen as one
		const taking = await acq.projectChecksums(this.names(flags));
		const file = await acq.usePlant(
			{
				source: flags.plant.source,
				table: flags.table,
				modes: flags.plant.modes ? flags.plant.modes.map((m) => m + 1).join(', ') : '',
				specification: flags.specification ?? '',
				...(flags.softening ? { softening: flags.softening.percent, softening_above: flags.softening.above } : {})
			},
			flags.speed
		);
		if (!file) {
			this.say({ problem: acq.refusal?.message ?? 'The structure was not built.' });
			return;
		}
		const plant = `${file.name}: ${file.summary}`;
		this.say({ busy: 'Sending the channel table', plant });
		// the table as the plant plays it: a drive for each reference row, control where the specification asks
		if (!(await acq.applyProjectTable(flags.table, file.channels))) {
			this.say({ plant, problem: acq.refusal?.message ?? 'The channel table was not applied.' });
			return;
		}
		this.last = flags;
		this.taken = taking;
		this.say({ plant, table: `${flags.table}, revision ${acq.server?.revision ?? '?'}` });
	}
}

/** This window's (or this frame's) simulation flags. */
export const simulation = new Simulation();
