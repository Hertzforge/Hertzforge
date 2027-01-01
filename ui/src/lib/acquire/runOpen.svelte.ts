/**
 * A finished run's way to its data: Open in Analysis shows the run the project already holds (it was
 * added as it ended), and hands the run folder's path to the analysis service to add one the project
 * does not; the shell then shows the analysis workspace that suits the run. Copy Folder Path
 * puts the folder's path on the clipboard. The shell converts nothing itself: the folder is the
 * control service's, the project file the analysis service's.
 */

import type { Workspace } from '$lib/protocol/types';
import { toRefusal, type Refusal } from './words';

export type RunOpenStatus = 'idle' | 'working' | 'done' | 'refused';

export interface RunOpenHost {
	/** The run's objects in the project, added now if it has none of it, or `more` than it had; rejects with the service's refusal. */
	bring(folder: string, more?: boolean): Promise<string[]>;
	/** Show a workspace with these objects of the project selected. */
	show(workspace: Workspace, names: string[]): void;
}

/** The analysis workspace a run's data opens in, by the test that made it. */
export function workspaceForRun(test: string): Workspace {
	// PSDs against their specification are the Random workspace's (a MIMO Random run's spectral
	// matrices and its reference with its cross terms too), sine levels against theirs the Sine
	// workspace's, and a classical, SRS or MIMO Shock run's pulses, SRS and their band the Shock
	// workspace's; a Mixed Mode run's floor and tones the Sine workspace's, where its data sheet
	// is, and a MIMO Sine run's controls against their references too; any other run's
	// recordings, Signals'.
	if (test === 'random' || test === 'mimo_random') return 'random';
	if (test === 'sine' || test === 'mixed' || test === 'mimo_sine') return 'sine';
	if (test === 'classical_shock' || test === 'srs' || test === 'mimo_shock') return 'shock';
	// A TWR run's plays against the target it was controlled to: Transient Analysis.
	if (test === 'twr' || test === 'mimo_twr') return 'transient';
	// A Modal Test's FRFs go to the modal fit.
	if (test === 'modal_test') return 'modal';
	return 'signals';
}

const VERB = 'Open in Analysis';

/** What the Open in Analysis action shows: its label, and the line under it. */
export function runOpenWords(status: RunOpenStatus, refusal: Refusal | null, added: string[]): { label: string; line: string | null } {
	switch (status) {
		case 'working':
			return { label: 'Opening in Analysis', line: 'Finding the run in the project, or adding it.' };
		case 'done':
			return { label: 'Show in Analysis', line: `Opened in Analysis: ${added.length} ${added.length === 1 ? 'object' : 'objects'} from this run in the project.` };
		case 'refused':
			if (!refusal) return { label: VERB, line: 'The run did not open in Analysis.' };
			// a refusal without a heading of its own says what did not happen
			return { label: VERB, line: `${refusal.title === 'Not Done' ? 'The run did not open in Analysis' : refusal.title}. ${refusal.message}` };
		default:
			return { label: VERB, line: null };
	}
}

export class RunOpen {
	/** The folder the present status is about; a different folder starts again from idle. */
	folder = $state<string | null>(null);
	status = $state<RunOpenStatus>('idle');
	refusal = $state.raw<Refusal | null>(null);
	/** The objects the last open brought into the project. */
	added = $state.raw<string[]>([]);
	/** Copy Folder Path: done, or why it could not be. */
	copy = $state<'idle' | 'copied' | 'failed'>('idle');
	/** How much the folder had to give when it was opened: more since then is brought in too. */
	private had = 0;
	private copyTimer: ReturnType<typeof setTimeout> | null = null;

	constructor(
		private readonly host: RunOpenHost,
		private readonly test = 'random'
	) {}

	/** The status for `folder`: what was done for it, or idle for a run not opened yet. */
	at(folder: string | null): RunOpenStatus {
		return folder !== null && folder === this.folder ? this.status : 'idle';
	}

	/** Bring the run into the analysis side; once it is there, only show it again, unless the folder has more by now (`has`, a count of what was added to it). */
	async open(folder: string, has = this.folder === folder ? this.had : 0): Promise<boolean> {
		if (this.folder === folder && this.status === 'working') return false;
		if (this.folder === folder && this.status === 'done' && has <= this.had) {
			this.host.show(workspaceForRun(this.test), this.added);
			return true;
		}
		const more = this.folder === folder && this.status === 'done';
		this.folder = folder;
		this.status = 'working';
		this.refusal = null;
		this.added = [];
		try {
			const added = await this.host.bring(folder, more);
			if (this.folder !== folder) return false;
			this.added = added;
			this.had = has;
			this.status = 'done';
			this.host.show(workspaceForRun(this.test), added);
			return true;
		} catch (err) {
			if (this.folder !== folder) return false;
			this.refusal = toRefusal(VERB, err);
			this.status = 'refused';
			return false;
		}
	}

	/** The folder's path on the clipboard. */
	async copyPath(folder: string, clipboard: Pick<Clipboard, 'writeText'> | undefined = globalThis.navigator?.clipboard): Promise<boolean> {
		let ok = false;
		try {
			if (clipboard) {
				await clipboard.writeText(folder);
				ok = true;
			}
		} catch {
			ok = false;
		}
		this.copy = ok ? 'copied' : 'failed';
		if (this.copyTimer) clearTimeout(this.copyTimer);
		this.copyTimer = setTimeout(() => (this.copy = 'idle'), ok ? 2500 : 6000);
		return ok;
	}
}
