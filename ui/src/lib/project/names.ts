/** Names as the frame shows them: the open project's, and a long name kept apart from its neighbors. */

/** The project's name: the one it was given, or its file's where nobody gave it one. */
export function projectName(title: string | null | undefined, file: string | null | undefined): string {
	const given = title && title !== 'Project' ? title : null;
	return given ?? (file ? (file.split(/[\\/]/).pop() ?? file).replace(/\.[^.]+$/, '') : 'Project');
}

/** The longest name a row of the tree shows on two lines without a cut. */
export const LONG_NAME = 36;
/** How much of a long name's end stands on its second line. */
const END = 18;

/**
 * A long name in two parts, the start (cut where the row ends) and the end (always shown), since
 * names of one series often differ only at the end. Null for a name short enough to show whole.
 */
export function nameParts(name: string): [string, string] | null {
	const letters = [...name];
	return letters.length > LONG_NAME ? [letters.slice(0, -END).join(''), letters.slice(-END).join('')] : null;
}
