/** When a copy of the work was kept, in the person's own clock: the time alone on the same day, else the date with it. */
export function keptAt(said: string, short = false, now: Date = new Date()): string {
	// "2026-03-04 12:02 UTC" is no form every browser reads: written as the standard has it
	const at = new Date(said.replace(/^(\S+) (\S+) UTC$/, '$1T$2Z'));
	if (Number.isNaN(at.getTime())) return short ? 'the Copy' : 'at a time that was not kept';
	const clock = `${String(at.getHours()).padStart(2, '0')}:${String(at.getMinutes()).padStart(2, '0')}`;
	const day = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, '0')}-${String(at.getDate()).padStart(2, '0')}`;
	const words = at.toDateString() === now.toDateString() ? clock : `${day} ${clock}`;
	return short ? words : `at ${words}`;
}

const workOf = (c: { file: string; title: string; agent?: string }) => JSON.stringify([c.file || c.title, c.agent ?? '']);

/** The copies of the same work as one of them: of one project, by a person or by the same agent. */
export function sameWork<T extends { file: string; title: string; agent?: string }>(copies: T[], one: T): T[] {
	return copies.filter((c) => workOf(c) === workOf(one));
}

/** The latest copy of each project, of copies given latest first: one of a person's work and one of each agent's. The rest are older work on the same. */
export function latestOfEach<T extends { file: string; title: string; agent?: string }>(copies: T[]): T[] {
	const seen = new Set<string>();
	return copies.filter((c) => {
		const project = workOf(c);
		return !seen.has(project) && !!seen.add(project);
	});
}

/**
 * Whether the frame's notice says that a project is being brought back: a second after the service
 * says it waits, so that a page loaded again during short work does not move down and up, and where
 * the service says nothing at all, after a while. Opening is held from the start either way.
 */
export function saysBringing(b: { title: string; waited: number } | null | undefined): boolean {
	return !!b && b.waited >= (b.title !== '' ? 1 : 5);
}
