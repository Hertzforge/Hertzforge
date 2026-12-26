import type { View } from '$lib/protocol/types';

/** What was said of the files read, with files the same thing was said of on one line, in the order first said. */
export function foldedNotes(notes: string[]): string[] {
	const files = new Map<string, string[]>();
	for (const note of notes) {
		const at = note.indexOf(': ');
		const [file, said] = at > 0 ? [note.slice(0, at), note.slice(at)] : ['', note];
		files.set(said, [...new Set([...(files.get(said) ?? []), file])]);
	}
	return [...files].map(([said, of]) => (of.length > 1 ? `${of.slice(0, -1).join(', ')} and ${of.at(-1)}` : of[0]) + said);
}

/** What the reading of an import run as an operation notes, each led by the object it made as `project.import`'s notes are. */
export function notesOf(views: View[], made: string): string[] {
	const rows = views.flatMap((view) => (view.view === 'reading' ? view.rows : []));
	return rows.filter((row) => row.label === 'Note').map(({ value }) => (String(value).startsWith(`${made}: `) ? String(value) : `${made}: ${value}`));
}
