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
/** How far from there the cut moves to fall between two words. */
const NEAR = 8;

/**
 * A long name in two parts, the start (cut where the row ends) and the end (always shown), since
 * names of one series often differ only at the end. Null for a name short enough to show whole.
 */
export function nameParts(name: string): [string, string] | null {
	const letters = [...name];
	if (letters.length <= LONG_NAME) return null;
	const at = letters.length - END;
	// the gap between words nearest the cut, when one is near: the first letter of the end follows it
	const gaps = letters.flatMap((_, i) => (i > 0 && /[\s_]/.test(letters[i - 1]) && Math.abs(i - at) <= NEAR ? [i] : []));
	const cut = gaps.sort((a, b) => Math.abs(a - at) - Math.abs(b - at) || b - a)[0] ?? at;
	return [letters.slice(0, cut).join(''), letters.slice(cut).join('')];
}
