/**
 * Where the person is, as the part of the address after the `#`: the workspace, and within it the
 * test's screen or the stage. Each move is an entry of the browser's history, so Back goes to the
 * screen before and does not leave the application with the work in it.
 */
import type { AcquireView } from '$lib/acquire/testTypes.svelte';
import type { Workspace } from '$lib/protocol/types';
import { isWorkspace } from './workspaces';

export interface Place {
	workspace: Workspace;
	/** The test's screen of Acquire & Control; null before the control service has said what runs. */
	screen?: AcquireView | null;
	/** The stage of Specify, from 0. */
	stage?: number;
}

export function addressOf(place: Place): string {
	if (place.workspace === 'acquire' && place.screen) return `acquire/${place.screen}`;
	if (place.workspace === 'specify' && place.stage !== undefined) return `specify/${place.stage + 1}`;
	return place.workspace;
}

/** What an address names, or null for one that names no workspace. #analyze and #model are addresses the analysis had. */
export function placeAt(hash: string): Place | null {
	const [first, within] = hash.replace(/^#\/?/, '').split('/');
	const workspace = first === 'analyze' ? 'signals' : first === 'model' ? 'geometry' : first;
	if (!isWorkspace(workspace) && workspace !== 'specify') return null;
	if (workspace === 'acquire' && within) return { workspace, screen: within as AcquireView };
	if (workspace === 'specify' && /^[1-9]\d*$/.test(within ?? '')) return { workspace, stage: Number(within) - 1 };
	return { workspace };
}

/** Whether going from one address to another is a move of the person's: not the first one, and not the same place said in full. */
export function isMove(from: string, to: string): boolean {
	const was = from.replace(/^#\/?/, '');
	return was !== '' && was !== to && !to.startsWith(`${was}/`);
}
