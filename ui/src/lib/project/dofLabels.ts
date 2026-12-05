/**
 * DOF labels copied from the channels picked under one object in the project tree and pasted onto
 * the channels picked under others (Cmd-C, Cmd-V). The labels are copied in the order the tree
 * lists the channels, which is the order the service pastes them in (`project.rename_dofs`); the
 * service checks them and makes the change.
 */

import type { ProjectChildren } from '$lib/protocol/types';

/**
 * The DOF labels of the channels picked under an object, top to bottom as its rows list them: a
 * data object's rows holding a record picked, or a channel table's channels picked. Null when the
 * object is not open, nothing is picked under it, or what it holds is not channels.
 */
export function pickedDofs(kids: ProjectChildren | undefined, picked: number[] | undefined): string[] | null {
	if (!kids || !picked?.length) return null;
	const picks = new Set(picked);
	if (kids.kind === 'grid') return kids.rows.filter((_, r) => kids.cells[r].some((i) => picks.has(i))).map((row) => row.dof);
	if (kids.kind === 'channels') return kids.channels.filter((_, i) => picks.has(i)).map((c) => c.dof);
	return null;
}

/**
 * The params of a paste onto `names`, the first the source and the rest `more`, each with the
 * records picked under it (one-based, a line apiece for the rest; blank for an object picked
 * whole, every channel of which takes a label).
 */
export function pasteParams(names: string[], records: Record<string, number[]>, dofs: string): Record<string, string> {
	const picks = (name: string) => (records[name] ?? []).map((i) => i + 1).join(', ');
	return {
		source: names[0],
		records: picks(names[0]),
		more: names.slice(1).join('\n'),
		more_records: names.slice(1).map(picks).join('\n'),
		dofs
	};
}

/**
 * What a paste takes as labels: text copied outside the project tree since (a column from a
 * spreadsheet) wins over the labels last copied in it; text that is what the tree itself wrote,
 * or no text, leaves the tree's labels. Null when there are none to paste.
 */
export function labelsToPaste(text: string, copiedDofs: string[] | null, copiedObjects: string[]): string | null {
	const pasted = text.trim();
	const ours = copiedDofs?.join('\n') ?? null;
	if (pasted && pasted !== ours && pasted !== copiedObjects.join('\n')) return pasted;
	return ours;
}
